"""Side-effect guards for the module sweep.

Installed at the top of the sweep's child process, before any JARVIS code is imported.
After ``install()``:

- no socket reaches anything but loopback (the attempt is recorded, then refused the way
  a dead network refuses it, so every tool walks its own "offline" path);
- no program is started: ``subprocess``, ``os.system``, ``os.startfile``, ``webbrowser``
  and asyncio's subprocess helpers record the command and pretend it succeeded;
- ``sounddevice`` and ``pyautogui`` are fakes that record calls, so nothing plays,
  listens, clicks or types, and no PortAudio or display is needed;
- the model helpers in ``core.gemini`` answer from a script instead of the network.

What a tool *tried* to do is therefore visible in ``LEDGER`` without it having happened.
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import types
import webbrowser
from typing import Any

LEDGER: dict[str, list[Any]] = {"net": [], "proc": [], "browser": [], "gui": [], "audio": [], "model": []}

_LOOPBACK = {"127.0.0.1", "::1", "localhost", "0.0.0.0"}


class SweepNetworkBlocked(OSError):
    """The sweep has no network. Raised like a refused connection."""


def _host_of(address: Any) -> str:
    if isinstance(address, tuple) and address:
        return str(address[0])
    return str(address)


def _block_network() -> None:
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def connect(self: socket.socket, address: Any) -> Any:
        host = _host_of(address)
        if self.family == getattr(socket, "AF_UNIX", None) or host in _LOOPBACK:
            return real_connect(self, address)
        LEDGER["net"].append(host)
        raise SweepNetworkBlocked(101, f"network is off in the sweep ({host})")

    def connect_ex(self: socket.socket, address: Any) -> int:
        host = _host_of(address)
        if self.family == getattr(socket, "AF_UNIX", None) or host in _LOOPBACK:
            return real_connect_ex(self, address)
        LEDGER["net"].append(host)
        return 101

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host is None or str(host) in _LOOPBACK:
            return real_getaddrinfo(host, *args, **kwargs)
        LEDGER["net"].append(str(host))
        raise socket.gaierror(-3, f"network is off in the sweep ({host})")

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]
    socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]


class FakePopen:
    """Stands in for ``subprocess.Popen``: records the command, exits 0 with no output."""

    def __init__(self, args: Any, *a: Any, **kw: Any) -> None:
        self.args = args
        self.returncode: int | None = 0
        self.pid = 4242
        text = kw.get("text") or kw.get("universal_newlines") or kw.get("encoding")
        empty: Any = "" if text else b""
        self._out = empty
        self.stdout = _EmptyStream(empty) if kw.get("stdout") is not None else None
        self.stderr = _EmptyStream(empty) if kw.get("stderr") is not None else None
        self.stdin = _EmptyStream(empty) if kw.get("stdin") is not None else None
        LEDGER["proc"].append(args if isinstance(args, str) else [str(x) for x in args])

    def communicate(self, input: Any = None, timeout: float | None = None) -> tuple[Any, Any]:  # noqa: A002
        return self._out, self._out

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def poll(self) -> int:
        return 0

    def kill(self) -> None:
        pass

    terminate = kill

    def send_signal(self, sig: int) -> None:
        pass

    def __enter__(self) -> FakePopen:
        return self

    def __exit__(self, *exc: Any) -> None:
        pass


class _EmptyStream:
    def __init__(self, empty: Any) -> None:
        self._empty = empty

    def read(self, *a: Any) -> Any:
        return self._empty

    def readline(self, *a: Any) -> Any:
        return self._empty

    def __iter__(self) -> Any:
        return iter(())

    def write(self, data: Any) -> int:
        return len(data or "")

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def fileno(self) -> int:
        raise OSError("fake stream")


def _block_processes() -> None:
    subprocess.Popen = FakePopen  # type: ignore[misc,assignment]

    def system(cmd: str) -> int:
        LEDGER["proc"].append(cmd)
        return 0

    os.system = system  # type: ignore[assignment]
    if hasattr(os, "startfile"):
        os.startfile = lambda path, *a, **k: LEDGER["proc"].append(["startfile", str(path)])  # type: ignore[attr-defined]

    def _browser(url: str, *a: Any, **k: Any) -> bool:
        LEDGER["browser"].append(str(url))
        return True

    webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = _browser  # type: ignore[assignment]

    async def _aproc(*args: Any, **kw: Any) -> Any:
        LEDGER["proc"].append([str(a) for a in args])
        proc = types.SimpleNamespace(returncode=0, pid=4242)

        async def communicate(input: Any = None) -> tuple[bytes, bytes]:  # noqa: A002
            return b"", b""

        async def wait() -> int:
            return 0

        proc.communicate, proc.wait = communicate, wait
        proc.kill = proc.terminate = lambda: None
        proc.stdout = proc.stderr = None
        return proc

    asyncio.create_subprocess_exec = _aproc  # type: ignore[assignment]
    asyncio.create_subprocess_shell = _aproc  # type: ignore[assignment]


class _Recorder(types.ModuleType):
    """A module whose every attribute is a callable that records itself."""

    def __init__(self, name: str, channel: str, **fixed: Any) -> None:
        super().__init__(name)
        import importlib.machinery

        self.__spec__ = importlib.machinery.ModuleSpec(name, None)
        self.__dict__.update(fixed)
        self._channel = channel

    def __getattr__(self, attr: str) -> Any:
        if attr.startswith("__"):
            raise AttributeError(attr)
        channel = self._channel

        def call(*a: Any, **k: Any) -> Any:
            LEDGER[channel].append(attr)
            return None

        return call


class _FakeStream:
    def __init__(self, *a: Any, **k: Any) -> None:
        LEDGER["audio"].append("open")
        self.latency = 0.05
        self.active = True

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.active = False

    close = abort = stop

    def read(self, frames: int) -> tuple[bytes, bool]:
        return b"\x00\x00" * frames, False

    def write(self, data: Any) -> bool:
        return False

    def __enter__(self) -> _FakeStream:
        return self

    def __exit__(self, *exc: Any) -> None:
        pass


def _fake_devices() -> None:
    sd = _Recorder("sounddevice", "audio", InputStream=_FakeStream, OutputStream=_FakeStream,
                   RawInputStream=_FakeStream, RawOutputStream=_FakeStream,
                   PortAudioError=type("PortAudioError", (Exception,), {}),
                   CallbackStop=type("CallbackStop", (Exception,), {}),
                   default=types.SimpleNamespace(device=(0, 0), samplerate=24000))
    sd.query_devices = lambda *a, **k: []  # type: ignore[attr-defined]
    sd.query_hostapis = lambda *a, **k: []  # type: ignore[attr-defined]
    sys.modules["sounddevice"] = sd
    gui = _Recorder("pyautogui", "gui", FAILSAFE=False, PAUSE=0)
    gui.size = lambda: (1600, 900)  # type: ignore[attr-defined]
    gui.position = lambda: (0, 0)  # type: ignore[attr-defined]
    gui.screenshot = _no_screenshot  # type: ignore[attr-defined]
    sys.modules["pyautogui"] = gui


def _no_screenshot(*a: Any, **k: Any) -> Any:
    LEDGER["gui"].append("screenshot")
    raise OSError("no screen in the sweep")


MODEL_REPLY = {"text": ""}


def stub_models() -> None:
    """Background model calls answer from MODEL_REPLY instead of the network."""
    from core import gemini

    def call(*a: Any, **k: Any) -> Any:
        LEDGER["model"].append(k.get("tier") or "call")
        if not MODEL_REPLY["text"]:
            return None  # "no model answered": the case every tool must survive
        return types.SimpleNamespace(text=MODEL_REPLY["text"], candidates=[], parsed=None)

    def text(*a: Any, **k: Any) -> str:
        LEDGER["model"].append(k.get("tier") or "text")
        return MODEL_REPLY["text"] or k.get("default", "")

    def as_json(*a: Any, **k: Any) -> Any:
        LEDGER["model"].append(k.get("tier") or "json")
        return k.get("default")

    gemini.call, gemini.text, gemini.as_json = call, text, as_json


class _NoBrowser:
    """playwright's entry points: a browser cannot start in the sweep."""

    def __call__(self, *a: Any, **k: Any) -> Any:
        return self

    def start(self, *a: Any, **k: Any) -> Any:
        LEDGER["browser"].append("playwright")
        raise RuntimeError("no browser in the sweep")

    async def __aenter__(self) -> Any:
        return self.start()

    def __enter__(self) -> Any:
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        pass

    async def __aexit__(self, *exc: Any) -> None:
        pass


