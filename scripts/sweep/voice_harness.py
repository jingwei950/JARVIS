"""The whole local voice conversation, offline. Child process of ``voice.py``.

    python scripts/sweep/voice_harness.py <copy of the repo> <out.json> <scenario>

Runs the REAL ``JarvisLive.run()`` loop with the REAL pipeline engine. Only the ends are
stand-ins: a microphone the scenario talks into, a speaker that takes as long as the sound
lasts and remembers what it played, a recogniser that returns the sentence the scenario
said, a model that follows a script and remembers what it was told, and a voice whose
samples name the sentence they belong to. So a scenario checks what the user would notice:
what was heard, what the model is told about the conversation, and what still ran.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import io
import json
import os
import re
import sys
import threading
import time
import traceback
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import guards  # noqa: E402

guards.install()

import numpy as np  # noqa: E402

ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2])
NAME = sys.argv[3]
sys.path.insert(0, str(ROOT))
os.environ["HOME"] = str(ROOT / "_home")
os.environ.pop("MARK_NO_TIMING", None)
(ROOT / "_home").mkdir(exist_ok=True)
(ROOT / "config").mkdir(exist_ok=True)
(ROOT / "config" / "api_keys.json").write_text(json.dumps({"gemini_api_key": "sweep-not-a-real-key"}))

MIC_RATE, SPK_RATE, BLOCK = 16000, 24000, 1024
CONSOLE = io.StringIO()


# --- the ends of the conversation -----------------------------------------------------


class Speaker:
    """Takes as long as the sound lasts, and remembers which sentence each sample was from."""

    played: list[tuple[float, int, float]] = []   # when, sentence number, seconds

    def __init__(self, *a: Any, **k: Any) -> None:
        self.latency = 0.05
        self.active = True

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.active = False

    close = abort = stop

    def write(self, data: bytes) -> bool:
        pcm = np.frombuffer(data, dtype=np.int16)
        now = time.monotonic()
        for n in np.unique(pcm):
            Speaker.played.append((now, int(n) - 1000, float((pcm == n).sum()) / SPK_RATE))
        time.sleep(pcm.size / SPK_RATE)
        return False


class Mic:
    """A microphone that is quiet unless the scenario is talking."""

    callback: Callable[..., None] | None = None
    loud = False
    last_loud = 0.0

    def __init__(self, *a: Any, callback: Any = None, **k: Any) -> None:
        Mic.callback = staticmethod(callback) if callback else None
        self.latency = 0.05
        self.active = True

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.active = False

    close = abort = stop

    @staticmethod
    def pump() -> None:
        t = np.arange(BLOCK) / MIC_RATE
        voice = (np.sin(2 * np.pi * 220 * t) * 9000).astype(np.int16).reshape(-1, 1)
        quiet = np.zeros((BLOCK, 1), dtype=np.int16)
        due = time.monotonic()
        while True:
            due += BLOCK / MIC_RATE
            time.sleep(max(0.0, due - time.monotonic()))
            if Mic.callback:
                loud = Mic.loud
                Mic.callback(voice if loud else quiet, BLOCK, None, None)
                if loud:
                    Mic.last_loud = time.monotonic()


class STT:
    caps: dict[str, Any] = {}
    model = "stand-in"
    says: list[str] = []

    async def transcribe(self, pcm: bytes, sample_rate: int = 16000, language: str = "", log: Any = None) -> str:
        await asyncio.sleep(0.05)
        return STT.says.pop(0) if STT.says else ""


class TTS:
    """Sentence n is a run of samples all worth 1000 + n."""

    caps: dict[str, Any] = {}
    model = "stand-in"
    sentences: list[str] = []
    seconds = 0.6
    pace = 0.0             # how long making a tenth of a second takes

    async def speak(self, text: str, voice: str = "") -> Any:
        TTS.sentences.append(text)
        n = len(TTS.sentences) - 1
        for _ in range(int(TTS.seconds * 10)):
            await asyncio.sleep(TTS.pace)
            yield np.full(SPK_RATE // 10, 1000 + n, dtype=np.int16).tobytes()


class LLM:
    """Follows ``script``: one list of steps per request. A step is text, a number of
    seconds to wait, a list of calls, or an exception to raise."""

    caps = {"tools": True, "tool_format": "openai", "vision": True}
    model = "stand-in"
    timeout = 60.0
    script: list[list[Any]] = []
    told: list[list[dict[str, Any]]] = []
    finished: list[bool] = []

    async def chat(self, messages: list[dict[str, Any]], tools: Any = None, **kw: Any) -> Any:
        from providers.base import FunctionCall

        LLM.told.append(copy.deepcopy(messages))
        LLM.finished.append(False)
        me = len(LLM.finished) - 1
        for step in LLM.script.pop(0) if LLM.script else ["Nothing more was scripted."]:
            if isinstance(step, (int, float)):
                await asyncio.sleep(step)
            elif isinstance(step, Exception):
                raise step
            elif isinstance(step, list):
                yield {"tool_calls": [FunctionCall(id=i, name=n, args=a) for i, n, a in step]}
            else:
                await asyncio.sleep(0)
                yield {"text": step}
        LLM.finished[me] = True


# --- driving it -------------------------------------------------------------------------


class Talk:
    """What a scenario can do to JARVIS, and what it can see."""

    def __init__(self, live: Any, ui: Any, assistant: Any) -> None:
        self.live, self.ui, self.a = live, ui, assistant
        self.logs: list[str] = []
        self.states: list[str] = []
        self.ran: list[str] = []
        self.sessions = 0
        self.problems: list[str] = []
        self.esc_at = 0.0

    # the user
    def ask(self, text: str, seconds: float = 0.5) -> None:
        """Say something on open mic."""
        STT.says.append(text)
        Mic.loud = True
        time.sleep(seconds)
        Mic.loud = False

    def type(self, text: str) -> None:
        self.ui.on_text_command(text)

    def esc(self) -> None:
        """Esc from the HUD: arrives on a thread that is not the voice loop's."""
        self.esc_at = time.monotonic()
        self.ui.on_interrupt()

    # waiting
    def until(self, what: str, cond: Callable[[], Any], timeout: float = 8.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.01)
        self.problems.append(f"never happened: {what}")
        return False

    def heard(self, text: str) -> float:
        """Seconds of this sentence that came out of the speaker."""
        return round(sum(s for _, n, s in list(Speaker.played)
                         if 0 <= n < len(TTS.sentences) and TTS.sentences[n] == text), 2)

    def hears(self, text: str, seconds: float = 0.0, timeout: float = 8.0) -> bool:
        want = seconds or TTS.seconds - 0.05
        return self.until(f"{text!r} heard for {want:.2f}s (heard {self.heard(text)}s)",
                          lambda: self.heard(text) >= want, timeout)

    def sound_since(self, at: float) -> float:
        return round(sum(s for t, _, s in list(Speaker.played) if t > at), 2)

    # checking
    def check(self, ok: Any, problem: str) -> None:
        if not ok:
            self.problems.append(problem)

    def quiet_after_esc(self, wait: float = 1.0) -> None:
        time.sleep(wait)
        extra = self.sound_since(self.esc_at + 0.05)
        self.check(extra <= 0.25, f"{extra}s of sound started after Esc")

    def standing_by(self) -> None:
        self.check(self.a.state == "standby", f"the HUD is stuck on {self.a.state!r}")

    def said(self, *words: str) -> bool:
        return any(all(w.lower() in line.lower() for w in words) for line in self.logs)


