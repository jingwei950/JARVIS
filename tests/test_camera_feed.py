"""Turning the camera off lets it go at once, even while the HUD's stream of it is still connected."""
from __future__ import annotations

import sys
import time
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from core import camera_access, camera_feed  # noqa: E402


class FakeCapture:
    opened = 0

    def __init__(self, *_a):
        FakeCapture.opened += 1
        self.released = False

    def isOpened(self):  # noqa: N802 (OpenCV's name)
        return True

    def set(self, *_a):
        return True

    def read(self):
        time.sleep(0.01)
        return True, np.zeros((9, 16, 3), dtype=np.uint8)

    def release(self):
        self.released = True


@pytest.fixture
def fake_camera(monkeypatch):
    cv2 = types.SimpleNamespace(
        VideoCapture=FakeCapture, CAP_PROP_FRAME_WIDTH=3, CAP_PROP_FRAME_HEIGHT=4, INTER_AREA=3,
        IMWRITE_JPEG_QUALITY=1, resize=lambda img, *_a, **_k: img,
        imencode=lambda *_a: (True, np.frombuffer(b"jpeg", dtype=np.uint8)),
    )
    proc = types.ModuleType("actions.screen_processor")
    proc._cv2_backend = lambda: 0
    proc._get_camera_index = lambda: 0
    monkeypatch.setitem(sys.modules, "cv2", cv2)
    monkeypatch.setitem(sys.modules, "actions.screen_processor", proc)
    monkeypatch.setattr(camera_access, "ensure", lambda: None)
    yield
    camera_feed.close()
    if camera_feed._thread is not None:
        camera_feed._thread.join(2)


def wait_for(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_close_stops_the_camera_while_a_stream_is_still_open(fake_camera):
    token = camera_feed.acquire()           # the HUD's stream, which never hangs up
    assert wait_for(lambda: camera_feed.frame()[0] is not None)
    assert camera_feed.watching(token)

    camera_feed.close()                     # the camera chip / "close the camera"

    assert not camera_feed.watching(token)  # the stream ends itself
    assert wait_for(lambda: not camera_feed._thread.is_alive(), timeout=0.5)  # no 2 s linger
    assert camera_feed.frame()[0] is None
    camera_feed.release(token)              # the old stream leaving later changes nothing
    assert camera_feed._viewers == 0


def test_a_new_viewer_after_close_reopens_and_old_release_does_not_drop_it(fake_camera):
    old = camera_feed.acquire()
    camera_feed.close()
    assert wait_for(lambda: not camera_feed._thread.is_alive())

    new = camera_feed.acquire()
    assert camera_feed.watching(new)
    camera_feed.release(old)                # the stale stream finally closes
    assert camera_feed._viewers == 1
    assert wait_for(lambda: camera_feed.frame()[0] is not None)
    camera_feed.release(new)
