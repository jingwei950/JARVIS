"""Run JARVIS as its own macOS app, so macOS can let it use the camera and microphone.

macOS asks "may X use the camera?" on behalf of the app a process belongs to, and only if that app's
Info.plist says why. JARVIS started from a terminal belongs to the terminal; started by Claude Code
or a LaunchAgent it belongs to an app that has no camera entry, so macOS never asks and the camera
stays blocked. `python main.py` therefore starts JARVIS inside ~/Applications/JARVIS.app (built here
the first time: a small launcher, an Info.plist and an ad-hoc signature) and shows its output while
it runs. The permissions then belong to "JARVIS" under System Settings > Privacy & Security.

    run_as_app(args)   start JARVIS in the app and wait for it; None if the app can't be built
"""

from __future__ import annotations

import hashlib
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER_SRC = Path(__file__).with_name("macos_launcher.c")
APP = Path.home() / "Applications" / "JARVIS.app"
LOGS = Path.home() / "Library" / "Logs" / "JARVIS"
BUNDLE_ID = "com.jarvis.assistant.app"

INFO = {
    "CFBundleIdentifier": BUNDLE_ID,
    "CFBundleName": "JARVIS",
    "CFBundleDisplayName": "JARVIS",
    "CFBundleExecutable": "JARVIS",
    "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": "1.0",
    "LSUIElement": True,  # the HUD window is Python's; this launcher shows no Dock icon of its own
    "NSCameraUsageDescription": "JARVIS looks through the camera when you ask it to see you or your desk.",
    "NSMicrophoneUsageDescription": "JARVIS listens to you through the microphone.",
}

# Shell state that means nothing to a program started by launchd.
_SKIP_ENV = ("TERM", "SHLVL", "PWD", "OLDPWD", "_", "XPC_", "__CF", "JARVIS_IN_APP")


def _stamp(python: str) -> str:
    h = hashlib.sha256()
    h.update(LAUNCHER_SRC.read_bytes())
    h.update(repr(sorted(INFO.items())).encode())
    h.update(f"{python}\0{ROOT}".encode())
    return h.hexdigest()[:16]


def _built(stamp: str) -> bool:
    try:
        with open(APP / "Contents" / "Info.plist", "rb") as f:
            return plistlib.load(f).get("JARVISBuild") == stamp and (APP / "Contents/MacOS/JARVIS").exists()
    except (OSError, plistlib.InvalidFileException):
        return False


def build(python: str) -> bool:
    """Build and sign JARVIS.app unless this one is already built.

    It is rebuilt only when the launcher, the Info.plist, the Python or the repo path change: a new
    build is a new signature, and macOS may then ask for the camera and microphone again."""
    stamp = _stamp(python)
    if _built(stamp):
        return True
    cc = shutil.which("clang") or shutil.which("cc")
    if not cc:
        print("JARVIS: no C compiler, so JARVIS can't run as its own app (the camera may stay blocked). "
              "Install one with: xcode-select --install", file=sys.stderr)
        return False
    tmp = APP.with_name("JARVIS.app.building")
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "Contents" / "MacOS").mkdir(parents=True)
    with open(tmp / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump({**INFO, "JARVISBuild": stamp}, f)
    exe = tmp / "Contents" / "MacOS" / "JARVIS"
    cmds = [[cc, "-O2", "-Wall", f'-DJARVIS_PYTHON="{python}"', f'-DJARVIS_REPO="{ROOT}"',
             "-o", str(exe), str(LAUNCHER_SRC)],
            ["codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID, str(tmp)]]
    for cmd in cmds:
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            print(f"JARVIS: building JARVIS.app failed: {r.stderr.strip() or r.stdout.strip()}", file=sys.stderr)
            shutil.rmtree(tmp, ignore_errors=True)
            return False
    shutil.rmtree(APP, ignore_errors=True)
    tmp.rename(APP)
    print(f"JARVIS: built {APP}")
    return True


def _env_args(pidfile: Path) -> list[str]:
    out = []
    for k, v in os.environ.items():
        if k.startswith(_SKIP_ENV) or "\n" in v:
            continue
        out += ["--env", f"{k}={v}"]
    return out + ["--env", "PYTHONUNBUFFERED=1", "--env", f"JARVIS_PIDFILE={pidfile}"]


def run_as_app(args: list[str]) -> int | None:
    """Start JARVIS inside JARVIS.app, copy its output here, and stop it when this process is stopped."""
    # sys.executable, not its resolved path: the venv's python is what finds the venv's packages.
    if not build(sys.executable):
        return None
    LOGS.mkdir(parents=True, exist_ok=True)
    log, pidfile = LOGS / "jarvis.log", LOGS / "jarvis.pid"
    if log.exists():
        log.replace(LOGS / "jarvis.log.1")
    log.touch()
    pidfile.unlink(missing_ok=True)

    proc = subprocess.Popen(["open", "-W", "-n", "--stdout", str(log), "--stderr", str(log),
                             *_env_args(pidfile), str(APP), "--args", *args])

    def stop(*_: object) -> None:
        try:
            os.kill(int(pidfile.read_text().strip()), signal.SIGTERM)
        except (OSError, ValueError):
            pass

    signal.signal(signal.SIGTERM, lambda *_: stop())
    signal.signal(signal.SIGHUP, lambda *_: stop())
    out = sys.stdout
    print(f"JARVIS is starting as JARVIS.app; its log is {log}", flush=True)
    with open(log, errors="replace") as f:
        while True:
            try:
                chunk = f.read()
                if chunk:
                    out.write(chunk)
                    out.flush()
                elif proc.poll() is not None:
                    break
                else:
                    time.sleep(0.2)
            except KeyboardInterrupt:
                stop()
    return proc.returncode or 0


def note_pid() -> None:
    """Inside the app: write this process's id where run_as_app can find it to stop JARVIS."""
    p = os.environ.get("JARVIS_PIDFILE")
    if p:
        try:
            Path(p).write_text(str(os.getpid()))
        except OSError:
            pass