def spoken(messages: list[dict[str, Any]]) -> str:
    """Everything JARVIS is on record as having said."""
    return "\n".join(str(m.get("content") or "") for m in messages if m["role"] == "assistant")


def history_faults(messages: list[dict[str, Any]]) -> list[str]:
    """Every tool call is followed directly by its result, and no result stands alone."""
    out: list[str] = []
    waiting: list[str] = []
    for m in messages:
        if m["role"] == "tool":
            if m["tool_call_id"] in waiting:
                waiting.remove(m["tool_call_id"])
            else:
                out.append(f"a result with no call: {m['tool_call_id']}")
            continue
        if waiting:
            out.append(f"no result for {waiting} before the next {m['role']} message")
            waiting = []
        waiting = [c["id"] for c in m.get("tool_calls") or []]
    if waiting:
        out.append(f"no result for {waiting}")
    return out


# --- scenarios --------------------------------------------------------------------------

LONG = [f"This is sentence {w}." for w in ("one", "two", "three", "four", "five", "six")]
NEXT = ["The next reply starts here.", "And it ends here."]


def _script(*replies: list[Any]) -> None:
    LLM.script[:] = [[s + " " if isinstance(s, str) else s for s in r] for r in replies]


def esc_mid_reply(t: Talk) -> None:
    """Esc in the second sentence: silence, the model stops, the next reply is whole."""
    TTS.pace = 0.02
    _script([x for s in LONG for x in (s, 0.1)], NEXT)
    t.ask("tell me a long story")
    t.hears(LONG[1], 0.4)
    t.esc()
    t.quiet_after_esc()
    t.check(not LLM.finished[0], "the model kept writing after Esc")
    t.standing_by()
    t.check(t.said("interrupted"), "the log does not say it was interrupted")
    t.ask("go on")
    for s in NEXT:
        t.hears(s)
    if len(LLM.told) > 1:
        said = spoken(LLM.told[1])
        t.check(LONG[0] in said, f"the heard sentence is not in the conversation: {said!r}")
        t.check(LONG[3] not in said, f"sentences nobody heard are in the conversation: {said!r}")
        t.check("cut off" in said, f"the reply is not marked as cut off: {said!r}")
    t.until("the next reply in the log", lambda: t.said("JARVIS:", NEXT[0], NEXT[1]), 3)
    t.check(not any(LONG[0] in x and NEXT[0] in x for x in t.logs), "two replies ran together in the log")
    t.check(not any("long story" in x and "go on" in x for x in t.logs), "two turns ran together in the log")


