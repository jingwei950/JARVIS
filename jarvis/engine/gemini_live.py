"""The Gemini Live engine: speech in, speech out, tools in between, over one connection.

Matches the old voice loop:
- model ladder with failover (quota: 5 min cooldown; model gone: 6 h)
- audio out, input and output transcription, session resumption, sliding-window compression,
  a prebuilt voice, and optional proactive audio, VAD tuning, media resolution and thinking
- the six mic gates, an echo guard after speech, the wake word while asleep, sleep after
  120 s without speech, push-to-talk
- reconnects on voice or device change, a 30 s stall, quota, network errors (3 s to 60 s
  backoff) and an invalid key
- a one- or two-sentence summary of the session, saved on exit for the next briefing
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jarvis.audio.dsp import EchoGuard, meter, to_db, visemes
from jarvis.audio.gate import GateState, Route, route
from jarvis.core.config import MEMORY_DIR
from jarvis.sdk.schema import gemini_declaration

from . import prompt
from .base import Engine

log = logging.getLogger("jarvis.engine.gemini")

# Tried in order. Google retired the two preview models the old app used on 2026-11-17;
# gemini-3.8-live is the stable replacement. Override with "live_models" in settings.
LIVE_MODELS = [
    "models/gemini-3.8-live",
    "models/gemini-3.1-flash-live-preview",
    "models/gemini-2.5-flash-native-audio-preview-12-2025",
]
SUMMARY_MODEL = "gemini-3.5-flash-lite"  # 2.5 is retired for new keys
API_VERSION = "v1beta"
VOICES = ("Charon", "Puck", "Kore", "Fenrir", "Aoede")
QUOTA_COOLDOWN = 300.0
GONE_COOLDOWN = 6 * 3600.0
STALL_AFTER = 30.0
SLEEP_AFTER = 120.0
BACKOFF = (3.0, 60.0)
# Local voice activity, so the HUD shows listening the moment you speak (Gemini's own
# transcript arrives a second or two later).
VOICE_DB = -45.0        # never call anything quieter than this a voice
VOICE_OVER_FLOOR = 12.0  # dB above the room's noise floor
VOICE_BLOCKS = 3         # about 240 ms of voice before it counts
VOICE_HANG = 1.0         # s of quiet before a turn counts as finished
REPLY_GIVE_UP = 6.0      # s to wait for any reply to a short sound before going back to standby
WAKE_GRACE = 6.0         # s to start talking after the wake word


class InvalidKey(Exception):
    pass


def classify(exc: BaseException) -> str:
    """quota | gone | key | network | other, from an API or socket error."""
    text = f"{type(exc).__name__} {getattr(exc, 'code', '')} {getattr(exc, 'status', '')} {exc}".lower()
    if any(s in text for s in ("api key not valid", "api_key_invalid", "permission_denied", " 401", " 403",
                               "invalid api key", "unauthenticated")):
        return "key"
    if any(s in text for s in ("resource_exhausted", "quota", " 429", "rate limit")):
        return "quota"
    if any(s in text for s in ("not_found", "not found", " 404", "is not supported", "unsupported model")):
        return "gone"
    if any(s in text for s in ("connection", "timeout", "timed out", "network", "socket", "eof", "1006", "1011",
                               "temporarily", "unavailable", "gaierror", "closed")):
        return "network"
    return "other"


@dataclass
class Ladder:
    models: list[str] = field(default_factory=lambda: list(LIVE_MODELS))
    cooldown_until: dict[str, float] = field(default_factory=dict)

    def candidates(self, now: float | None = None) -> list[str]:
        now = now or time.monotonic()
        ready = [m for m in self.models if self.cooldown_until.get(m, 0) <= now]
        return ready or sorted(self.models, key=lambda m: self.cooldown_until.get(m, 0))[:1]

    def cool(self, model: str, seconds: float, now: float | None = None) -> None:
        self.cooldown_until[model] = (now or time.monotonic()) + seconds


def build_config(settings: dict[str, Any], system_instruction: str, declarations: list[dict[str, Any]],
                 resume_handle: str | None) -> Any:
    from google.genai import types as t

    voice = settings.get("voice_name") or "Charon"
    if voice not in VOICES:
        voice = "Charon"
    cfg: dict[str, Any] = {
        "response_modalities": ["AUDIO"],
        "system_instruction": system_instruction,
        "speech_config": t.SpeechConfig(voice_config=t.VoiceConfig(
            prebuilt_voice_config=t.PrebuiltVoiceConfig(voice_name=voice))),
        "input_audio_transcription": t.AudioTranscriptionConfig(),
        "output_audio_transcription": t.AudioTranscriptionConfig(),
        "session_resumption": t.SessionResumptionConfig(handle=resume_handle),
        "context_window_compression": t.ContextWindowCompressionConfig(sliding_window=t.SlidingWindow()),
        "tools": [t.Tool(function_declarations=[gemini_declaration(d) for d in declarations])] if declarations else [],
    }
    if settings.get("proactive_audio"):
        cfg["proactivity"] = t.ProactivityConfig(proactive_audio=True)
    tuning = settings.get("turn_tuning") or {}
    if tuning:
        aad: dict[str, Any] = {}
        if tuning.get("start_sensitivity") in ("high", "low"):
            aad["start_of_speech_sensitivity"] = f"START_SENSITIVITY_{tuning['start_sensitivity'].upper()}"
        if tuning.get("end_sensitivity") in ("high", "low"):
            aad["end_of_speech_sensitivity"] = f"END_SENSITIVITY_{tuning['end_sensitivity'].upper()}"
        for k in ("prefix_padding_ms", "silence_duration_ms"):
            if isinstance(tuning.get(k), int):
                aad[k] = tuning[k]
        if aad:
            cfg["realtime_input_config"] = t.RealtimeInputConfig(
                automatic_activity_detection=t.AutomaticActivityDetection(**aad))
    if settings.get("media_resolution") in ("low", "medium", "high"):
        cfg["media_resolution"] = f"MEDIA_RESOLUTION_{settings['media_resolution'].upper()}"
    if settings.get("thinking_enabled") is False:
        cfg["thinking_config"] = t.ThinkingConfig(thinking_budget=0)
    elif isinstance(settings.get("thinking_budget"), int):
        cfg["thinking_config"] = t.ThinkingConfig(thinking_budget=settings["thinking_budget"])
    return t.LiveConnectConfig(**cfg)


class GeminiLiveEngine(Engine):
    """Talks to Gemini Live. Audio devices and the connection can be swapped out for tests."""

    def __init__(self, assistant: Any, *, mic: Any = None, speaker: Any = None, wake: Any = None,
                 client: Any = None, connect: Callable[..., Any] | None = None) -> None:
        super().__init__(assistant)
        self.s = assistant.settings
        custom = self.s.get("live_models")
        self.ladder = Ladder(list(custom) if isinstance(custom, list) and custom else list(LIVE_MODELS))
        self._discovered = False
        self.gate = GateState(push_to_talk=bool(self.s.get("push_to_talk_enabled")))
        self.echo = EchoGuard()
        self._mic, self._speaker, self._wake = mic, speaker, wake
        self._client = client
        self._connect = connect
        self.session: Any = None
        self.model = ""
        self.resume_handle: str | None = None
        self._reconnect = asyncio.Event()
        self._key_changed = asyncio.Event()
        self._tasks: list[asyncio.Task[Any]] = []
        self._last_speech = time.monotonic()
        self._last_server = time.monotonic()
        self._awaiting_reply_since: float | None = None
        self._user_text = ""
        self._model_text = ""
        self._history: list[tuple[str, str]] = []
        self._speaking_reported = False
        self._tool_tasks: set[asyncio.Task[Any]] = set()
        self._hotkeys: Any = None
        self._floor_db = -35.0  # starts high and settles to the room within a couple of seconds
        self._blocks_heard = 0
        self._voiced_run = 0
        self._last_voice = 0.0
        self._voiced_turn = False
        self._listen_since = 0.0
        self._thinking_since: float | None = None
        self.wake_enabled = self.s.get("wake_word_enabled", True) is not False

    # --- setup -----------------------------------------------------------------------

    def _api_key(self) -> str:
        import os

        return str(self.s.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY") or "")

    def _make_client(self) -> Any:
        if self._client is None:
            from google import genai
            from google.genai import types as t

            # Live and preview models are served on v1beta; this SDK defaults to v1, where the
            # Live socket answers 404 for them.
            self._client = genai.Client(api_key=self._api_key(),
                                        http_options=t.HttpOptions(api_version=API_VERSION))
        return self._client

    def _open(self, model: str, config: Any) -> Any:
        if self._connect is not None:
            return self._connect(model=model, config=config)
        return self._make_client().aio.live.connect(model=model, config=config)

    def _devices(self) -> None:
        loop = asyncio.get_running_loop()
        if self._mic is None:
            from jarvis.audio.devices import Microphone

            self._mic = Microphone(loop, self.s.get("input_device"))
        if self._speaker is None:
            from jarvis.audio.devices import Speaker

            self._speaker = Speaker(self.s.get("output_device"))
        if self._wake is None and self.wake_enabled:
            from jarvis.audio.devices import WakeWord

            self._wake = WakeWord()
            self._wake.load()
        for dev in (self._mic, self._speaker):
            if hasattr(dev, "start"):
                dev.start()

    def system_prompt(self) -> str:
        a = self.a
        names = [d["name"] for d in a.registry.declarations()]
        return prompt.build(self.s.all(), names, plugin_context=a.registry.prompt_context(a.ctx_for),
                            memory_block=a.memory_block() if hasattr(a, "memory_block") else "",
                            last_session=_last_summary())

    # --- run -------------------------------------------------------------------------

    async def run(self) -> None:
        if not self._api_key():
            self.a.set_state("error", "Add your Gemini API key in settings to start.")
            log.error("no Gemini API key: set gemini_api_key in config/settings.json or GEMINI_API_KEY")
            return
        try:
            self._devices()
        except Exception as exc:  # noqa: BLE001
            self.a.set_state("error", f"Audio devices failed: {exc}")
            log.exception("audio devices failed")
            return
        self._tasks = [asyncio.create_task(self._mic_loop(), name="mic"),
                       asyncio.create_task(self._watch(), name="watch")]
        from jarvis.audio.hotkeys import GlobalPTT

        self._hotkeys = GlobalPTT(asyncio.get_running_loop(), self.handle)
        self._hotkeys.start()
        self.a.asleep = False
        try:
            await self._connection_loop()
        finally:
            for t in self._tasks:
                t.cancel()

    async def _connection_loop(self) -> None:
        backoff = BACKOFF[0]
        while True:
            self._reconnect.clear()
            self.a.set_state("thinking" if not self.session else self.a.state, "connecting")
            last_error: BaseException | None = None
            connected = False
            for model in self.ladder.candidates():
                try:
                    await self._session(model)
                    connected = True
                    backoff = BACKOFF[0]
                    break  # the session ended on purpose (reconnect asked); start again
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    kind = classify(exc)
                    log.warning("Live session on %s ended: %s (%s)", model, exc, kind)
                    if kind == "quota":
                        self.ladder.cool(model, QUOTA_COOLDOWN)
                        continue
                    if kind == "gone":
                        self.ladder.cool(model, GONE_COOLDOWN)
                        continue
                    if kind == "key":
                        self.a.set_state("error", "Your Gemini API key was refused. Update it in settings.")
                        self._key_changed.clear()
                        await self._key_changed.wait()
                        self._client = None
                        break
                    break  # network or other: back off below
            if connected:
                continue
            if (last_error is not None and classify(last_error) == "gone" and not self._discovered
                    and all(self.ladder.cooldown_until.get(m, 0) > time.monotonic() for m in self.ladder.models)):
                found = await self._discover_models()
                if found:
                    continue
            if last_error is not None and classify(last_error) not in ("key",):
                self.a.set_state("error", "Reconnecting…")
                await asyncio.sleep(backoff)
                backoff = min(BACKOFF[1], backoff * 2)

    async def _discover_models(self) -> list[str]:
        """Every listed model is gone: ask the API which Live models this key can use."""
        self._discovered = True
        found: list[str] = []
        try:
            pager = await self._make_client().aio.models.list()
            async for m in pager:
                if "bidiGenerateContent" in (m.supported_actions or []) and m.name not in self.ladder.models:
                    found.append(m.name)
        except Exception as exc:  # noqa: BLE001
            log.warning("couldn't list models: %s", exc)
            return []
        found.sort(key=lambda n: ("preview" in n, n), reverse=False)
        if found:
            log.warning("listed Live models are gone; trying %s (set live_models in settings to pin one)", found)
            self.ladder.models = found + self.ladder.models
        else:
            log.error("this API key can't use any Gemini Live model; check Google AI Studio")
            self.a.set_state("error", "No Gemini Live model is available for this API key.")
            self._key_changed.clear()
            await self._key_changed.wait()  # try again once a new key is saved
            self._client = None
            self._discovered = False
            self.ladder.cooldown_until.clear()
        return found

    async def _session(self, model: str) -> None:
        config = build_config(self.s.all(), self.system_prompt(), self.a.registry.declarations(), self.resume_handle)
        async with self._open(model, config) as session:
            self.session, self.model = session, model
            self._last_server = time.monotonic()
            log.info("connected to %s", model)
            self.a.set_state("sleeping" if self.a.asleep else "standby")
            receiver = asyncio.create_task(self._receive(session))
            waiter = asyncio.create_task(self._reconnect.wait())
            try:
                done, _ = await asyncio.wait({receiver, waiter}, return_when=asyncio.FIRST_COMPLETED)
                if receiver in done:
                    receiver.result()  # re-raise a receive error
            finally:
                for t in (receiver, waiter):
                    t.cancel()
                self.session = None

    # --- receive ---------------------------------------------------------------------

    async def _receive(self, session: Any) -> None:
        while True:
            async for msg in session.receive():
                self._last_server = time.monotonic()
                await self._on_message(session, msg)

    async def _on_message(self, session: Any, msg: Any) -> None:
        if msg.session_resumption_update and msg.session_resumption_update.new_handle:
            self.resume_handle = msg.session_resumption_update.new_handle
        if msg.go_away is not None:
            log.info("server asked to reconnect (go_away)")
            self.request_reconnect()
        if msg.tool_call and msg.tool_call.function_calls:
            for fc in msg.tool_call.function_calls:
                task = asyncio.create_task(self._tool(session, fc))
                self._tool_tasks.add(task)
                task.add_done_callback(self._tool_tasks.discard)
        sc = msg.server_content
        if sc is None:
            return
        if sc.input_transcription and sc.input_transcription.text:
            self._user_text += sc.input_transcription.text
            self._last_speech = time.monotonic()
            self.heard(self._user_text.strip(), final=False)
            if self.a.state in ("standby", "listening"):
                self.a.set_state("listening")
            self._awaiting_reply_since = time.monotonic()
        if sc.model_turn and sc.model_turn.parts:
            for part in sc.model_turn.parts:
                data = getattr(part, "inline_data", None)
                if data is not None and data.data and (data.mime_type or "").startswith("audio/"):
                    self._play(data.data)
        if sc.output_transcription and sc.output_transcription.text:
            self._model_text += sc.output_transcription.text
            self.bus.emit("transcript", {"role": "jarvis", "text": self._model_text.strip(), "final": False})
        if sc.interrupted:
            self._speaker.clear()
            self._finish_turn(interrupted=True)
        if sc.turn_complete:
            self._finish_turn()

    def _play(self, pcm: bytes) -> None:
        self._awaiting_reply_since = None
        self._thinking_since = None
        self._finish_user_text()
        self._speaker.play(pcm)
        self._last_speech = time.monotonic()
        lvl = meter(_rms(pcm))
        self.echo.note_output(_rms(pcm))
        self.bus.emit("visemes", {"frames": visemes(pcm), "hop": 20, "at": time.time()})
        if not self._speaking_reported:
            self._speaking_reported = True
            self.a.set_state("speaking")
        self.level(0.0, lvl)

    def _finish_user_text(self) -> None:
        if self._user_text.strip():
            text = self._user_text.strip()
            self.heard(text, final=True)
            self._history.append(("user", text))
        self._user_text = ""

    def _finish_turn(self, interrupted: bool = False) -> None:
        self._finish_user_text()
        if self._model_text.strip():
            text = self._model_text.strip()
            self.bus.emit("transcript", {"role": "jarvis", "text": text, "final": True})
            self._history.append(("jarvis", text + (" (interrupted)" if interrupted else "")))
        self._model_text = ""
        self._speaking_reported = False
        self._awaiting_reply_since = None

    async def _tool(self, session: Any, fc: Any) -> None:
        from google.genai import types as t

        self._awaiting_reply_since = None
        self._thinking_since = None
        self.a.set_state("thinking", fc.name)
        text = await self.a.run_tool(fc.name, dict(fc.args or {}))
        spec = self.a.registry.tools.get(fc.name)
        kwargs: dict[str, Any] = {"id": fc.id, "name": fc.name, "response": {"result": text}}
        if spec is not None and not spec.blocking:
            kwargs["scheduling"] = spec.scheduling.upper()
        try:
            await session.send_tool_response(function_responses=[t.FunctionResponse(**kwargs)])
        except Exception as exc:  # noqa: BLE001
            log.warning("tool response for %s not sent: %s", fc.name, exc)
        self._awaiting_reply_since = time.monotonic()

    # --- microphone ------------------------------------------------------------------

    async def _mic_loop(self) -> None:
        from google.genai import types as t

        while True:
            block = await self._mic.queue.get()
            level = _rms(block)
            now = time.monotonic()
            self.gate.asleep = self.a.asleep
            self.gate.muted = self.a.muted
            self.gate.speaking = bool(self._speaker.speaking)
            if self.gate.speaking:  # the echo tail starts when playback actually ends
                self.echo.note_output(float(getattr(self._speaker, "level", 0.0) or 0.0), now)
            self.gate.in_echo_tail = (not self.gate.speaking) and self.echo.in_tail(now)
            speech = self.echo.is_speech(level) if self.gate.in_echo_tail else False
            where, _why = route(self.gate, speech)
            if not self.gate.speaking:
                self.level(meter(level) if where == Route.MODEL else 0.0, 0.0, to_db(level))
            if where == Route.WAKE:
                if self._wake is not None and self._wake.heard(block):
                    await self.wake_up()
                continue
            if where != Route.MODEL or self.session is None:
                self._voiced_run = 0
                continue
            self._voice_activity(to_db(level), now)
            try:
                await self.session.send_realtime_input(audio=t.Blob(data=block, mime_type="audio/pcm;rate=16000"))
            except Exception as exc:  # noqa: BLE001
                log.debug("audio not sent: %s", exc)

    def _voice_activity(self, db: float, now: float) -> None:
        """Track the noise floor and flip the HUD to listening while the user talks."""
        self._blocks_heard += 1
        if db < self._floor_db + 6.0:
            k = 0.2 if self._blocks_heard < 25 else 0.03  # learn the room fast at first
            self._floor_db = (1 - k) * self._floor_db + k * db
        if self._blocks_heard < 25:
            return
        voiced = db > max(VOICE_DB, self._floor_db + VOICE_OVER_FLOOR)
        self._voiced_run = self._voiced_run + 1 if voiced else 0
        if self._voiced_run >= VOICE_BLOCKS:
            self._last_voice = self._last_speech = now
            self._voiced_turn = True
            # Standby, or a pause we took for the end of a turn: not a tool or a reply in progress.
            if self.a.state == "standby" or (self.a.state == "thinking" and self._thinking_since is not None):
                self._thinking_since = None
                self._listen_since = now
                self.a.set_state("listening")

    def _turn_watch(self, now: float) -> None:
        state = self.a.state
        if state == "listening":
            if self._voiced_turn and now - self._last_voice > VOICE_HANG:
                self._voiced_turn = False
                self._thinking_since = now
                self.a.set_state("thinking")
            elif not self._voiced_turn and now - self._listen_since > WAKE_GRACE:
                self.a.set_state("standby")
        elif state == "thinking" and self._thinking_since is not None and not self._tool_tasks:
            if now - max(self._thinking_since, self._last_server) > REPLY_GIVE_UP:
                self._thinking_since = None
                self._awaiting_reply_since = None
                self.a.set_state("standby")

    # --- watchdogs -------------------------------------------------------------------

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(0.2)
            now = time.monotonic()
            self._turn_watch(now)
            if (self._awaiting_reply_since is not None and self.session is not None
                    and now - max(self._awaiting_reply_since, self._last_server) > STALL_AFTER):
                log.warning("no reply for %.0f s; reconnecting", STALL_AFTER)
                self._awaiting_reply_since = None
                self.request_reconnect()
            if (self.wake_enabled and self._wake is not None and getattr(self._wake, "available", True)
                    and not self.a.asleep and not self._speaker.speaking and not self._tool_tasks
                    and now - self._last_speech > SLEEP_AFTER):
                await self.go_to_sleep()
            if not self._speaker.speaking and self.a.state == "speaking":
                self.a.set_state("standby")

    # --- commands --------------------------------------------------------------------

    def request_reconnect(self) -> None:
        self._reconnect.set()

    async def wake_up(self) -> None:
        self.a.asleep = False
        self._last_speech = self._listen_since = time.monotonic()
        self._voiced_turn = False
        self.a.set_state("listening")
        self.bus.emit("wake", {})

    async def go_to_sleep(self) -> None:
        self.a.asleep = True
        self._speaker.clear()
        self.a.set_state("sleeping")

    def say(self, text: str) -> None:
        """Have JARVIS say something (used by plugins and routines)."""
        session = self.session
        if session is None:
            super().say(text)
            return
        asyncio.get_running_loop().create_task(self._send_text(
            f"[Say this to the user now, in your own words and voice: {text}]"))

    async def _send_text(self, text: str) -> None:
        from google.genai import types as t

        if self.session is None:
            return
        await self.session.send_client_content(turns=t.Content(role="user", parts=[t.Part(text=text)]),
                                               turn_complete=True)
        self._awaiting_reply_since = time.monotonic()

    async def handle(self, m: dict[str, Any]) -> None:
        kind = m.get("type")
        if kind == "input.text":
            text = str(m.get("text", "")).strip()
            if text:
                if self.a.asleep:
                    await self.wake_up()
                self.heard(text, final=True)
                self._history.append(("user", text))
                self.a.set_state("thinking")
                await self._send_text(text)
        elif kind == "interrupt":
            self._speaker.clear()
            self._finish_turn(interrupted=True)
            self.a.set_state("standby")
        elif kind == "wake":
            await self.wake_up()
        elif kind == "sleep":
            await self.go_to_sleep()
        elif kind == "ptt.down":
            self.gate.ptt_held = True
        elif kind == "ptt.up":
            self.gate.ptt_held = False
        elif kind == "settings.changed":
            changed = set(m.get("keys", []))
            self.gate.push_to_talk = bool(self.s.get("push_to_talk_enabled"))
            if "gemini_api_key" in changed:
                self._client = None
                self._key_changed.set()
            if changed & {"voice_name", "input_device", "output_device", "proactive_audio", "turn_tuning",
                          "media_resolution", "thinking_enabled", "conversation_language"}:
                if changed & {"input_device", "output_device"}:
                    for dev in (self._mic, self._speaker):
                        dev.stop()
                    self._mic = self._speaker = None
                    self._devices()
                self.request_reconnect()

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        if self._hotkeys is not None:
            self._hotkeys.stop()
        await self.save_summary()
        for dev in (self._mic, self._speaker):
            if dev is not None and hasattr(dev, "stop"):
                try:
                    dev.stop()
                except Exception:  # noqa: BLE001
                    pass

    # --- session summary -------------------------------------------------------------

    async def save_summary(self, generate: Callable[[str], Awaitable[str]] | None = None) -> str:
        if len(self._history) < 2:
            return ""
        convo = "\n".join(f"{who}: {text}" for who, text in self._history[-40:])
        ask = ("Summarise this conversation between a user and their assistant in one or two short sentences, "
               "for the assistant to recall next time. Plain text only.\n\n" + convo)
        try:
            if generate is None:
                generate = _local_summariser()
            if generate is None:
                client = self._make_client()

                async def generate(p: str) -> str:
                    r = await client.aio.models.generate_content(model=SUMMARY_MODEL, contents=p)
                    return (r.text or "").strip()

            summary = await asyncio.wait_for(generate(ask), 70)
        except Exception as exc:  # noqa: BLE001
            log.warning("session summary not saved: %s", exc)
            return ""
        if summary:
            _save_summary(summary)
        return summary


def _local_summariser() -> Callable[[str], Awaitable[str]] | None:
    """The summary from this machine's local model, when the ENGINE tab keeps background jobs local."""
    try:
        from jarvis import compat

        if not compat.activate():
            return None
        from core import gemini  # the vendored LVIII module

        if not gemini.local_first():
            return None
    except Exception:  # noqa: BLE001
        return None

    async def generate(p: str) -> str:
        return await asyncio.to_thread(gemini.text, p, gemini.SMART, None, 60_000)

    return generate


def _rms(pcm: bytes) -> float:
    from jarvis.audio.dsp import rms

    return rms(pcm)


def _sessions_file() -> Path:
    return MEMORY_DIR / "sessions.json"


def _last_summary() -> str:
    try:
        items = json.loads(_sessions_file().read_text("utf-8"))
        return str(items[-1]["summary"]) if items else ""
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return ""


def _save_summary(summary: str) -> None:
    path = _sessions_file()
    try:
        items = json.loads(path.read_text("utf-8")) if path.exists() else []
    except (OSError, ValueError):
        items = []
    items = (items + [{"summary": summary, "at": time.strftime("%Y-%m-%d %H:%M")}])[-3:]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), "utf-8")
    tmp.replace(path)
