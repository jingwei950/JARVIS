"""Audio streams survive a Live reconnect, and a stuck stop never blocks the caller."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from core.kept_stream import KeptStream  # noqa: E402


class FakeStream:
    def __init__(self, stop_blocks: threading.Event | None = None) -> None:
        self.active = True
        self.closed = False
        self.stopped = threading.Event()
        self._stop_blocks = stop_blocks

    def stop(self) -> None:
        if self._stop_blocks is not None:
            self._stop_blocks.wait()      # the CoreAudio deadlock
        self.active = False
        self.stopped.set()

    def close(self) -> None:
        self.closed = True


def test_a_reconnect_reuses_the_open_stream() -> None:
    kept, opened = KeptStream("spk"), []

    def open_() -> FakeStream:
        opened.append(FakeStream())
        return opened[-1]

    first = kept.get("Built-in", open_)
    assert kept.get("Built-in", open_) is first
    assert len(opened) == 1 and not first.stopped.is_set()


def test_a_new_device_replaces_the_stream_without_blocking_on_a_stuck_stop() -> None:
    never = threading.Event()
    kept = KeptStream("spk")
    stuck = kept.get("Built-in", lambda: FakeStream(stop_blocks=never))

    done = threading.Event()
    result: list[FakeStream] = []
    threading.Thread(target=lambda: (result.append(kept.get("AirPods", FakeStream)), done.set()),
                     daemon=True).start()

    assert done.wait(2), "replacing a stream waited on the old stream's stop"
    assert result[0] is not stuck
    never.set()
    assert stuck.stopped.wait(2)


def test_a_dead_stream_is_reopened() -> None:
    kept = KeptStream("mic")
    first = kept.get(None, FakeStream)
    first.active = False
    assert kept.get(None, FakeStream) is not first
