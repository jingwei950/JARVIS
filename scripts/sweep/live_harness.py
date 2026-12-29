"""Fault injection for the Gemini Live connection. Child process of ``run.py --live``.

    python scripts/sweep/live_harness.py <copy of the repo> <out.json> <scenario>

Runs the REAL ``JarvisLive.run()`` loop against a scripted fake of the Live server: each
connect attempt gets the next step of the scenario's script (refuse with an error, or
accept, send a resumption handle and later drop the socket). The guards from ``guards.py``
are on, so the microphone and speaker are fakes and nothing leaves the machine. The
scenario then checks what the loop did: which model and resumption handle each reconnect
used, what it told the person, how quickly it came back, and that the event loop never
froze (a heartbeat task measures its lag the whole time).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import threading
import time
import traceback
import types
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import guards  # noqa: E402

guards.install()

ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2])
NAME = sys.argv[3]
sys.path.insert(0, str(ROOT))
os.environ["HOME"] = str(ROOT / "_home")
os.environ["JARVIS_MEMORY_SYNC"] = "off"
(ROOT / "_home").mkdir(exist_ok=True)
(ROOT / "config").mkdir(exist_ok=True)
(ROOT / "config" / "api_keys.json").write_text(json.dumps({"gemini_api_key": "sweep-not-a-real-key"}))


# --- the fake Live server -------------------------------------------------------------


@dataclass
class Step:
    """What one connect attempt meets."""

    refuse: str = ""            # connect raises this
    handle: str = ""            # accepted: send this resumption handle first
    drop: str = ""              # accepted: then the socket dies with this error
    drop_after: float = 0.3


@dataclass
class World:
    script: list[Step]
    connects: list[dict[str, Any]] = field(default_factory=list)
    sent: list[str] = field(default_factory=list)


WORLD: World


class _Msg:
    """A server message: every field the receive loop reads is None unless given."""

    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)

    def __getattr__(self, name: str) -> Any:
        return None


class FakeSession:
    def __init__(self, step: Step) -> None:
        self.step = step

    async def receive(self) -> Any:
        if self.step.handle:
            yield _Msg(session_resumption_update=_Msg(resumable=True, new_handle=self.step.handle))
            self.step.handle = ""
        if self.step.drop:
            await asyncio.sleep(self.step.drop_after)
            raise RuntimeError(self.step.drop)
        await asyncio.sleep(3600)

    async def _record(self, *a: Any, **k: Any) -> None:
        WORLD.sent.append("x")

    send_client_content = send_realtime_input = send_tool_response = send = _record

    async def close(self) -> None:
        pass


class FakeLive:
    @contextlib.asynccontextmanager
    async def connect(self, model: str, config: Any) -> Any:
        sr = getattr(config, "session_resumption", None)
        n = len(WORLD.connects)
        WORLD.connects.append({"model": model, "handle": getattr(sr, "handle", None), "at": time.monotonic()})
        step = WORLD.script[n] if n < len(WORLD.script) else Step()
        await asyncio.sleep(0.01)
        if step.refuse:
            raise RuntimeError(step.refuse)
        yield FakeSession(step)


class FakeClient:
    def __init__(self, *a: Any, **k: Any) -> None:
        self.aio = types.SimpleNamespace(live=FakeLive())


# --- scenarios ----------------------------------------------------------------------

EXPIRED = "1008 None. BidiGenerateContent session not found or expired"
ALREADY = "1008 None. BidiGenerateContent session is already connected to an existing client"
DROP = "1011 None. Internal error encountered."


@dataclass
class Scenario:
    script: list[Step]
    done: Callable[[World], bool]                       # stop waiting once this is true
    check: Callable[[World, Any, list[str]], list[str]]
    act: Callable[[Any, asyncio.AbstractEventLoop], None] | None = None   # poke the loop mid-run
    act_when: Callable[[World], bool] | None = None
    slow_close: float = 0.0                             # audio streams take this long to close
    budget: float = 20.0
    about: str = ""


def _models(w: World) -> list[str]:
    return [c["model"] for c in w.connects]


def _said(logs: list[str], *words: str) -> bool:
    return any(all(x.lower() in line.lower() for x in words) for line in logs)


def _fresh_after_rejected_handle(w: World, live: Any, logs: list[str]) -> list[str]:
    out = []
    c = w.connects
    if len(c) < 3:
        return [f"only {len(c)} connect attempts: it never came back"]
    if c[1]["handle"] != "h1":
        out.append(f"the reconnect did not offer the resumption handle (sent {c[1]['handle']!r})")
    if c[2]["handle"] is not None:
        out.append(f"the rejected handle was replayed ({c[2]['handle']!r}) instead of starting fresh")
    if len(set(_models(w)[:3])) != 1:
        out.append(f"a lost session moved the model down the ladder: {_models(w)[:3]}")
    if _said(logs, "switching to"):
        out.append("told the person it switched models for an expired session")
    if not _said(logs, "starting fresh"):
        out.append("never said the conversation could not be restored")
    return out


def _moved_down(word: str) -> Callable[[World, Any, list[str]], list[str]]:
    def check(w: World, live: Any, logs: list[str]) -> list[str]:
        m = _models(w)
        if len(m) < 2:
            return ["did not try again"]
        out = [] if m[1] != m[0] else [f"stayed on {m[0]} after it was {word}"]
        if not _said(logs, "switching to"):
            out.append("did not tell the person it switched models")
        return out

    return check


def _wake_cuts_backoff(w: World, live: Any, logs: list[str]) -> list[str]:
    kicked = getattr(live, "_sweep_kicked_at", None)
    if kicked is None:
        return ["the wake was never simulated"]
    after = [c for c in w.connects if c["at"] >= kicked]
    if not after:
        return ["no reconnect after the computer woke"]
    wait = after[0]["at"] - kicked
    return [] if wait < 3.0 else [f"after waking it waited {wait:.1f}s to reconnect (backoff not cut short)"]


def _simulate_wake(live: Any, loop: asyncio.AbstractEventLoop) -> None:
    """What _watch_system_sleep does when the wall clock jumps."""

    def go() -> None:
        live._sweep_kicked_at = time.monotonic()
        live._woke_at = time.monotonic()
        live._conn_backoff = 0
        live._wake_kick.set()
        if live.session is not None:
            live.request_reconnect(keep_context=True, reason="wake from sleep")

    loop.call_soon_threadsafe(go)


def _go_asleep_then_wake(live: Any, loop: asyncio.AbstractEventLoop) -> None:
    def go() -> None:
        live._wake_enabled = True
        live._awake = False
        live.ui.set_state("SLEEPING")

    loop.call_soon_threadsafe(go)
    time.sleep(0.3)
    _simulate_wake(live, loop)


def _keeps_handle(keep: bool) -> Callable[[World, Any, list[str]], list[str]]:
    def check(w: World, live: Any, logs: list[str]) -> list[str]:
        c = w.connects
        if len(c) < 2:
            return ["did not reconnect"]
        if keep and c[1]["handle"] != "h1":
            return [f"lost the conversation: reconnected with handle {c[1]['handle']!r}"]
        if not keep and c[1]["handle"] is not None:
            return [f"kept the old conversation ({c[1]['handle']!r}) where it must start fresh"]
        return []

    return check


def _came_back_awake_or_asleep(w: World, live: Any, logs: list[str]) -> list[str]:
    out = _wake_cuts_backoff(w, live, logs)
    if len(w.connects) < 2:
        out.append("the session was not rebuilt after waking")
    return out


def _stops_on_bad_key(w: World, live: Any, logs: list[str]) -> list[str]:
    out = []
    if len(w.connects) > 2:
        out.append(f"kept hammering the API with a bad key ({len(w.connects)} attempts)")
    if not _said(logs, "api key"):
        out.append("did not tell the person the key is invalid")
    return out


SCENARIOS: dict[str, Scenario] = {
    "resume_expired": Scenario(
        [Step(handle="h1", drop=DROP), Step(refuse=EXPIRED), Step()],
        done=lambda w: len(w.connects) >= 3, check=_fresh_after_rejected_handle,
        about="socket drops; the resumed session has expired on the server"),
    "resume_already_connected": Scenario(
        [Step(handle="h1", drop=DROP), Step(refuse=ALREADY), Step()],
        done=lambda w: len(w.connects) >= 3, check=_fresh_after_rejected_handle,
        about="socket drops; the server still holds the old one"),
    "quota": Scenario(
        [Step(refuse="429 RESOURCE_EXHAUSTED. You exceeded your current quota"), Step()],
        done=lambda w: len(w.connects) >= 2, check=_moved_down("out of quota"),
        about="the top live model is out of quota"),
    "model_retired": Scenario(
        [Step(refuse="404 NOT_FOUND. models/gemini-3.8-live is not found for API version v1beta"), Step()],
        done=lambda w: len(w.connects) >= 2, check=_moved_down("retired"),
        about="the top live model is gone (the 17 Nov retirement)"),
    "offline_then_wake": Scenario(
        [Step(refuse="[Errno 8] getaddrinfo failed"), Step(refuse="[Errno 8] getaddrinfo failed"), Step()],
        done=lambda w: getattr(_LIVE, "_sweep_kicked_at", None) is not None and any(
            c["at"] >= _LIVE._sweep_kicked_at for c in w.connects),
        act=_simulate_wake, act_when=lambda w: len(w.connects) >= 2,
        check=_wake_cuts_backoff, about="Wi-Fi is down, then the computer wakes"),
    "asleep_wake_slow_audio": Scenario(
        [Step(handle="h1"), Step()],
        done=lambda w: len(w.connects) >= 2, act=_go_asleep_then_wake,
        act_when=lambda w: len(w.connects) >= 1 and _LIVE.session is not None,
        check=_came_back_awake_or_asleep, slow_close=2.0,
        about="wake-word sleep, the Mac wakes, and the audio device takes 2 s to close"),
    "voice_change": Scenario(
        [Step(handle="h1"), Step()], done=lambda w: len(w.connects) >= 2,
        act=lambda live, loop: live._on_voice_change(), act_when=lambda w: _LIVE.session is not None
        and _LIVE._resume_handle == "h1", check=_keeps_handle(False),
        about="a new voice must start a fresh session"),
    "audio_device_change": Scenario(
        [Step(handle="h1"), Step()], done=lambda w: len(w.connects) >= 2,
        act=lambda live, loop: live._on_audio_device_change(), act_when=lambda w: _LIVE.session is not None
        and _LIVE._resume_handle == "h1", check=_keeps_handle(True),
        about="a new microphone keeps the conversation"),
    "bad_key": Scenario(
        [Step(refuse="1007 None. API key not valid. Please pass a valid API key.")],
        done=lambda w: False, budget=5.0, check=_stops_on_bad_key,
        about="the key is rejected: stop and ask, do not retry in a loop"),
}

_LIVE: Any = None


def main() -> None:
    global WORLD, _LIVE
    sc = SCENARIOS[NAME]
    WORLD = World(list(sc.script))
    report: dict[str, Any] = {"scenario": NAME, "about": sc.about, "problems": [], "connects": [],
                              "logs": [], "max_lag_ms": 0}
    try:
        from jarvis import compat
        from jarvis.core.assistant import Assistant
        from jarvis.core.config import Settings
        from jarvis.engine import lviii as L

        compat.activate()
        guards.stub_models()
        if sc.slow_close:
            _slow_streams(sc.slow_close)
        try:
            import dashboard.server as dash  # the phone dashboard would bind a real port

            dash.DashboardServer = None  # type: ignore[assignment]
        except Exception:  # noqa: BLE001
            pass
        a = Assistant(Settings(ROOT / "settings.json"))
        logs: list[str] = []
        a.bus.subscribe(lambda e: logs.append(str(e.get("text", ""))) if e.get("type") in ("log", "transcript")
                        else None)
        ui = L.HudUI(a)
        L._install_ui_module()
        import jarvis_live
        from core import gemini

        gemini._cooldown.clear()
        gemini._gone.clear()
        jarvis_live.genai.Client = FakeClient
        live = _LIVE = jarvis_live.JarvisLive(ui)
        loop = asyncio.new_event_loop()
        lag = [0.0]

        async def heartbeat() -> None:
            while True:
                t = time.monotonic()
                await asyncio.sleep(0.05)
                lag[0] = max(lag[0], time.monotonic() - t - 0.05)

        def runner() -> None:
            asyncio.set_event_loop(loop)
            loop.create_task(heartbeat())
            with contextlib.suppress(BaseException):
                loop.run_until_complete(live.run())

        with contextlib.redirect_stdout(_Tee()), contextlib.redirect_stderr(_Tee()):
            threading.Thread(target=runner, daemon=True).start()
            acted = sc.act is None
            end = time.monotonic() + sc.budget
            while time.monotonic() < end and not sc.done(WORLD):
                if not acted and sc.act_when and sc.act_when(WORLD):
                    acted = True
                    assert sc.act is not None
                    sc.act(live, loop)
                time.sleep(0.05)
            time.sleep(0.3)
        report["connects"] = [{k: (round(v - WORLD.connects[0]["at"], 2) if k == "at" else v) for k, v in c.items()}
                              for c in WORLD.connects]
        report["logs"] = [x for x in logs if x][-30:]
        report["max_lag_ms"] = round(lag[0] * 1000)
        report["problems"] = sc.check(WORLD, live, logs)
        if not acted:
            report["problems"].append("the scenario's trigger never happened")
        if lag[0] > 0.5:
            report["problems"].append(f"the event loop froze for {lag[0]:.1f}s (audio, tools and the HUD all stall)")
    except BaseException:  # noqa: BLE001
        report["problems"].append("harness error: " + traceback.format_exc(limit=8)[-1500:])
    report["ok"] = not report["problems"]
    OUT.write_text(json.dumps(report, indent=1, default=str))


class _Tee:
    """Swallow the loop's console chatter (it is in the report's logs when it matters)."""

    def write(self, s: str) -> int:
        return len(s)

    def flush(self) -> None:
        pass


def _slow_streams(seconds: float) -> None:
    """Audio streams whose close blocks, like a Core Audio device that went away in sleep."""
    sd = sys.modules["sounddevice"]
    base = sd.InputStream

    class Slow(base):  # type: ignore[misc,valid-type]
        def close(self) -> None:
            time.sleep(seconds)

        def __exit__(self, *exc: Any) -> None:
            time.sleep(seconds)

    sd.InputStream = sd.RawOutputStream = sd.OutputStream = Slow


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
