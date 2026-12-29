"""
The second way to hold the conversation: speech in, a model, speech out.

WHAT IT IS
    Gemini Live is one socket carrying audio in, audio out, transcripts and tool
    calls together, with the turn boundary decided by the server. This is the
    same conversation assembled from three separate pieces — an STT, an LLM and
    a TTS — behind an object that emits the events main.py already reads.

    Everything upstream of `receive()` is unchanged: the avatar, the lip-sync,
    the self-echo guard, push-to-talk, the wake word, undo, the confirmation
    gate, memory, and every action and plugin. They cannot tell which engine is
    running, and that is the whole design.

WHAT IT HONESTLY COSTS
    Live answers in roughly 0.3-0.6s because there is no separate recognition
    step, no separate synthesis step and no round trip to find the end of a
    turn. Here there are all three, in series. On ordinary hardware expect
    1.5-4s, and a turn that calls a tool costs TWO model round trips rather than
    one, because a stateless chat API has to be asked again with the result.

    So this is not a faster assistant. It is the assistant continuing to work
    when the quota is gone, the network is down, or the microphone is not
    allowed to leave the building.

THE DEADLOCK THIS FILE IS SHAPED AROUND
    main.py calls `send_tool_response()` from INSIDE its `async for` over
    `receive()` — see the tool_call branch of `_receive_audio`. If that call
    waited for the generation it triggers, it would be waiting for events that
    only the loop it is blocking can consume. The whole turn would stop, once,
    on the first tool call, and look exactly like a model that hung.

    So every send method here does the same thing: record what happened, kick
    off work as a task, return. Nothing that main.py awaits ever waits for the
    model.

NO LANGUAGE LOGIC ANYWHERE IN THIS FILE
    Not a keyword, not a greeting, not a locale check. What language the
    assistant speaks is decided by the system prompt and the model, exactly as
    it is on Gemini. The STT is asked to detect rather than told what to expect,
    and the transcript is passed through without being inspected.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from typing import Any, AsyncIterator, Optional

from jarvis.engines import memory, route

from . import schema
from .base import DEFAULT_CAPS, FunctionCall, Msg

# How much conversation to carry. Gemini Live compresses its own context with a
# sliding window server-side; a stateless chat API has no such thing, so the
# window is kept here.
#
# Counted in characters rather than tokens on purpose: a real tokenizer would
# mean a dependency and a model-specific vocabulary, and the number it produces
# would still be an estimate for every model but one. Four characters per token
# is close enough for a budget whose only job is to stay well inside a context
# window.
_DEFAULT_HISTORY_CHARS = 24_000

# ── Finding the end of a turn ────────────────────────────────────────────────
# Gemini Live decides this on the server: it hears the user stop and closes the
# turn. Nothing here does that for us, so it is decided from the audio.
#
# Deliberately energy and silence, not a model. A neural voice-activity detector
# would be better at it and would also mean a second download, a second thing to
# warm up and a second thing that behaves differently per platform. Push-to-talk
# remains the exact answer for anybody who wants one; this is what makes the
# engine usable without it.
#
# The threshold is not a constant. A fixed one is wrong in both directions — it
# never triggers in a noisy room and never stops in a silent one — so the noise
# floor is measured continuously from the quietest recent frames and speech is
# whatever stands well above it.
_VAD_SILENCE_MS = 700      # quiet for this long after speech = the turn ended
_VAD_MIN_SPEECH_MS = 250   # shorter than this is a cough, a click, a door
_VAD_MAX_TURN_S = 30.0     # a runaway stream is flushed rather than kept for ever
_VAD_FLOOR_MARGIN = 3.5    # speech is this many times the measured noise floor
_ALIVE_EVERY_S = 10.0     # well inside main.py's 30 s stall limit
_VAD_ABSOLUTE_MIN = 0.006  # ...and never below this, so a silent room's own
                           # floor of near-zero cannot make hiss into speech

# ── Stopping a model that will not stop ──────────────────────────────────────
# Gemini Live ends a turn itself. A chat API does not: every tool result is a
# fresh request, and if the model answers it with the same tool call again, the
# loop has no floor.
#
# It happened on the first real attempt. "open whatsapp" opened WhatsApp four
# times — the tool worked, returned "Opened WhatsApp", and a small model asked
# for it again rather than replying. Every repeat launched the application
# again, on top of the copy already running.
#
# Two limits, because they catch different faults. A REPEATED call is a model
# that did not understand the result it got, and re-running the tool is
# actively harmful — so it is answered from what the tool already returned and
# never reaches the app twice. A long chain of DIFFERENT calls is a model
# wandering, which is not harmful but is not converging either, so it is capped
# and told to answer with what it has.
_MAX_TOOL_ROUNDS = 4

# Added to the system prompt in this engine. Every spoken second costs about
# half a second of voice generation, and on the PC the 30-50 s turns were long
# spoken answers and a second search for something already on screen.
SPOKEN_RULE = (
    "\n\nYOU ARE HEARD, NOT READ: answer in one to three short sentences. The "
    "details are already on screen in the widgets, so do not read them out. Do not "
    "search again for something that is already on screen. Never say that you have "
    "done something, or are doing it, unless a tool was called for it."
)
# "Dismiss the widget" was recognised as "this means the widget" more than once.
HEARD_RULE = (
    " What the user says reaches you through speech recognition, which mixes up words that sound alike: "
    "'this means the widget' is 'dismiss the widget'. Read odd wording against what is on screen. Act on "
    "such a guess only when it is harmless, like closing a widget; whatever changes a device, a file or a "
    "message needs clear words, so ask back."
)
WIDGET_RULE = (" To expand, open, close or dismiss what is on screen, call news_widget. Pick the item from the"
               " list of what is on screen now, by its number or title, without looking at the screen first.")

# What a picture counts for in the conversation's limit, in characters: about the 1,000 tokens a model
# reads it as. Its base64 text is a hundred times that and would push everything else out.
PICTURE_CHARS = 4_000
OLD_PICTURE = "[an earlier picture was here; it is no longer attached]"
REFUSED_PICTURE = "[a picture was here; the model could not read it]"


def _declared_names(config) -> set[str]:
    out = set()
    for group in (getattr(config, "tools", None) or []):
        found = (group.get("function_declarations") if isinstance(group, dict)
                 else getattr(group, "function_declarations", None))
        out |= {str((d.get("name") if isinstance(d, dict) else getattr(d, "name", "")) or "") for d in found or []}
    return out


class PipelineEngine:
    """STT -> LLM -> TTS, wearing the Live session's interface."""

    def __init__(self, llm, stt=None, tts=None, *, config=None,
                 log=None, history_chars: int = _DEFAULT_HISTORY_CHARS,
                 shortcuts=None, on_screen=None):
        self._llm = llm
        # Learned shortcuts (providers/shortcuts.py): None turns them off.
        self._shortcuts = shortcuts
        self._on_screen = on_screen     # names what the HUD is showing, for a sentence that was misheard
        self._heard_text = ""      # the sentence that is about to become a turn
        self._turn_heard = ""      # the sentence the current turn answers, if spoken
        self._to_learn: dict[str, tuple[str, str, dict]] = {}
        self._learnt: tuple[str, str, dict] | None = None
        self._shortcut_ids: set[str] = set()
        self._shortcut_n = 0
        self._stt = stt
        self._tts = tts
        self._log = log or (lambda m: None)

        self.caps = dict(DEFAULT_CAPS)
        llm_caps = getattr(llm, "caps", {}) or {}
        self._history_chars = history_chars
        self._cut = 0              # where the part of the history that is sent begins
        self.caps.update({
            "tools": bool(llm_caps.get("tools")),
            "tool_format": llm_caps.get("tool_format"),
            "max_tools": llm_caps.get("max_tools"),
            "max_tool_chars": llm_caps.get("max_tool_chars"),
            "vision": bool(llm_caps.get("vision")),
            "audio_out": tts is not None,
            # A local pipeline has no server deciding when the user has started
            # talking over it. Until an engine can do that, `interrupt()` stops
            # playback and this stays false rather than claiming otherwise.
            "barge_in": False,
            "non_blocking": False,
            "resumption": False,
        })

        # The system prompt and the tool declarations come from the config
        # main.py already built for the Live session — same prompt, same tools,
        # same identity, same memory. Nothing is composed twice.
        self._system = ""
        self._tools: Optional[list] = None
        self._declarations: list = []
        if config is not None:
            self._read_config(config)

        self._history: list[dict] = []
        self._bg: set = set()   # fire-and-forget tasks, kept so they are not collected
        self._queue: asyncio.Queue = asyncio.Queue()
        self._gen: Optional[asyncio.Task] = None
        self._closed = False
        # Tool calls handed out and not yet answered. A model that emits two
        # calls in one turn must have BOTH answered before the next generation,
        # or the second result arrives with no call to attach to and several
        # servers reject the whole request for it.
        self._awaiting: dict[str, str] = {}
        # What has already been run this turn: signature -> the result the tool
        # gave. Cleared when the user speaks again.
        self._done_calls: dict[str, str] = {}
        self._pending_sigs: dict[str, str] = {}
        self._rounds = 0
        # What arrived during a reply, as (content, the words heard or ""). Each
        # becomes a turn after that reply - see _begin_next.
        self._waiting: list[tuple[Any, str]] = []
        self._reading = False       # the running generation has taken the conversation as it was
        self._turn: Optional[tuple[Any, str]] = None    # the turn being answered
        self._mic: list[bytes] = []
        self._mic_bytes = 0
        # Turn detection state. `auto_turn` is off unless something switches it
        # on, so push-to-talk keeps behaving exactly as it does today.
        self.auto_turn = False
        self._on_turn_end = None          # set by main.py: what to do on a flush
        self._vad_floor = _VAD_ABSOLUTE_MIN
        self._vad_speech_ms = 0.0
        self._vad_quiet_ms = 0.0
        self._vad_started = False
        # Per-turn stage timings, printed to the console when the turn ends.
        self._timing: dict = {}
        self._told_voiceless = False
        self._sounded = False       # this reply was heard, at least in part
        self._no_sound = ""         # why this reply, or a part of it, was not

    # ── configuration ────────────────────────────────────────────────────────
    def _read_config(self, config) -> None:
        si = getattr(config, "system_instruction", None)
        if si:
            self._system = si if isinstance(si, str) else str(si)
        if self._system and SPOKEN_RULE not in self._system:
            self._system += SPOKEN_RULE
            if self._stt is not None:
                self._system += HEARD_RULE
            if "news_widget" in _declared_names(config):
                self._system += WIDGET_RULE

        decls: list = []
        for group in (getattr(config, "tools", None) or []):
            fd = (group.get("function_declarations") if isinstance(group, dict)
                  else getattr(group, "function_declarations", None))
            if fd:
                decls.extend(fd)

        self._declarations = schema.budget(
            decls,
            max_tools=self.caps.get("max_tools"),
            max_chars=self.caps.get("max_tool_chars"),
        )
        fmt = self.caps.get("tool_format")
        if not self.caps.get("tools") or not self._declarations:
            self._tools = None
        elif fmt == "prompt":
            # No native tool calling: the declarations become part of the
            # instructions and the reply is parsed. Less reliable than a real
            # tool API, and the engine says so through caps rather than
            # pretending the difference is not there.
            self._system = (self._system + "\n\n"
                            + schema.to_prompt(self._declarations)).strip()
            self._tools = None
        else:
            self._tools = schema.convert(self._declarations, fmt)

        kept, total = len(self._declarations), len(decls)
        if kept < total:
            self._log(f"SYS: {kept} of {total} tools declared "
                      f"({schema.payload_size(self._declarations):,} chars) — "
                      f"this model's budget. Left out: "
                      + ", ".join(sorted({schema.tool_name(d) for d in decls}
                                         - set(self.tool_names()))))

    def tool_names(self) -> list[str]:
        """What the model was actually offered. main.py uses this to decide what
        the assistant should be told it cannot do."""
        out = []
        for d in self._declarations:
            n = d.get("name") if isinstance(d, dict) else getattr(d, "name", "")
            if n:
                out.append(n)
        return out

    # ── history ──────────────────────────────────────────────────────────────
    def _messages(self) -> list[dict]:
        msgs = [{"role": "system", "content": self._system}] if self._system else []
        return msgs + self._trimmed()

    def _trimmed(self) -> list[dict]:
        """The tail of the conversation that fits the budget.

        Trimmed from the front, and never through the middle of an exchange: a
        tool result whose call has been trimmed away is an orphan that several
        servers reject outright, and a model that keeps the result without the
        request reads it as something the user said.
        """
        most = min(self._history_chars, (getattr(self._llm, "caps", None) or {}).get(
            "history_chars") or self._history_chars)        # less for a small context
        if self._start_within(most) > self._cut:
            # Down to half, not to the brim: a local model reads everything after the first
            # change again, and this way the start stays the same for many turns.
            # The turn going on always goes along whole, however big it is.
            asked = self._turn_start()
            half = self._start_within(most // 2)
            self._cut = half if half <= asked else min(self._start_within(most), asked)
        return self._history[self._cut:]

    def _turn_start(self) -> int:
        """Where the turn going on begins: the user's words. A picture a tool took is a message of its own
        after the tool's result, and belongs to the words before it."""
        for i in range(len(self._history) - 1, -1, -1):
            if self._history[i].get("role") == "user" and (
                    i == 0 or self._history[i - 1].get("role") != "tool"):
                return i
        return 0

    def _replace_pictures(self, note: str) -> bool:
        """Put a few words in the place of every picture in the conversation. True when there was one."""
        from .llm_openai import _has_picture

        found = False
        for i, m in enumerate(self._history):
            if _has_picture(m):
                found = True
                words = [p["text"] for p in m["content"] if p.get("type") == "text"]
                self._history[i] = {**m, "content": "\n".join([note, *words])}
        return found

    def _start_within(self, most: int) -> int:
        """Where the tail of the conversation begins that has at most this many characters."""
        total, cut = 0, self._cut
        for i in range(len(self._history) - 1, self._cut - 1, -1):
            total += _size(self._history[i])
            if total > most:
                cut = i + 1
                break
        while cut < len(self._history) and self._history[cut].get("role") == "tool":
            cut += 1
        return cut

    # ── the four methods main.py calls ───────────────────────────────────────
    async def send_realtime_input(self, *, audio) -> None:
        """Microphone PCM. Buffered until the turn ends; recognised then.

        Nothing is sent anywhere while the user is still speaking. With no STT
        configured the bytes are dropped rather than accumulated, so text-only
        operation does not grow a buffer nobody will ever read.
        """
        if self._stt is None or self._closed:
            return
        data = _pcm_of(audio)
        if not data:
            return
        self._mic.append(data)
        self._mic_bytes += len(data)
        if self.auto_turn:
            await self._watch_for_turn_end(data)

    async def _watch_for_turn_end(self, frame: bytes) -> None:
        """Decide from the audio whether the user has finished speaking."""
        from . import audio as _a

        samples = _a.to_float32(frame)
        if samples.size == 0:
            return
        import numpy as np

        rms = float(np.sqrt(np.mean(samples * samples)))
        ms = samples.size / _a.MIC_RATE * 1000.0

        # The floor tracks downward quickly and upward slowly: a room that goes
        # quiet should be recognised at once, while one loud moment must not
        # raise the bar so far that the next sentence is inaudible to it.
        if rms < self._vad_floor:
            self._vad_floor = rms
        else:
            self._vad_floor += (rms - self._vad_floor) * 0.002

        threshold = max(self._vad_floor * _VAD_FLOOR_MARGIN, _VAD_ABSOLUTE_MIN)

        if rms >= threshold:
            self._vad_speech_ms += ms
            self._vad_quiet_ms = 0.0
            if self._vad_speech_ms >= _VAD_MIN_SPEECH_MS:
                self._vad_started = True
            return

        if not self._vad_started:
            # Nothing said yet. Do not let a long quiet stretch accumulate into
            # a buffer that will be transcribed as silence — keep only enough to
            # carry the leading consonant of whatever comes next.
            keep = int(_a.MIC_RATE * 0.3) * _a.SAMPLE_WIDTH
            while self._mic_bytes > keep and len(self._mic) > 1:
                self._mic_bytes -= len(self._mic.pop(0))
            self._vad_speech_ms = 0.0
            return

        self._vad_quiet_ms += ms
        max_bytes = int(_a.MIC_RATE * _VAD_MAX_TURN_S) * _a.SAMPLE_WIDTH
        if self._vad_quiet_ms >= _VAD_SILENCE_MS or self._mic_bytes >= max_bytes:
            self._reset_vad()
            await self.flush_microphone()

    @property
    def hearing(self) -> bool:
        """Is someone in the middle of a sentence?"""
        return self._vad_started

    def drop_microphone(self) -> None:
        """Forget what has been heard but not recognised yet."""
        self._mic, self._mic_bytes = [], 0
        self._reset_vad()

    def _screen_note(self) -> str:
        """What is on screen, after the words that were heard. It stays in the conversation as it was then, so
        everything before the next sentence is the same text and a local model need not read it again."""
        try:
            names = list(self._on_screen() or []) if callable(self._on_screen) else []
        except Exception:
            names = []
        if not names:
            return ""
        shown = "; ".join(" ".join(str(n).split())[:140] for n in names[:8])
        more = f" and {len(names) - 8} more" if len(names) > 8 else ""
        return f"\n\n[On screen now, not said by the user: {shown}{more}]"

    def _reset_vad(self) -> None:
        self._vad_speech_ms = 0.0
        self._vad_quiet_ms = 0.0
        self._vad_started = False

    async def send_client_content(self, *, turns, turn_complete: bool = True) -> None:
        """A user turn: text, an image, or both. Starts a generation."""
        if self._closed:
            return
        parts = (turns or {}).get("parts") if isinstance(turns, dict) else None
        content = self._to_content(parts or [])
        if content in ("", []):
            return

        # NOT emitted as "what the user said" — see `heard_speech`.
        #
        # `send_client_content` is how main.py injects everything: a system
        # alert about GPU load, a captured screenshot, the morning briefing, a
        # proactive check-in. All of them are `role: user`, because that is the
        # only way to put text into a conversation.
        #
        # Emitting an input transcript for each of them put them in the activity
        # log as though the person had said them. A real one read:
        #
        #     You: heyyy open whatsapp [SYSTEM_ALERT] GPU load is at 96%. ...
        #
        # Gemini Live does not do that: its `input_transcription` reports what
        # the MICROPHONE heard and nothing else, so injected text never appears
        # there. The engine matches it — the transcript is emitted where speech
        # is actually recognised, in `flush_microphone`.
        heard, self._heard_text = self._heard_text, ""
        running = self._gen is not None and not self._gen.done()
        # A picture is added right after its tool's result, before that generation has read anything: a second
        # answer to it would say the same again.
        joins = running and not self._reading and bool(self._history) and self._history[-1]["role"] == "tool"
        if self._awaiting or (running and not joins):
            self._wait_in_line((content, heard))
            return
        self._add_turn((content, heard))
        if not running:
            self._start_generation()

    def _wait_in_line(self, turn: tuple[Any, str]) -> None:
        """After the reply that is being made, and what the user says before what the app says.

        It used to go into the conversation at once, so in front of that reply, and one request answered
        everything that had arrived. Of a greeting, the news and an alert only the alert was answered. And a
        local model had to read the conversation again: its start no longer was the text the model knew."""
        i = len(self._waiting)
        if not _is_the_apps(turn):
            i = next((n for n, t in enumerate(self._waiting) if _is_the_apps(t)), i)
        self._waiting.insert(i, turn)

    def _add_turn(self, turn: tuple[Any, str]) -> None:
        content, heard = turn
        if isinstance(content, list):
            self._replace_pictures(OLD_PICTURE)     # only the newest one is sent
        elif not _is_the_apps(turn):
            content += self._screen_note()
        self._history.append({"role": "user", "content": content})
        self._done_calls.clear()
        self._rounds = 0
        self._learnt = None
        # Only a sentence the microphone heard can teach a shortcut; injected
        # alerts and briefings never do.
        self._turn_heard, self._turn = heard, turn

    def _begin_next(self) -> None:
        """A reply is over: answer what arrived meanwhile. Sentences of the user's together, as one went on
        from the other; everything of the app's by itself."""
        if self._closed or self._awaiting or not self._waiting:
            return
        turn = self._waiting.pop(0)
        self._add_turn(turn)
        while not _is_the_apps(turn) and self._waiting and not _is_the_apps(self._waiting[0]):
            self._add_turn(self._waiting.pop(0))
            self._turn_heard = ""       # two sentences are no shortcut
        self._new_generation()

    def unsaid(self) -> list[tuple[Any, str]]:
        """What the app wanted said and this conversation never got to, for the one after a reconnect."""
        out, self._waiting = [t for t in self._waiting if _is_the_apps(t)], []
        if (self._gen is not None and not self._gen.done() and not self._sounded
                and self._turn and _is_the_apps(self._turn)):
            out.insert(0, self._turn)       # cut off before a word of it was heard
        return out

    @property
    def busy(self) -> bool:
        """Answering something."""
        return bool(self._awaiting or (self._gen is not None and not self._gen.done()))

    def say_later(self, turns: list[tuple[Any, str]]) -> None:
        self._waiting.extend(turns)

    async def send_tool_response(self, *, function_responses) -> None:
        """Tool results. Returns immediately — see the module docstring."""
        if self._closed:
            return
        started = self._timing.get("tool_at")
        if started:
            self._tick("tools", time.monotonic() - started)
            self._timing["tool_names"] = ", ".join(
                sorted(set(self._awaiting.values()))) or ""
        for fr in function_responses or []:
            call_id = str(getattr(fr, "id", "") or "")
            name = str(getattr(fr, "name", "") or self._awaiting.get(call_id, ""))
            payload = getattr(fr, "response", None)
            if isinstance(payload, dict) and "result" in payload:
                payload = payload["result"]
            sig = getattr(self, "_pending_sigs", {}).pop(call_id, "")
            if sig:
                self._done_calls[sig] = _stringify(payload)
            learn = self._to_learn.pop(call_id, None)
            if learn and self._shortcuts is not None and _shortcut_ok(payload):
                self._learnt = learn        # kept once the turn turns out to need no other tool
            self._history.append({
                "role": "tool",
                "tool_call_id": call_id or name,
                "name": name,
                "content": _stringify(payload),
            })
            self._awaiting.pop(call_id, None)

        # A shortcut's result is spoken as it is, with no model at all - unless
        # it asks something back or failed, which the model then deals with.
        shortcut = [fr for fr in (function_responses or [])
                    if str(getattr(fr, "id", "") or "") in self._shortcut_ids]
        if shortcut and not self._awaiting:
            for fr in shortcut:
                self._shortcut_ids.discard(str(getattr(fr, "id", "") or ""))
            said = " ".join(_stringify(_result_of(fr)) for fr in shortcut).strip()
            if all(_shortcut_ok(_result_of(fr)) for fr in shortcut) and said:
                await self._finish_shortcut(said)
                return

        # Only ask the model again once every call it made has an answer.
        if not self._awaiting:
            self._start_generation()

    def _keep_shortcut(self) -> None:
        """"Turn off the fan and go to sleep" is two calls, often in two rounds. Learned after the first, the
        next time it would only turn off the fan."""
        learnt, self._learnt = self._learnt, None
        if learnt and self._rounds == 1 and self._shortcuts.learn(*learnt):
            self._log(f"SYS: learned a shortcut - next time \"{learnt[0]}\" "
                      f"runs {learnt[1]} without waiting for the model.")

    # ── learned shortcuts ────────────────────────────────────────────────────
    async def _run_shortcut(self, text: str, tool: str, args: dict) -> None:
        """Make the call a sentence made last time, with no model round trip."""
        self._shortcut_n += 1
        call = FunctionCall(id=f"shortcut-{self._shortcut_n}", name=tool, args=dict(args))
        self._history.append({"role": "user", "content": text})
        self._done_calls.clear()
        self._rounds = 1
        self._turn_heard = ""
        self._history.append({"role": "assistant", "content": None, "tool_calls": [
            {"id": call.id, "type": "function",
             "function": {"name": call.name, "arguments": json.dumps(call.args)}}]})
        self._awaiting = {call.id: call.name}
        self._pending_sigs = {call.id: _signature(call)}
        self._done_calls.setdefault(_signature(call), "")
        self._shortcut_ids.add(call.id)
        self._timing["shortcut"] = tool
        self._timing["tool_at"] = time.monotonic()
        self._log(f"SYS: shortcut - {tool} straight away, no model needed.")
        await self._emit(Msg.calls([call]))

    async def _finish_shortcut(self, said: str) -> None:
        self._history.append({"role": "assistant", "content": said})
        await self._emit(Msg.said(said))
        await self._speak(said)
        self._log("SYS: replied by shortcut.")
        self._print_timing()
        await self._emit(Msg.turn_end())
        if self._gen is None or self._gen.done():
            self._begin_next()

    async def receive(self) -> AsyncIterator[Msg]:
        while True:
            msg = await self._queue.get()
            if msg is None:
                return
            yield msg

    async def close(self) -> None:
        self._closed = True
        if self._gen and not self._gen.done():
            self._gen.cancel()
        await self._queue.put(None)

    async def warmup(self) -> None:
        """Get every part ready before the user speaks.

        Measured on the speech model: without this the FIRST thing anybody says
        is answered after 8.9 seconds and everything after it after 1.2. The
        eight seconds are a one-off cost of bringing the recogniser up, and the
        worst possible moment to spend them is the first sentence — a person who
        waits that long assumes it is broken and says it again, which produces
        two overlapping turns.
        """
        # Both ends, concurrently: the speech model and the voice each have a
        # one-off cost, and they do not need each other.
        jobs = []
        for part in (self._stt, self._tts):
            warm = getattr(part, "warmup", None)
            if warm is not None:
                jobs.append(warm(self._log))
        # The thinking model too: loading it and reading the system prompt and
        # tools is the 10-15 s the first question used to wait for.
        warm_llm = getattr(self._llm, "warmup", None)
        if warm_llm is not None:
            hello = [{"role": "user", "content": "Hello."}]
            jobs.append(warm_llm(self._messages()[:1] + hello if self._system else hello,
                                 self._tools, self._log))
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
        if self._gen is None or self._gen.done():
            self._begin_next()          # left over from before a reconnect

    def _fix_call(self, call: FunctionCall) -> FunctionCall:
        """The call's arguments in the shape its declaration asks for - see
        providers/args_fix.py. Logged, so a model's habits are visible."""
        from .args_fix import fix_args

        decl = next((d for d in self._declarations
                     if (d.get("name") if isinstance(d, dict) else getattr(d, "name", None))
                     == call.name), None)
        if decl is None:
            return call
        args, notes = fix_args(decl, call.args)
        if notes:
            self._log(f"SYS: tidied {call.name} arguments ({'; '.join(notes)})")
        return FunctionCall(id=call.id, name=call.name, args=args)

    def _keep_warm(self) -> None:
        """After each answer, ask the model server to keep the model loaded
        (Ollama otherwise drops it after five idle minutes). Fire and forget."""
        keep = getattr(self._llm, "keep_warm", None)
        if keep is None:
            return
        task = asyncio.create_task(keep())
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    # ── interruption ─────────────────────────────────────────────────────────
    def interrupt(self) -> None:
        """Stop the current generation. Called when the user talks over it.

        The generation is cancelled but the history is left as it is: whatever
        was already said was heard, and deleting it would make the assistant
        deny having said something the user is replying to.
        """
        if self._gen and not self._gen.done():
            self._gen.cancel()

    # ── generation ───────────────────────────────────────────────────────────
    def _new_generation(self) -> None:
        self._reading = False
        self._gen = asyncio.create_task(self._generate())

    def _start_generation(self) -> None:
        """Generate now, replacing anything running. Only used where the
        conversation genuinely moved on — a tool result completing the turn."""
        if self._gen and not self._gen.done():
            self._gen.cancel()
        self._new_generation()

    async def _stay_alive(self) -> None:
        """Show the stall watchdog that a slow local model is at work: one that is
        loading, reading a long prompt or thinking says nothing for minutes, and a
        reconnect would lose the conversation."""
        while True:
            await asyncio.sleep(_ALIVE_EVERY_S)
            if getattr(self._llm, "patient", False):
                await self._emit(Msg())

    async def _generate(self) -> None:
        alive = asyncio.create_task(self._stay_alive())
        self._sounded, self._no_sound = False, ""
        try:
            await self._generate_reply()
            self._explain_silence()
        finally:
            alive.cancel()

    def _explain_silence(self) -> None:
        """Words in the log and none in the room: say why, on the console and on the HUD."""
        if self._no_sound:
            which = "part of this reply" if self._sounded else "this reply"
            _console(f"[Pipeline] no sound for {which}: {self._no_sound}")
            self._log(f"ERR: No sound for {which}: {self._no_sound}")

    async def _generate_reply(self) -> None:
        said: list[str] = []
        calls: list[FunctionCall] = []
        t0 = time.monotonic()
        spoke = self._timing.get("tts", 0.0)
        first_word = None
        thinking = _ReasoningFilter()
        pending = ""            # visible text not yet a whole sentence
        try:
            self._reading = True        # from here on, what arrives is for the next reply
            async for ev in self._llm.chat(self._messages(), self._tools):
                if ev.get("text"):
                    visible = thinking.feed(ev["text"])
                    if visible and first_word is None:
                        first_word = time.monotonic() - t0
                    pending += visible
                    # Emit and speak a SENTENCE at a time — never a fragment.
                    #
                    # main.py joins transcript pieces with a space, because
                    # Gemini Live sends whole phrases. A chat API sends tokens,
                    # so emitting them as they arrive produced
                    # "Hel lo ! How c an I assis t y ou today?" in the activity
                    # log. Sentences join back together correctly, and they are
                    # also the unit the voice synthesises, so speech now starts
                    # at the first full stop instead of at the end of the reply.
                    ready, pending = _take_sentences(pending)
                    for sentence in ready:
                        said.append(sentence)
                        await self._emit(Msg.said(sentence))
                        await self._speak(sentence)
                if ev.get("stats"):
                    self._timing.setdefault("model", []).append(ev["stats"])
                if ev.get("tool_calls"):
                    calls.extend(ev["tool_calls"])

            pending += thinking.flush()
            if pending.strip():
                said.append(pending.strip())
                if first_word is None:
                    first_word = time.monotonic() - t0
                await self._emit(Msg.said(pending.strip()))
                await self._speak(pending.strip())
            if thinking.hid:
                self._timing["thought"] = thinking.hid

            text = "".join(said)

            # A prompt-mode model answers with JSON instead of a tool-call field.
            if not calls and self.caps.get("tool_format") == "prompt":
                parsed = _parse_prompt_call(text, set(self.tool_names()))
                if parsed:
                    calls, text = [parsed], ""

            if calls:
                self._rounds += 1
                calls = [self._fix_call(c) for c in calls]

                # A call this turn has already made is answered from what it
                # returned the first time. It never reaches main.py, so the
                # application is never launched twice — which is the difference
                # between a wasted round trip and four copies of WhatsApp.
                fresh, repeats = [], []
                for c in calls:
                    if _signature(c) in self._done_calls:
                        repeats.append(c)
                    else:
                        fresh.append(c)

                if repeats:
                    names = ", ".join(sorted({c.name for c in repeats}))
                    self._log(f"SYS: {names} was already done this turn - "
                              f"reusing the result instead of running it again.")
                    for c in repeats:
                        self._history.append({
                            "role": "assistant", "content": None,
                            "tool_calls": [{"id": c.id, "type": "function",
                                            "function": {"name": c.name,
                                                         "arguments": json.dumps(c.args)}}]})
                        self._history.append({
                            "role": "tool", "tool_call_id": c.id, "name": c.name,
                            "content": self._done_calls[_signature(c)]})

                if self._rounds > _MAX_TOOL_ROUNDS:
                    # Wandering rather than converging. Stop asking for tools
                    # and make it answer with what it has.
                    self._log(f"SYS: stopping after {_MAX_TOOL_ROUNDS} tool "
                              f"rounds - answering with what it has.")
                    self._history.append({
                        "role": "user",
                        "content": ("Do not call any more tools. Answer now, "
                                    "briefly, using what the tools already "
                                    "returned.")})
                    fresh = []

                if not fresh:
                    # Everything was a repeat, or the cap was reached: go
                    # straight back to the model rather than emitting nothing
                    # and leaving the turn open for ever.
                    self._start_generation()
                    return

                calls = fresh
                for c in calls:
                    self._done_calls.setdefault(_signature(c), "")
                if (self._shortcuts is not None and self._rounds == 1 and len(calls) == 1
                        and self._turn_heard and self._shortcuts.can_learn(calls[0].name)):
                    c = calls[0]
                    self._to_learn[c.id] = (self._turn_heard, c.name, dict(c.args or {}))

                entry: dict[str, Any] = {"role": "assistant", "content": text or None,
                                         "tool_calls": [
                                             {"id": c.id, "type": "function",
                                              "function": {"name": c.name,
                                                           "arguments": json.dumps(c.args)}}
                                             for c in calls]}
                self._history.append(entry)
                self._awaiting = {c.id: c.name for c in calls}
                self._pending_sigs = {c.id: _signature(c) for c in calls}
                # Say the acknowledgement before running the tool.
                #
                # A model that is about to use a tool usually says something
                # first — "one moment", "opening it now" — and this used to
                # return without speaking it. The words reached the log and the
                # avatar's mouth and never reached the speakers, so the
                # assistant appeared to mouth a sentence in silence and then go
                # quiet for however long the tool took. That short reply is the
                # whole point of the instant-acknowledgement behaviour; it is
                # worth more here than anywhere else, because a tool call is
                # exactly when the wait is long enough to need one.
                self._tick("llm", self._thought_for(t0, spoke), first_word, text)
                # Already spoken, sentence by sentence, as it arrived.
                self._timing["tool_at"] = time.monotonic()
                await self._emit(Msg.calls(calls))
                # No turn_end here: the turn continues once the results arrive.
                # Emitting one would make main.py log a half-finished answer as
                # if it were the whole reply.
                return

            self._tick("llm", self._thought_for(t0, spoke), first_word, text)
            if text:
                self._history.append({"role": "assistant", "content": text})
            self._keep_shortcut()

            self._log(f"SYS: replied in {time.monotonic() - t0:.1f}s")
            if self._timing.get("model"):
                self._timing["graphics"] = await asyncio.to_thread(memory.graphics_words)
            self._print_timing()
            await self._emit(Msg.turn_end())
            self._keep_warm()
            self._begin_next()

        except asyncio.CancelledError:
            raise
        except Exception as e:
            # A failed generation must still end the turn. Without this the UI
            # sits in THINKING for ever and the stall watchdog reconnects an
            # engine whose only problem was one bad request.
            self._report("the language model", self._llm, e)
            line = _failure_line("the language model", e)
            if _refused(e) and self._replace_pictures(REFUSED_PICTURE):
                # Left in, it would fail every question after this one too.
                line = ("The language model could not read the picture, so I can't say what is in it. "
                        "The details are in the log.")
            if not isinstance(e, route.NotLoaded) or route.worth_saying(self._was_typed()):
                await self._emit(Msg.said(line))
                await self._speak(line)
            keep = None
            if isinstance(e, route.NotLoaded) and self._history and self._history[-1]["role"] == "user":
                self._history.pop()     # or the next model answers it, long after it was asked
                if self._turn and _is_the_apps(self._turn):
                    keep = self._turn   # news and alerts are said once there is a model
            await self._emit(Msg.turn_end())
            if keep:
                self._waiting.insert(0, keep)
            else:
                self._begin_next()

    def _was_typed(self) -> bool:
        """Not heard by the microphone, and not put in by the app: its alerts and briefings begin with [NAME]."""
        asked = next((m["content"] for m in reversed(self._history) if m["role"] == "user"), "")
        return not self._turn_heard and not (isinstance(asked, str) and asked.lstrip().startswith("["))

    async def _speak(self, text: str) -> None:
        if self._tts is None:
            self._no_sound = "" if self._told_voiceless else "no voice is chosen in the ENGINE tab"
            self._told_voiceless = True
            return
        text = _speakable(text)
        if not text.strip():
            return
        from . import audio as _a

        t0 = time.monotonic()
        first = None
        total = 0
        # The language the user was heard speaking, handed to a voice that has
        # one per language. A voice that does not take the argument never sees
        # it — this is the only place that knows both halves.
        kwargs = {}
        language = getattr(self._stt, "detected_language", "")
        if language and _accepts_language(self._tts):
            kwargs["language"] = language
        try:
            async for pcm in self._tts.speak(text, **kwargs):
                if pcm:
                    if first is None:
                        first = time.monotonic() - t0
                    total += len(pcm)
                    await self._emit(Msg.audio(pcm))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            # Speech failing is NOT the model failing, and saying so was wrong
            # in a way that cost real time: with a broken voice the assistant
            # reported "I could not reach the model", which sent the search to
            # the language model — the one part that was working.
            if not self._no_sound:      # the first sentence's traceback is enough
                self._report("the voice", self._tts, e)
            full = "out of memory" in str(e).lower()
            self._no_sound = ("the graphics card is full. Choose the 0.6B voice or a smaller TALKING model" if full
                              else " ".join(str(e).split())[:160] or type(e).__name__)
            self._sounded = self._sounded or total > 0
            return
        if total:
            self._sounded = True
        elif not self._no_sound:
            self._no_sound = "the voice returned no sound"

        # Accumulated rather than assigned: a turn that calls a tool speaks
        # twice, and the report should show what the voice cost for the whole
        # turn rather than for whichever half finished last.
        t = self._timing
        t["tts"] = t.get("tts", 0.0) + (time.monotonic() - t0)
        if t.get("tts_first") is None:
            t["tts_first"] = first
        # Seconds of sound produced, from the byte count: 16-bit mono at the
        # speaker's rate. Worth printing next to the time it took, because
        # "1.5s to make 2.1s of speech" and "1.5s to make 0.2s" are opposite
        # situations that a duration on its own cannot tell apart.
        t["spoke_s"] = t.get("spoke_s", 0.0) + (
            total / float(_a.SPEAKER_RATE * _a.SAMPLE_WIDTH))

    # ── where the seconds went ───────────────────────────────────────────────
    # A local pipeline is three services in series, and when a turn takes
    # nineteen seconds the only useful question is which of them took them. From
    # the outside all three look identical: silence.
    #
    # Printed to the console, never to the activity log — it is diagnostic
    # output, and the log is something the user reads. Set MARK_NO_TIMING=1 to
    # silence it.
    def _tick(self, key: str, value, first=None, text: str = "") -> None:
        t = self._timing
        t[key] = t.get(key, 0.0) + float(value or 0.0)
        if first is not None and t.get(f"{key}_first") is None:
            t[f"{key}_first"] = first
        if text:
            t["chars"] = t.get("chars", 0) + len(text)

    def _thought_for(self, t0: float, spoke: float) -> float:
        """The voice speaks each sentence while the reply is still coming in: its seconds are its own."""
        return max(0.0, time.monotonic() - t0 - (self._timing.get("tts", 0.0) - spoke))

    def _print_timing(self) -> None:
        import os

        if os.environ.get("MARK_NO_TIMING"):
            self._timing = {}
            return
        t, self._timing = self._timing, {}
        if not t:
            return

        def row(label: str, secs, detail: str) -> str:
            bar = "#" * min(30, int((secs or 0) * 2))
            return f"[Pipeline]   {label:<7}{(secs or 0):>7.2f}s  {bar:<30}  {detail}"

        lines = ["[Pipeline] -- turn " + "-" * 52]
        total = 0.0
        if "stt" in t:
            total += t["stt"]
            lines.append(row("hear", t["stt"],
                             f"{t.get('heard_s', 0):.1f}s of speech"
                             f"  |  {_name_of(self._stt)}"))
        if "llm" in t:
            total += t["llm"]
            first = t.get("llm_first")
            detail = (f"first word {first:.2f}s  |  " if first else "")
            hidden = t.get("thought", 0)
            lines.append(row("think", t["llm"],
                             f"{detail}{t.get('chars', 0)} chars"
                             + (f"  |  {hidden} thought (hidden)" if hidden else "")
                             + f"  |  {_name_of(self._llm)}"))
        lines += [f"[Pipeline]   {'model':<7}{_cost(s)}" for s in t.get("model", ()) if _cost(s)]
        if "tools" in t:
            total += t["tools"]
            lines.append(row("tools", t["tools"], t.get("tool_names", "")))
        if "tts" in t:
            total += t["tts"]
            first = t.get("tts_first")
            detail = (f"first sound {first:.2f}s  |  " if first else "")
            lines.append(row("speak", t["tts"],
                             f"{detail}{t['tts']:.1f}s to make {t.get('spoke_s', 0):.1f}s of audio"
                             f"  |  {_name_of(self._tts)}"))
        if t.get("graphics"):
            lines.append(f"[Pipeline]   {'memory':<7}{t['graphics']}")
        lines.append("[Pipeline]   " + "-" * 68)
        lines.append(f"[Pipeline]   {'total':<7}{total:>7.2f}s")
        _console("\n".join(lines))

    # ── saying what actually broke ───────────────────────────────────────────
    def _report(self, what: str, provider, exc: Exception) -> None:
        """Name the part, name the address, and put the traceback on the console.

        Two faults are being fixed here at once, both found by trying to debug a
        real failure from the activity log alone:

        THE LOG DID NOT SAY WHICH PART. Three services can fail in a local
        pipeline — recognition, the model, the voice — and every one of them
        produced the same "ConnectError: All connection attempts failed". That
        sentence names no host, so it cannot be acted on: it is equally
        consistent with Ollama being down and with ElevenLabs being unreachable.

        THE CONSOLE SAID NOTHING AT ALL. Everything here went to the activity
        log and nowhere else, so the terminal — where a person debugging this
        actually looks, and where main.py prints every other failure with a
        traceback — stayed empty.
        """
        if isinstance(exc, route.NotLoaded):    # expected, and already explained when the load failed
            if route.first_refusal():
                self._log(f"SYS: {exc}")
                _console(f"[Pipeline] no answer: {exc}")
            return

        import traceback

        where = _target_of(provider)
        detail = " ".join(str(exc).split())[:160] or exc.__class__.__name__
        self._log(f"SYS: {what} failed{f' ({where})' if where else ''} - "
                  f"{type(exc).__name__}: {detail}")
        _console(f"[Pipeline] {what} failed"
                 f"{f' at {where}' if where else ''}: "
                 f"{type(exc).__name__}: {detail}")
        traceback.print_exception(type(exc), exc, exc.__traceback__)

    async def _emit(self, msg: Msg) -> None:
        if not self._closed:
            await self._queue.put(msg)

    # ── conversion ───────────────────────────────────────────────────────────
    def _to_content(self, parts: list) -> Any:
        from .llm_openai import parts_to_openai
        content = parts_to_openai(parts)
        if isinstance(content, list) and not self.caps.get("vision"):
            # The model cannot see. Keep the words rather than sending an image
            # the endpoint will reject, and say what was dropped — silently
            # losing a screenshot makes the assistant look like it ignored the
            # question.
            kept = [p["text"] for p in content if p.get("type") == "text"]
            dropped = len(content) - len(kept)
            if dropped:
                kept.append(f"[an image was attached; this model cannot see "
                            f"images, so it was not included]")
            return "\n".join(kept)
        return content

    # ── speech recognition, at the end of a turn ─────────────────────────────
    async def flush_microphone(self, sample_rate: int = 16000) -> str:
        """Recognise what has been buffered and start a turn with it.

        Called by whatever decides a turn has ended — push-to-talk releasing,
        or voice activity detection. Kept separate from `send_realtime_input`
        because those two decisions belong to different parts of the app, and
        the engine should not be the thing guessing when someone stopped
        talking.
        """
        if self._stt is None or not self._mic:
            return ""
        pcm, self._mic, self._mic_bytes = b"".join(self._mic), [], 0
        from . import audio as _a

        self._timing = {"heard_s": _a.duration_s(pcm, sample_rate)}
        t0 = time.monotonic()
        try:
            text = (await self._stt.transcribe(pcm, sample_rate)).strip()
        except Exception as e:
            self._report("speech recognition", self._stt, e)
            return ""
        self._timing["stt"] = time.monotonic() - t0
        if text:
            hit = self._shortcuts.match(text) if self._shortcuts is not None else None
            if not hit and route.deaf(getattr(self._llm, "base", "")):
                return ""           # said once already; the card has it
            # THIS is what the user said, and the only thing that should reach
            # the activity log as "You:". Emitted here rather than in
            # `send_client_content`, which is also how the app injects system
            # alerts and screenshots — see the comment there.
            #
            # It also clears main.py's stall watchdog immediately, so a local
            # model taking its time never looks like a dead connection.
            await self._emit(Msg.heard(text))
            if hit:
                await self._run_shortcut(text, *hit)
                return text
            self._heard_text = text
            await self.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]})
        return text


