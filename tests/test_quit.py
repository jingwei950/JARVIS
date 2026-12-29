"""Closing JARVIS: the model servers it started are stopped, the session is saved, and the process ends by itself."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_local_engines import card, fake, providers, unused_port  # noqa: F401, I001  - fixtures
from test_tool_budget import talk  # noqa: F401  - fixture

ROOT = Path(__file__).resolve().parents[1]

# main.py as it is, with a window that closes at once and a voice that takes a while to say goodbye.
CLOSE = """
import asyncio, sys, threading, time
sys.path.insert(0, {root!r})
import main
from jarvis import engine
from jarvis.core import assistant, deps
from jarvis.engines import local

class Voice:
    def __init__(self, *a): pass
    async def run(self): await asyncio.sleep(3600)
    async def stop(self):
        threading.Thread(target=lambda: None).start()
        await asyncio.to_thread(time.sleep, {goodbye})
        if {stuck}:
            asyncio.get_running_loop().run_in_executor(None, time.sleep, 60)

engine.make_engine = lambda *a: Voice()
deps.check = lambda: ""
local.LocalEngines.autostart = lambda self, loop: None
local.LocalEngines.shutdown = lambda self: print("SERVERS STOPPED", flush=True)
main.open_window = lambda url, name: True
main.LAST_THREADS_S = 1.0
sys.argv = ["main.py", "--no-app", "--port", {port!r}]
sys.exit(main.main())
"""


@pytest.mark.parametrize(("goodbye", "stuck"), [(6, False), (0, True)])
def test_the_servers_are_stopped_and_the_process_ends(tmp_path, unused_port, goodbye, stuck) -> None:  # noqa: F811
    """A goodbye longer than 5 s used to end in "cannot schedule new futures after shutdown", with Magnitude
    left running. A thread still inside a request used to keep the process for as long as the request."""
    code = CLOSE.format(root=str(ROOT), goodbye=goodbye, stuck=stuck, port=str(unused_port))
    t0 = time.monotonic()
    got = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, timeout=40)
    assert "cannot schedule new futures" not in got.stderr and "Traceback" not in got.stderr, got.stderr[-2000:]
    assert got.stdout.count("SERVERS STOPPED") == 1 and got.returncode == 0
    assert time.monotonic() - t0 < goodbye + 20


async def test_a_voice_that_fails_to_stop_does_not_keep_the_servers_running(tmp_path) -> None:
    from jarvis.core.assistant import Assistant
    from jarvis.core.config import Settings

    async def broken() -> None:
        raise RuntimeError("cannot schedule new futures after shutdown")

    a, stopped = Assistant(Settings(tmp_path / "settings.json")), []
    a.engine = SimpleNamespace(stop=broken)
    a.engines.shutdown = lambda: stopped.append(threading.current_thread().name)
    await a.stop()
    assert stopped == ["engines-shutdown"]       # a thread of its own: the pools may be closed


@pytest.fixture
def live(talk, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    import jarvis_live

    j = jarvis_live.JarvisLive.__new__(jarvis_live.JarvisLive)
    j.__dict__.update(session=None, _session_log=[], _routines=None, _loop=None)
    saved: list[str] = []
    monkeypatch.setattr(jarvis_live, "save_session_summary", lambda text, lang: saved.append(text))
    monkeypatch.setattr(jarvis_live, "load_memory", dict)
    return SimpleNamespace(j=j, saved=saved, mod=jarvis_live)


def test_closing_ends_the_voice_loop_instead_of_reconnecting(live) -> None:
    j, tries = live.j, []

    async def connects() -> None:
        j._loop = asyncio.get_running_loop()
        while not j._quitting:
            tries.append(1)
            await asyncio.sleep(3600)

    assert hasattr(j, "_run")
    j._run = connects
    t = threading.Thread(target=lambda: asyncio.run(j.run()), daemon=True)
    t.start()
    for _ in range(500):
        if tries:
            break
        time.sleep(0.01)
    j.finish()
    t.join(5)
    assert not t.is_alive() and tries == [1]


def test_the_session_is_saved_when_the_model_takes_too_long(live, monkeypatch) -> None:
    from core import gemini

    monkeypatch.setattr(live.mod, "_WRAP_UP_S", 0.1)
    monkeypatch.setattr(gemini, "text", lambda *a, **k: time.sleep(0.6) or "too late")
    live.j._session_log = ["User: turn the fan off", "JARVIS: Done, sir.", "User: thanks"]
    asyncio.run(live.j._wrap_up())
    assert live.saved == ["The user said: turn the fan off / thanks"]


def test_the_model_s_summary_is_the_one_that_is_kept(live, monkeypatch) -> None:
    from core import gemini

    monkeypatch.setattr(gemini, "text", lambda *a, **k: "They switched the fan off.")
    live.j._session_log = ["User: turn the fan off", "JARVIS: Done, sir.", "User: thanks"]
    asyncio.run(live.j._wrap_up())
    assert live.saved == ["They switched the fan off."]
