"""
core/camera_access.py — may this process use the camera (macOS), asked for
once and waited on, with a reason the user can act on when the answer is no.

    ensure(timeout=60)   returns when the camera may be used; raises
                         CameraBlocked (a RuntimeError) with what to switch on
    allowed()            True / False / None (not decided yet, or not macOS)

Why: OpenCV asks macOS for the camera and fails the same instant, before
the user has seen the question, so the first try always failed. And macOS
asks on behalf of the app that started JARVIS: an app with no camera entry
in its Info.plist (Claude Code's shell, a LaunchAgent running python) can
never be asked, so the camera stayed "not decided" and every try failed
with "could not be opened". main.py now starts JARVIS as its own JARVIS.app
(jarvis/core/macapp.py), which macOS can ask; this module waits for the
answer and names the switch when it is off.
"""
from __future__ import annotations

import os
import sys
import threading

AUTHORIZED, NOT_DETERMINED, RESTRICTED, DENIED = 3, 0, 1, 2

_TERMINALS = {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "ghostty": "Ghostty",
              "WarpTerminal": "Warp", "vscode": "Visual Studio Code"}


class CameraBlocked(RuntimeError):
    pass


def _avf():
    if sys.platform != "darwin":
        return None
    try:
        import AVFoundation  # pyobjc-framework-AVFoundation
        return AVFoundation
    except ImportError:
        return None


def _status(avf) -> int:
    return int(avf.AVCaptureDevice.authorizationStatusForMediaType_(avf.AVMediaTypeVideo))


def allowed() -> bool | None:
    avf = _avf()
    if avf is None:
        return None
    s = _status(avf)
    return True if s == AUTHORIZED else None if s == NOT_DETERMINED else False


def _who() -> str:
    if os.environ.get("JARVIS_IN_APP"):
        return "JARVIS"
    return _TERMINALS.get(os.environ.get("TERM_PROGRAM", ""), "the app that started JARVIS")


def ensure(timeout: float = 60.0) -> None:
    avf = _avf()
    if avf is None:
        return  # not macOS, or no way to ask: let OpenCV try as before
    status = _status(avf)
    if status == AUTHORIZED:
        return
    if status == NOT_DETERMINED:
        done, answer = threading.Event(), {}

        def handler(granted):
            answer["ok"] = bool(granted)
            done.set()

        print("[Camera] Asking macOS for the camera...")
        avf.AVCaptureDevice.requestAccessForMediaType_completionHandler_(avf.AVMediaTypeVideo, handler)
        if not done.wait(timeout):
            raise CameraBlocked("macOS is still waiting for an answer to the camera question. "
                                "Click Allow on it, then ask again.")
        if answer.get("ok"):
            return
        if _status(avf) == NOT_DETERMINED:
            # Answered "no" without asking anyone: the app macOS asks for cannot be asked.
            raise CameraBlocked(f"macOS can't ask for the camera for {_who()}, so it is blocked. "
                                "Start JARVIS with 'python main.py' so it runs as the JARVIS app, "
                                "then ask again.")
    raise CameraBlocked(f"macOS is blocking the camera for {_who()}. Turn {_who()} on in "
                        "System Settings > Privacy & Security > Camera, then ask again.")