# ─────────────────────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _is_the_apps(turn: tuple[Any, str]) -> bool:
    """Put in by the app and not said or typed by the user: its alerts, news and briefings begin with [NAME]."""
    content, heard = turn
    return not heard and isinstance(content, str) and content.lstrip().startswith("[")


class _ReasoningFilter:
    """Removes a reasoning model's private thinking from what gets said.

    WHY THIS IS NOT OPTIONAL FOR LOCAL MODELS
        The models people actually run at home — qwen3, deepseek-r1, and every
        distill of them — think out loud before answering, inside
        `<think>...</think>`. Several servers pass that straight through as
        ordinary content.

        Without this the assistant reads its own reasoning aloud: half a minute
        of "the user is greeting me, I should respond warmly, let me consider..."
        spoken in full, before the greeting. It also lands in the activity log,
        the session summary and the avatar's mouth, and it is stored in the
        conversation history where it costs context on every later turn.

    WHY IT IS A FILTER AND NOT A REGEX
        The text arrives in stream chunks, and a tag is regularly split across
        two of them — "<thi" then "nk>". A pattern applied per chunk sees
        neither. So the tail of each chunk is held back until it is long enough
        to be sure it is not the beginning of a tag.
    """

    _OPEN = ("<think>", "<thinking>", "<reasoning>")
    _CLOSE = ("</think>", "</thinking>", "</reasoning>")
    _HOLD = max(len(t) for t in _OPEN + _CLOSE)

    def __init__(self) -> None:
        self._buf = ""
        self._inside = False
        self.hid = 0            # characters removed, for the timing report

    def feed(self, chunk: str) -> str:
        """Whatever of `chunk` is safe to say out loud."""
        self._buf += chunk
        out = []
        while True:
            if self._inside:
                idx, tag = _first_of(self._buf, self._CLOSE)
                if idx < 0:
                    break
                self.hid += idx + len(tag)
                self._buf = self._buf[idx + len(tag):]
                self._inside = False
                continue
            idx, tag = _first_of(self._buf, self._OPEN)
            if idx < 0:
                break
            out.append(self._buf[:idx])
            self._buf = self._buf[idx + len(tag):]
            self._inside = True

        # Hold back enough characters to recognise a tag that is still arriving,
        # WHETHER OR NOT we are inside a block.
        #
        # The first version cleared the buffer outright while inside, on the
        # reasoning that all of it was hidden anyway. It is — but the tail of it
        # may be the first half of the CLOSING tag, and dropping that means the
        # block never ends and the entire rest of the answer is swallowed.
        # Measured against a stream split character by character, the whole reply
        # disappeared.
        keep = self._HOLD - 1
        if self._inside:
            if len(self._buf) > keep:
                self.hid += len(self._buf) - keep
                self._buf = self._buf[-keep:]
            return "".join(out)

        if len(self._buf) > keep:
            out.append(self._buf[:-keep])
            self._buf = self._buf[-keep:]
        return "".join(out)

    def flush(self) -> str:
        """The tail, once the stream has ended."""
        if self._inside:
            # An unterminated block. Dropping it is right: it is reasoning that
            # never reached a conclusion, and saying it is worse than silence.
            self.hid += len(self._buf)
            self._buf = ""
            return ""
        tail, self._buf = self._buf, ""
        return tail