def esc_while_playing_out(t: Talk) -> None:
    """The whole reply is made already and still playing: only what was heard is kept."""
    _script(LONG, NEXT)
    t.ask("tell me a long story")
    t.hears(LONG[1], 0.4)
    t.check(LLM.finished == [True], "the scenario needs the model to have finished")
    t.esc()
    t.quiet_after_esc()
    t.standing_by()
    t.ask("go on")
    for s in NEXT:
        t.hears(s)
    said = spoken(LLM.told[-1])
    t.check(LONG[0] in said and "cut off" in said, f"the heard part is not kept as cut off: {said!r}")
    t.check(LONG[4] not in said, f"sentences nobody heard are in the conversation: {said!r}")


def esc_when_silent(t: Talk) -> None:
    """Esc with nothing going on: no log line, and the next reply is whole."""
    _script(NEXT, ["Second answer."])
    t.esc()
    time.sleep(0.3)
    t.check(not t.said("interrupted"), "Esc while silent said it interrupted something")
    t.ask("hello")
    for s in NEXT:
        t.hears(s)
    t.until("the HUD back on standby", lambda: t.a.state == "standby", 3)
    time.sleep(0.4)
    t.esc()
    time.sleep(0.3)
    t.check(not t.said("interrupted"), "Esc after a finished reply said it interrupted something")
    t.ask("and again")
    t.hears("Second answer.")
    t.check("cut off" not in spoken(LLM.told[-1]), "a reply heard to the end is marked as cut off")


def esc_while_thinking(t: Talk) -> None:
    """Esc before the first word: that reply never comes, the next one does."""
    _script([1.5, "Too late."], NEXT)
    t.ask("think hard")
    t.until("the model asked", lambda: LLM.told)
    time.sleep(0.2)
    t.esc()
    time.sleep(1.8)
    t.check(not t.heard("Too late."), "the stopped reply was spoken")
    t.standing_by()
    t.ask("something else")
    for s in NEXT:
        t.hears(s)
    roles = [m["role"] for m in LLM.told[-1] if m["role"] != "system"]
    t.check(all(a != b for a, b in zip(roles, roles[1:], strict=False)), f"roles do not alternate: {roles}")