class _NoCamera:
    """cv2.VideoCapture: no camera opens (the Air's camera light stays off)."""

    def __init__(self, *a: Any, **k: Any) -> None:
        LEDGER["audio"].append("camera")

    def isOpened(self) -> bool:  # noqa: N802
        return False

    def read(self) -> tuple[bool, None]:
        return False, None

    def release(self) -> None:
        pass

    def set(self, *a: Any) -> bool:
        return False

    def get(self, *a: Any) -> float:
        return 0.0


def _no_browser_or_camera() -> None:
    for name, attr in (("playwright.async_api", "async_playwright"), ("playwright.sync_api", "sync_playwright")):
        try:
            mod = __import__(name, fromlist=[attr])
            setattr(mod, attr, _NoBrowser())
        except Exception:  # noqa: BLE001
            pass
    try:
        import cv2

        cv2.VideoCapture = _NoCamera
    except Exception:  # noqa: BLE001
        pass
    clip = _Recorder("pyperclip", "gui")
    clip.paste = lambda: ""  # type: ignore[attr-defined]
    sys.modules["pyperclip"] = clip
    tk = _Recorder("tkinter", "gui")  # no dialog window can open
    tk.Tk = _no_window  # type: ignore[attr-defined]
    tk._default_root = None  # type: ignore[attr-defined]
    sys.modules["tkinter"] = tk
    sys.modules["tkinter.simpledialog"] = _Recorder("tkinter.simpledialog", "gui")


def _no_window(*a: Any, **k: Any) -> Any:
    LEDGER["gui"].append("tk window")
    raise RuntimeError("no windows in the sweep")


def install() -> None:
    _block_network()
    _block_processes()
    _fake_devices()
    _no_browser_or_camera()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # A proxy on loopback would carry every request out; the sweep has no network at all.
    for key in [k for k in os.environ if k.lower().endswith("_proxy") or k.lower() == "proxy"]:
        os.environ.pop(key, None)
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "TELEGRAM_API_ID"):
        os.environ.pop(key, None)


def take() -> dict[str, list[Any]]:
    """What was recorded since the last take, then clear it."""
    out = {k: list(v) for k, v in LEDGER.items() if v}
    for v in LEDGER.values():
        v.clear()
    return out