def _first_of(text: str, tags) -> tuple:
    """The earliest of several tags in `text`, as (index, tag)."""
    best, found = -1, ""
    for tag in tags:
        i = text.find(tag)
        if i >= 0 and (best < 0 or i < best):
            best, found = i, tag
    return best, found


# The same two rules the voice uses to split — a space is required after `.!?`
# so version numbers survive, and not after the CJK, Arabic and Devanagari
# stops, which are not written with one.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|(?<=[。！？؟۔।])\s*")


# Characters that belong in writing but not in speech.
#
# A model ends a friendly sentence with an emoji, and espeak — which is what
# Piper and every system voice phonemise with — has a NAME for each one. So
# "How can I help? 😊" is read out as "How can I help? smiling face with
# smiling eyes", which is both absurd and, at three seconds, longer than the
# sentence it decorates.
#
# Removed on the way to the voice ONLY. The emoji stays in the activity log and
# in the conversation history, because the model did write it and the person
# reading the log should see what was written.
#
# Ranges, not a list: a list of emoji is out of date the year it is written, and
# this has to work for whatever the model reaches for.
# EVERY RANGE HERE IS NARROW ON PURPOSE, AND THAT IS THE WHOLE LESSON.
#
# The first version ended with the range U+24C2-U+1F251, which is what most
# "strip emoji" snippets use. It spans a hundred and twenty thousand code
# points - including all of CJK. Tested with one Japanese sentence, it removed
# the sentence:
#
#     '日本語も大丈夫です。'  ->  ''
#
# An assistant that falls silent in Japanese, Chinese and Korean, in the name of
# not reading an emoji aloud. Nothing but a multilingual test would have caught
# it, and a range copied without checking is exactly how a project written in
# one language quietly breaks in every other.
_UNSPEAKABLE = re.compile(
    "["
    "🀀-🫿"     # emoji, pictographs, flags, skin tones
    "☀-➿"     # misc symbols and dingbats
    "←-⇿"     # arrows
    "⬀-⯿"     # shapes and more arrows
    "︀-️"     # variation selectors
    "‍"                 # zero-width joiner, which welds them together
    "™ℹ⁉‼"   # tm, info, !?, !!
    "]+", flags=re.UNICODE)