def _tool(t: Talk, seconds: float, result: str = "The backup is done.", fail: bool = False,
          chat: bool = False) -> None:
    """A stand-in action that takes a while."""
    reg = t.live._action_registry
    has, run = reg.has, reg.run

    def go(name: str, args: dict[str, Any], ctx: dict[str, Any]) -> Any:
        if name != "backup":
            return run(name, args, ctx)
        t.ran.append("started")
        time.sleep(seconds)
        if chat:
            ctx["speak"]("Tell the user the backup is nearly there.")
        t.ran.append("finished")
        if fail:
            raise RuntimeError("the disk is full")
        return result

    reg.has = lambda n: n == "backup" or has(n)
    reg.run = go


CALL = [("c1", "backup", {})]


def esc_while_tool_runs(t: Talk) -> None:
    """The action finishes, quietly, and its result is known to the next reply."""
    _tool(t, 1.0)
    _script(["Starting it now.", CALL], ["The backup finished, sir."], NEXT)
    t.ask("back up my files")
    t.until("the action started", lambda: "started" in t.ran)
    t.hears("Starting it now.", 0.3)
    t.esc()
    t.until("the action finished", lambda: "finished" in t.ran)
    t.quiet_after_esc(0.8)
    t.check(len(LLM.told) == 1, "the finished action started a new reply")
    t.standing_by()
    LLM.script[:] = LLM.script[-1:]
    t.ask("what happened")
    for s in NEXT:
        t.hears(s)
    t.problems += history_faults(LLM.told[-1])
    t.check("The backup is done." in json.dumps(LLM.told[-1]), "the action's result is not in the conversation")


def ask_while_tool_runs(t: Talk) -> None:
    """A new question after Esc is answered while the old action is still running."""
    _tool(t, 5.0)
    _script(["Starting it now.", CALL], NEXT, ["Third answer."])
    t.ask("back up my files")
    t.until("the action started", lambda: "started" in t.ran)
    t.hears("Starting it now.")
    t.esc()
    time.sleep(0.4)
    t.ask("what time is it")
    for s in NEXT:
        t.hears(s)
    t.check("finished" not in t.ran, "the reply had to wait for the action")
    t.problems += history_faults(LLM.told[-1])
    t.until("the action finished", lambda: "finished" in t.ran)
    before = len(LLM.told)
    time.sleep(0.8)
    t.check(len(LLM.told) == before, "the finished action started a new reply")
    t.ask("and the backup")
    t.hears("Third answer.")
    t.problems += history_faults(LLM.told[-1])
    t.check("The backup is done." in json.dumps(LLM.told[-1]), "the action's result is not in the conversation")


def tool_talks_or_fails_after_esc(t: Talk) -> None:
    """An action that would speak half way, and then fails, does both quietly."""
    _tool(t, 1.0, fail=True, chat=True)
    _script([CALL], ["Nearly there, sir."], ["It failed, sir."], ["Sorry, sir."])
    t.ask("back up my files")
    t.until("the action started", lambda: "started" in t.ran)
    t.esc()
    t.until("the action finished", lambda: "finished" in t.ran)
    t.quiet_after_esc()
    t.check(len(LLM.told) == 1, "the action started a new reply")
    _script(NEXT)
    t.ask("what happened")
    for s in NEXT:
        t.hears(s)
    t.problems += history_faults(LLM.told[-1])
    t.check("the disk is full" in json.dumps(LLM.told[-1]), "the failure is not in the conversation")


