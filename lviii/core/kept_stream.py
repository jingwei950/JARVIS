"""Audio streams that outlive a Live session.

On macOS, stopping a PortAudio stream can deadlock inside CoreAudio:
AudioOutputUnitStop waits for the device's IO mutex while the IO thread, in
PortAudio's start/stop listener, waits for the audio unit's mutex the stopper
holds. Neither returns. The streams used to be stopped when each Live session
ended, on the event-loop thread, so a reconnect could freeze the whole voice
loop for good. It happened when the server closed an idle session while JARVIS
was asleep (2026-12-11: sample showed the loop thread parked in
FinishStoppingStream → AudioOutputUnitStop).

So a stream is opened once and kept across reconnects. It is replaced only when
its device changes or it has died, and the old one is stopped on a throwaway
daemon thread, where a deadlock costs one parked thread instead of the app.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Hashable
from typing import Any


class KeptStream:
    def __init__(self, name: str) -> None:
        self._name = name
        self._lock = threading.Lock()
        self._stream: Any = None
        self._key: Hashable = None

    def get(self, key: Hashable, open_: Callable[[], Any]) -> Any:
        """The open stream for `key`, opening (and starting) one with `open_` if
        there is none, the device changed, or the old one stopped running."""
        with self._lock:
            if self._stream is not None and key == self._key and _alive(self._stream):
                return self._stream
            old, self._stream, self._key = self._stream, None, None
        if old is not None:
            retire(old, self._name)
        stream = open_()
        with self._lock:
            self._stream, self._key = stream, key
        return stream

    def drop(self) -> None:
        """Forget the current stream and stop it off this thread."""
        with self._lock:
            old, self._stream, self._key = self._stream, None, None
        if old is not None:
            retire(old, self._name)


def _alive(stream: Any) -> bool:
    return not getattr(stream, "closed", False) and bool(getattr(stream, "active", True))


def retire(stream: Any, name: str = "audio") -> threading.Thread:
    """Stop and close `stream` on a daemon thread; never blocks the caller."""
    t = threading.Thread(target=_close, args=(stream,), daemon=True,
                         name=f"retire-{name}-stream")
    t.start()
    return t


def _close(stream: Any) -> None:
    for step in ("stop", "close"):
        try:
            getattr(stream, step)()
        except Exception:
            pass