def _result_of(fr) -> Any:
    payload = getattr(fr, "response", None)
    if isinstance(payload, dict) and "result" in payload:
        payload = payload["result"]
    return payload


def _shortcut_ok(result) -> bool:
    from .shortcuts import result_ok
    return result_ok(_stringify(result))


def _signature(call) -> str:
    """What makes two tool calls the same request.

    Name plus arguments, with the arguments sorted so key order cannot make an
    identical call look new. The call id is deliberately NOT part of it — the
    model issues a fresh id every time it repeats itself, which is exactly the
    case this exists to catch."""
    try:
        args = json.dumps(call.args or {}, sort_keys=True, ensure_ascii=False)
    except Exception:
        args = str(getattr(call, "args", ""))
    return f"{call.name}({args})"


def _speakable(text: str) -> str:
    """What is left of a reply once the parts a voice cannot say are gone."""
    cleaned = _UNSPEAKABLE.sub(" ", text or "")
    # Collapse the gaps the removal leaves, without touching line structure.
    return re.sub(r"[ 	]{2,}", " ", cleaned).strip()


def _take_sentences(buf: str) -> tuple:
    """(complete sentences, whatever is left over).

    Only complete ones are returned, so a sentence is never emitted twice and a
    half-formed one is never spoken. A buffer that has grown long without any
    punctuation at all — which happens, in several languages — is released at
    the last space rather than held for ever."""
    out = []
    while True:
        m = _SENTENCE_END.search(buf)
        if not m:
            break
        piece = buf[:m.end()].strip()
        if piece:
            out.append(piece)
        buf = buf[m.end():]
    if len(buf) > 320:
        cut = buf.rfind(" ", 0, 320)
        if cut > 0:
            out.append(buf[:cut].strip())
            buf = buf[cut:].lstrip()
    return out, buf