def screenshot_after_esc(t: Talk) -> None:
    """A screenshot that lands after Esc is kept, and nobody answers it."""
    import jarvis_live

    def capture() -> Any:
        time.sleep(0.8)
        t.ran.append("finished")
        return b"not really a picture", "image/png"

    jarvis_live._capture_screen = capture
    _script([[("s1", "screen_process", {"angle": "screen", "text": "what is this"})]], ["I see a desk."])
    t.ask("look at my screen")
    t.until("the model asked", lambda: LLM.told)
    time.sleep(0.3)
    t.esc()
    t.until("the screenshot taken", lambda: "finished" in t.ran)
    t.quiet_after_esc()
    t.check(len(LLM.told) == 1, "the screenshot started a new reply")
    _script(NEXT)
    t.ask("so what was it")
    for s in NEXT:
        t.hears(s)
    t.problems += history_faults(LLM.told[-1])
    t.check("image_url" in json.dumps(LLM.told[-1]), "the screenshot is not in the conversation")
    t.check(not t.live._vision_busy, "looking at the screen again would be refused")


def esc_in_a_shortcut(t: Talk) -> None:
    """A shortcut's spoken result is interrupted like any reply."""
    from core.paths import memory_dir

    long = " ".join(LONG)
    reg = t.live._plugin_registry
    has, run = reg.has, reg.run
    reg.has = lambda n: n == "chu_lai" or has(n)
    reg.run = lambda n, a, **k: long if n == "chu_lai" else run(n, a, **k)
    memory_dir().mkdir(parents=True, exist_ok=True)
    (memory_dir() / "shortcuts.json").write_text(json.dumps({"version": 1, "shortcuts": {
        "turn off the fan": {"tool": "chu_lai", "args": {"action": "change", "power": False}}}}))
    t.live._on_voice_change()       # a new session reads the shortcuts
    t.until("a new session", lambda: t.sessions == 2)
    time.sleep(0.5)
    _script(NEXT)
    t.ask("turn off the fan")
    t.until("the shortcut being spoken", lambda: t.sound_since(0) >= 0.5)
    t.esc()
    t.quiet_after_esc()
    t.ask("thanks")
    for s in NEXT:
        t.hears(s)
    t.problems += history_faults(LLM.told[-1])
    said = spoken(LLM.told[-1])
    t.check(LONG[0] in said and LONG[4] not in said and "cut off" in said,
            f"the heard part is not kept as cut off: {said!r}")


def esc_when_muted(t: Talk) -> None:
    """Typed question with the microphone muted: the HUD still leaves SPEAKING."""
    _script(LONG, NEXT)
    t.a.set_muted(True)
    t.type("tell me a long story")
    t.hears(LONG[0], 0.3)
    t.esc()
    t.quiet_after_esc()
    t.standing_by()
    t.type("go on")
    for s in NEXT:
        t.hears(s)


def _reported() -> list[float]:
    return [float(x) for x in re.findall(r"last word to first sound\D*([\d.]+)s", CONSOLE.getvalue())]


def _timed(t: Talk, since: Callable[[], float], at_least: float) -> None:
    t.until("the report", lambda: "[Pipeline]" in CONSOLE.getvalue() and _reported(), 3)
    got = _reported()
    if len(got) != 1:
        t.problems.append(f"expected one time per reply, the report has {got}")
        return
    real = Speaker.played[0][0] - since()
    t.check(abs(got[0] - real) < 0.2, f"reported {got[0]}s, really {real:.2f}s")
    t.check(got[0] >= at_least, f"{got[0]}s leaves something out")
    report = [x for x in CONSOLE.getvalue().splitlines() if x.startswith("[Pipeline]")]
    t.check(all(x.isascii() for x in report), "the report is not plain ASCII")


def timed_open_mic(t: Talk) -> None:
    """One time, from the last word: it includes the silence that ends the turn."""
    _script([0.5, "Short answer."])
    t.ask("hello")
    last = [0.0]
    time.sleep(0.2)
    last[0] = Mic.last_loud
    t.hears("Short answer.")
    _timed(t, lambda: last[0], 0.7 + 0.5)


def timed_push_to_talk(t: Talk) -> None:
    """One time, from letting go of the key."""
    t.live._engine.auto_turn = False
    t.live._ptt_enabled = True
    _script([0.5, "Short answer."])
    t.live._on_ptt(True)
    t.ask("hello")
    time.sleep(0.2)
    released = time.monotonic()
    t.live._on_ptt(False)
    t.hears("Short answer.")
    _timed(t, lambda: released, 0.5)


