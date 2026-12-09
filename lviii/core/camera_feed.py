"""
core/camera_feed.py — the live camera picture for the HUD's camera card.

    acquire() / release()   a viewer starts / stops watching (the card's stream)
    close()                 the camera was turned off: every viewer is dropped and the camera lets go now
    watching(token)         False once close() has dropped that viewer: its stream should end
    frame()                 (jpeg bytes, stamp) of the newest picture, or (None, 0)
    latest(max_age)         the newest raw frame (BGR) if it is that fresh, else None
    latest_full(max_age)    the same frame at the camera's own resolution (for reading small text)
    error()                 why there is no picture ("" when there is)
    switch()                the chosen camera changed: the live view moves to it

One thread holds the camera while anyone watches, and lets it go (the
camera light goes off) a moment after the last viewer leaves. A "look at
me" while the card is open takes its picture from here, so the camera is
never opened twice.

Turning the camera off calls close() rather than waiting for the viewers to leave: the HUD's web view
does not always end the card's stream when the picture goes away, and a stream left open kept the
camera (and macOS's video effects on its frames) running at half a core.
"""
from __future__ import annotations

import threading
import time

_LINGER = 2.0      # seconds the camera stays open after the last viewer leaves
_WIDTH = 960       # the card is 624 px wide; a little more for sharp edges
_QUALITY = 75
_CAPTURE = (1920, 1080)   # what the camera is asked for; the card gets it scaled to _WIDTH

_lock = threading.Lock()
_viewers = 0
_thread: threading.Thread | None = None
_jpeg: bytes | None = None
_raw = None
_full = None        # the newest frame before it is scaled down for the card
_stamp = 0.0
_count = 0          # frames since the camera opened; the first ones are dark
_WARMUP = 10
_error = ""
_switch = False     # set by switch(): reopen with the camera chosen now
_epoch = 0          # bumped by close(); viewers from before it no longer count


def switch() -> None:
    global _switch
    with _lock:
        _switch = True


def acquire() -> int:
    """Start watching. Returns the token to hand back to release() (and to watching())."""
    global _viewers, _thread, _error, _count
    with _lock:
        _viewers += 1
        if _thread is None or not _thread.is_alive():
            _error = ""
            _count = 0
            _thread = threading.Thread(target=_run, args=(_epoch,), name="camera-feed", daemon=True)
            _thread.start()
        return _epoch


def release(token: int | None = None) -> None:
    """Stop watching. A viewer from before the last close() was already dropped by it."""
    global _viewers
    with _lock:
        if token is None or token == _epoch:
            _viewers = max(0, _viewers - 1)


def watching(token: int) -> bool:
    """False once the camera has been turned off since that viewer started: its stream should end."""
    with _lock:
        return token == _epoch


def close() -> None:
    """The camera was turned off: drop every viewer, and the camera lets go at once (no linger)."""
    global _viewers, _epoch
    with _lock:
        _epoch += 1
        _viewers = 0


def frame() -> tuple[bytes | None, float]:
    with _lock:
        return _jpeg, _stamp


def latest(max_age: float = 1.0):
    with _lock:
        if _raw is not None and _count >= _WARMUP and time.monotonic() - _stamp <= max_age:
            return _raw.copy()
    return None


def latest_full(max_age: float = 1.0):
    with _lock:
        if _full is not None and _count >= _WARMUP and time.monotonic() - _stamp <= max_age:
            return _full.copy()
    return None


def grab(timeout: float = 8.0, full: bool = False):
    """A fresh frame from the live view, opening the camera for it if no one
    watches yet (the HUD's card usually is), or None. `full`: at the camera's
    own resolution rather than the card's."""
    token = acquire()
    try:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            img = latest_full(0.5) if full else latest(0.5)
            if img is not None:
                return img
            if _error:
                return None
            time.sleep(0.05)
        return None
    finally:
        release(token)


def error() -> str:
    return _error


def _set(**kw) -> None:
    global _jpeg, _raw, _full, _stamp, _error, _count
    with _lock:
        if "jpeg" in kw:
            _jpeg, _raw, _full, _stamp = kw["jpeg"], kw["raw"], kw.get("full"), time.monotonic()
            _count += 1
        if "error" in kw:
            _error = kw["error"]


def _run(seen: int) -> None:
    global _jpeg, _raw, _full
    import cv2
    from actions.screen_processor import _cv2_backend, _get_camera_index

    from core import camera_access

    global _switch, _count

    def open_now():
        index = _get_camera_index()
        c = cv2.VideoCapture(index, _cv2_backend())
        if not c.isOpened():
            c.release()
            raise RuntimeError(f"Camera {index} could not be opened.")
        # Ask for HD: OpenCV opens at 640x480 by default, too coarse to read small print on the
        # desk. A camera that can't do it gives its nearest size instead.
        c.set(cv2.CAP_PROP_FRAME_WIDTH, _CAPTURE[0])
        c.set(cv2.CAP_PROP_FRAME_HEIGHT, _CAPTURE[1])
        return c

    cap = None
    try:
        camera_access.ensure()
        with _lock:
            _switch = False
        cap = open_now()
        _set(error="")
        idle_since = None
        while True:
            with _lock:
                watched = _viewers > 0
                again, _switch = _switch, False
                closed, seen = _epoch != seen, _epoch
            if again:
                cap.release()
                cap = None
                with _lock:
                    _count = 0      # the new camera's first frames are dark too
                cap = open_now()
            if watched:
                idle_since = None
            elif closed:
                break               # turned off: let go now, not after the linger
            else:
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since > _LINGER:
                    break
            ok, img = cap.read()
            if not ok or img is None:
                time.sleep(0.05)
                continue
            full = img
            h, w = img.shape[:2]
            if w > _WIDTH:
                img = cv2.resize(img, (_WIDTH, int(h * _WIDTH / w)), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, _QUALITY])
            if ok:
                _set(jpeg=buf.tobytes(), raw=img, full=full)
    except Exception as e:
        print(f"[Camera] Live view stopped: {e}")
        _set(error=str(e))
    finally:
        if cap is not None:
            cap.release()
        with _lock:
            _jpeg, _raw, _full = None, None, None