def _accepts_language(tts) -> bool:
    """Whether this voice can be told what language to speak.

    Asked rather than assumed, because the three voices differ and all three are
    valid: ElevenLabs detects it from the text itself, the system voice cannot
    change language at all, and Piper has one model per language and needs to be
    told. Introspection keeps that a property of each provider rather than a
    list kept here that goes stale."""
    import inspect
    try:
        return "language" in inspect.signature(tts.speak).parameters
    except Exception:
        return False


def _console(text: str) -> None:
    """Print, on a console that may not be able to spell.

    THIS PROJECT HAS ALREADY BEEN KILLED BY THIS ONCE. A status line carrying an
    emoji raised UnicodeEncodeError on a non-UTF-8 console - cp1254 on a Turkish
    Windows, cp1251 on a Russian one, cp932 on a Japanese one - and because the
    print sat outside the tool's own try/except it escaped into the receive loop
    and took the session down. Mark LV fixed that occurrence.

    The first version of the timing report brought it straight back, with
    box-drawing characters, and made it worse: this print sits INSIDE
    `_generate`'s try, so the failure was caught and reported as "the language
    model failed". A diagnostic that blames the wrong component is worse than no
    diagnostic, and it was the tests that noticed rather than a user.

    So the report is ASCII, and this is the second line of defence - an
    exception's own text can contain any character at all.
    """
    try:
        print(text)
    except Exception:
        try:
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(text.encode(enc, "replace").decode(enc, "replace"))
        except Exception:
            pass                # a message is never worth an exception