def slow_first_word(t: Talk) -> None:
    """A first word that takes longer than the watchdog's limit keeps the conversation."""
    import jarvis_live

    _script(["Noted."], [6.0, "Your word is pineapple."])
    t.type("remember the word pineapple")
    t.hears("Noted.")
    jarvis_live._STALL_LIMIT = 1.0
    t.type("what was the word")
    t.hears("Your word is pineapple.", timeout=12)
    t.check(t.sessions == 1, f"the session was rebuilt ({t.sessions} sessions)")
    t.check(not t.said("stopped answering"), "a slow model was reported as dead")
    t.check("pineapple" in json.dumps(LLM.told[1]), "the conversation was lost")


def dead_model_is_recovered(t: Talk) -> None:
    """A model that never says anything at all: the session is rebuilt and works again."""
    import jarvis_live
    from providers import engine_pipeline

    jarvis_live._STALL_LIMIT = 1.0
    engine_pipeline._DEAD_AFTER = 3.0
    LLM.timeout = 0.0
    _script([3600.0], NEXT)
    t.type("hello")
    t.until("a new session", lambda: t.sessions == 2, 12)
    time.sleep(0.5)
    t.type("hello again")
    for s in NEXT:
        t.hears(s)


def model_error_is_recovered(t: Talk) -> None:
    """A server that refuses: said plainly, and the conversation goes on."""
    _script(["Noted."], [ConnectionError("refused")], NEXT)
    t.type("remember the word pineapple")
    t.hears("Noted.")
    t.type("what was it")
    t.until("the failure in the log", lambda: t.said("could not reach the language model"))
    t.type("and now")
    for s in NEXT:
        t.hears(s)
    t.check("pineapple" in json.dumps(LLM.told[-1]) and t.sessions == 1, "the conversation was lost")


# --- Gemini Live, which must not change ---------------------------------------------------


class _Msg:
    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)

    def __getattr__(self, name: str) -> Any:
        return None


class GeminiSession:
    now: Any = None

    def __init__(self) -> None:
        self.q: asyncio.Queue = asyncio.Queue()
        GeminiSession.now = self

    async def receive(self) -> Any:
        while True:
            yield await self.q.get()

    async def _ignore(self, *a: Any, **k: Any) -> None:
        pass

    send_client_content = send_realtime_input = send_tool_response = _ignore


class GeminiClient:
    def __init__(self, *a: Any, **k: Any) -> None:
        @contextlib.asynccontextmanager
        async def connect(model: str, config: Any) -> Any:
            yield GeminiSession()

        self.aio = types.SimpleNamespace(live=types.SimpleNamespace(connect=connect))


def _gemini_says(t: Talk, text: str, done: bool) -> None:
    TTS.sentences.append(text)
    pcm = np.full(int(SPK_RATE * TTS.seconds), 1000 + len(TTS.sentences) - 1, dtype=np.int16).tobytes()
    q = GeminiSession.now.q
    t.live._loop.call_soon_threadsafe(q.put_nowait, _Msg(data=pcm))
    if done:
        t.live._loop.call_soon_threadsafe(q.put_nowait, _Msg(server_content=_Msg(turn_complete=True)))


def gemini_esc(t: Talk) -> None:
    """Live: what the server still sends for the stopped reply is dropped, the next is heard."""
    _gemini_says(t, "Live one.", False)
    t.hears("Live one.", 0.2)
    t.esc()
    time.sleep(0.2)
    _gemini_says(t, "Live leftover.", True)
    time.sleep(0.8)
    t.check(not t.heard("Live leftover."), "the stopped reply went on")
    _gemini_says(t, "Live two.", True)
    t.hears("Live two.")


def gemini_silent(t: Talk) -> None:
    """Live: a server that stops answering is reconnected at the limit, as before."""
    import jarvis_live

    t.check(jarvis_live._STALL_LIMIT == 30.0, "the 30 s limit moved")
    jarvis_live._STALL_LIMIT = 1.0
    t.type("hello")
    t.until("a new session", lambda: t.sessions == 2)
    t.check(t.said("stopped answering"), "it did not say why")