def _name_of(provider) -> str:
    """What to call a provider in a timing line — the model or voice actually in
    use, because "think 16.2s" is only actionable once you know which model."""
    if provider is None:
        return "none"
    # `last_voice` first: a language-following voice picks per turn, and the
    # report has to name what actually spoke rather than what was configured.
    for attr in ("last_voice", "model", "model_name", "voice"):
        value = getattr(provider, attr, "")
        if value:
            extra = ""
            if getattr(provider, "device", ""):
                extra = f"/{provider.device}"
            return f"{value}{extra}"
    engine = getattr(provider, "_engine", "")
    return str(engine) if engine else provider.__class__.__name__


def _target_of(provider) -> str:
    """Where a provider was pointed, for an error message that can be acted on.

    "All connection attempts failed" is httpx's wording and it names no host, so
    on its own it cannot tell anybody whether their local server is down or a
    hosted one is unreachable. The provider knows; it just was not being asked.
    """
    for attr in ("base", "base_url", "endpoint"):
        value = getattr(provider, attr, "")
        if value:
            return str(value)
    for attr in ("voice_id", "model", "model_name"):
        value = getattr(provider, attr, "")
        if value:
            return str(value)
    return provider.__class__.__name__ if provider is not None else ""


def _cost(s: dict) -> str:
    """One request to the model, in the server's own figures; what it didn't say is left out."""
    read = f"read {s['read']:,} tokens" if "read" in s else ""
    if read and "cached" in s:
        read += f" ({s['cached']:,} from the cache)"
    if read and "read_s" in s:
        read += f" in {s['read_s']:.2f}s"
    thought = (f"{s['thought_tokens']:,} tokens" if "thought_tokens" in s
               else f"{s['thought']:,} characters" if s.get("thought") else "")
    return "  |  ".join(filter(None, (
        read, f"wrote {s['wrote']:,} tokens" if "wrote" in s else "",
        f"{s['per_s']:.0f} tokens/s" if "per_s" in s else "",
        f"thinking {thought}" if thought else "")))