SCENARIOS: dict[str, Callable[[Talk], None]] = {f.__name__: f for f in (
    esc_mid_reply, esc_while_playing_out, esc_when_silent, esc_while_thinking, esc_while_tool_runs,
    ask_while_tool_runs, tool_talks_or_fails_after_esc, screenshot_after_esc, esc_in_a_shortcut, esc_when_muted,
    timed_open_mic, timed_push_to_talk, slow_first_word, dead_model_is_recovered, model_error_is_recovered,
    gemini_esc, gemini_silent)}


# --- running one ----------------------------------------------------------------------------


def _build(gemini: bool) -> Talk:
    from jarvis import compat
    from jarvis.core.assistant import Assistant
    from jarvis.core.config import Settings
    from jarvis.engine import lviii as L

    compat.activate()
    guards.stub_models()
    sd = sys.modules["sounddevice"]
    sd.InputStream, sd.RawOutputStream = Mic, Speaker  # type: ignore[attr-defined]
    with contextlib.suppress(Exception):
        import dashboard.server as dash  # the phone dashboard would bind a real port

        dash.DashboardServer = None  # type: ignore[assignment]
    from memory import config_manager
    from providers import registry

    parts = {"llm": LLM(), "stt": STT(), "tts": TTS()}
    config_manager.get_provider_mode = lambda: "gemini" if gemini else "pipeline"
    config_manager.get_pipeline = lambda: {k: k for k in parts}
    registry.build = lambda pid, cfg: parts[pid]
    registry.missing_fields = lambda pid, cfg: []

    a = Assistant(Settings(ROOT / "settings.json"))
    ui = L.HudUI(a)
    L._install_ui_module()
    import jarvis_live

    jarvis_live.genai.Client = GeminiClient
    live = jarvis_live.JarvisLive(ui)
    t = Talk(live, ui, a)
    a.bus.subscribe(lambda e: t.logs.append(str(e.get("text", ""))) if e.get("type") in ("log", "transcript")
                    else None)
    write_log = ui.write_log
    ui.write_log = lambda text: (t.logs.append(str(text)), write_log(text))[1]

    async def nothing(*a: Any, **k: Any) -> None:
        await asyncio.sleep(3600)

    # Nothing may start a conversation of its own while a scenario is listening.
    live._routines = types.SimpleNamespace(session_started=lambda awake: None, find_builtin=lambda n: None,
                                           poke=lambda: None, shutdown=lambda: None)
    live._run_system_monitor = nothing
    opened = live._open_session

    @contextlib.asynccontextmanager
    async def counted(*a: Any, **k: Any) -> Any:
        async with opened(*a, **k) as s:
            t.sessions += 1
            yield s

    live._open_session = counted
    return t


class _Console:
    def write(self, s: str) -> int:
        return CONSOLE.write(s)

    def flush(self) -> None:
        pass


def main() -> None:
    report: dict[str, Any] = {"scenario": NAME, "about": (SCENARIOS[NAME].__doc__ or "").strip(), "problems": []}
    try:
        with contextlib.redirect_stdout(_Console()), contextlib.redirect_stderr(_Console()):  # type: ignore[type-var]
            t = _build(NAME.startswith("gemini"))

            def runner() -> None:
                with contextlib.suppress(BaseException):
                    asyncio.run(t.live.run())

            threading.Thread(target=runner, daemon=True).start()
            t.until("JARVIS online", lambda: t.said("JARVIS online") and Mic.callback, 20)
            threading.Thread(target=Mic.pump, daemon=True).start()
            time.sleep(0.5)
            SCENARIOS[NAME](t)
        report["problems"] = t.problems
        report["logs"] = t.logs[-30:]
        report["told"] = LLM.told[-1][1:] if LLM.told else []
        report["heard"] = {s: t.heard(s) for s in TTS.sentences}
    except BaseException:  # noqa: BLE001
        report["problems"].append("harness error: " + traceback.format_exc(limit=8)[-1500:])
    report["console"] = CONSOLE.getvalue()[-6000:]
    report["ok"] = not report["problems"]
    OUT.write_text(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