def _size(message: dict) -> int:
    """What a message counts for in the conversation's limit, in characters."""
    content = message.get("content")
    if isinstance(content, list):
        words = [p for p in content if p.get("type") != "image_url"]
        return len(json.dumps({**message, "content": words}, ensure_ascii=False)) + PICTURE_CHARS * (
            len(content) - len(words))
    return len(json.dumps(message, ensure_ascii=False))


def _refused(exc: Exception) -> bool:
    """The server answered the request with an error ("400 …"), so it is there and did not like it."""
    return isinstance(exc, RuntimeError) and re.match(r"[45]\d\d\b", str(exc)) is not None


def _failure_line(what: str, exc: Exception) -> str:
    """What the assistant SAYS when a part of itself is broken.

    Spoken out loud, so it is a sentence rather than a stack trace — but it says
    which part, because "please try again" on a server that is not running is
    advice that cannot work and wastes the listener's time."""
    if isinstance(exc, route.NotLoaded):
        return str(exc)
    name = type(exc).__name__.lower()
    if "connect" in name or "timeout" in name:
        return (f"I could not reach {what}. It looks like the server is not "
                f"running or the address is wrong — the details are in the log.")
    return f"Something went wrong with {what}. The details are in the log."


def _pcm_of(audio: Any) -> bytes:
    """The raw samples out of whatever `send_realtime_input` was handed.

    THIS IS WHERE THE ENGINE FIRST MET THE REAL CALLER AND LOST.
        main.py sends `audio=types.Blob(data=..., mime_type=...)` — an SDK
        object, because that is what the Live API wants. Every test here had
        passed a plain dict, so the engine read a dict, got a Blob, took `len()`
        of it, and raised.

        That exception is not survivable where it happens: `_send_realtime` is a
        member of the session's TaskGroup, so one TypeError cancels the receive
        loop, the microphone, playback and every monitor with it, and the connect
        loop starts over. The symptom is an assistant that reconnects every few
        seconds, reloads its speech model each time, and comes back asleep — with
        nothing in the log to say why.

        The lesson is not "handle Blob". It is that a contract written against
        the caller has to be tested against the caller.
    """
    if audio is None:
        return b""
    if isinstance(audio, (bytes, bytearray, memoryview)):
        return bytes(audio)
    if isinstance(audio, dict):
        return bytes(audio.get("data") or b"")
    data = getattr(audio, "data", None)          # types.Blob and anything like it
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    if isinstance(data, str):
        # Some SDK paths carry base64 rather than raw bytes.
        import base64
        try:
            return base64.b64decode(data)
        except Exception:
            return b""
    return b""


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content
                         if isinstance(p, dict) and p.get("type") == "text").strip()
    return ""


def _stringify(value: Any) -> str:
    """A tool's result, as the string a chat API expects."""
    if isinstance(value, str):
        return value
    if value is None:
        return "ok"
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        return str(value)


def _parse_prompt_call(text: str, known: set[str]) -> Optional[FunctionCall]:
    """A tool call out of a prompt-mode model's reply.

    The model was asked for {"tool": ..., "args": {...}} and nothing else, and
    it will often wrap it in a code fence or a sentence anyway. The name is
    checked against the tools actually declared: a model that invents one is
    answering, not calling, and the reply should reach the user as words.
    """
    if not text or "{" not in text:
        return None
    chunk = text[text.find("{"):text.rfind("}") + 1]
    try:
        obj = json.loads(chunk)
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    name = str(obj.get("tool") or obj.get("name") or "").strip()
    if name not in known:
        return None
    args = obj.get("args") if isinstance(obj.get("args"), dict) else {}
    return FunctionCall(id=f"call_{name}", name=name, args=args)


def _make(cfg: dict) -> PipelineEngine:
    """Built from the ids stored in the panel, resolved through the registry."""
    from memory.config_manager import get_provider_config
    from . import registry

    def part(slot: str):
        pid = str(cfg.get(slot) or "").strip()
        return registry.build(pid, get_provider_config(pid)) if pid else None

    llm = part("llm")
    if llm is None:
        raise RuntimeError("the pipeline engine needs a language model")
    return PipelineEngine(llm, part("stt"), part("tts"),
                          config=cfg.get("live_config"), log=cfg.get("log"))


PROVIDER = {
    "id": "pipeline",
    "kind": "engine",
    "label": "Local pipeline",
    "hint": "Speech recognition, a language model and speech synthesis, assembled",
    "requires": (),
    "needs": (),        # its parts are chosen in the panel, not typed in
    "caps": {},         # taken from whatever fills its slots
    "factory": _make,
}
