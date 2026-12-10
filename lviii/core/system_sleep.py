"""Noticing that the computer was asleep, and how fast to reconnect afterwards.

While a laptop sleeps, the Gemini Live websocket dies without either side being
told: the server drops it, and the client only finds out when a keepalive ping
goes unanswered, 20 to 40 seconds after the lid opens. Until then the user talks
into a dead socket. The microphone and speaker streams can come back stale too.

So rather than wait for the socket to fail, JARVIS watches for the jump a sleep
leaves in the wall clock and rebuilds the session (and its audio streams) at once.

The wall clock is the one to watch: on macOS the monotonic clock stops while the
machine sleeps, so the event loop's own timers never see the gap, but `time.time`
does. On Windows both clocks keep running, and the wall clock still shows it.
"""
from __future__ import annotations

import time
from collections.abc import Callable

# How often the watcher looks at the clock. A wake is noticed within this long.
TICK_SECONDS = 5.0
# A gap this much longer than one tick means the machine was asleep (or the
# process was frozen that long, which leaves the connection just as stale).
SLEEP_THRESHOLD = 30.0
# Right after a wake the network is often still coming back. Retry quickly for
# this long instead of letting the backoff climb towards a minute.
RECENT_WAKE_WINDOW = 60.0
RECENT_WAKE_RETRY = 2.0
MAX_BACKOFF = 60.0


class SleepDetector:
    """Call `tick()` every `TICK_SECONDS`; it returns how long the computer slept
    since the last tick, or 0.0 when it did not."""

    def __init__(self, threshold: float = SLEEP_THRESHOLD,
                 interval: float = TICK_SECONDS,
                 clock: Callable[[], float] = time.time) -> None:
        self._threshold = threshold
        self._interval = interval
        self._clock = clock
        self._last = clock()

    def tick(self) -> float:
        now = self._clock()
        gap = now - self._last - self._interval
        self._last = now
        # A clock set backwards is not a sleep.
        return gap if gap >= self._threshold else 0.0


def retry_delay(previous: float, network_error: bool,
                seconds_since_wake: float | None) -> float:
    """Seconds to wait before the next connection attempt.

    Network failures double the wait up to a minute, except just after a wake,
    when the Wi-Fi is usually a few seconds from coming back and a minute-long
    wait is what made JARVIS feel slow."""
    if not network_error:
        return 3.0
    if seconds_since_wake is not None and seconds_since_wake < RECENT_WAKE_WINDOW:
        return RECENT_WAKE_RETRY
    return min(max(previous, 1.0) * 2, MAX_BACKOFF)
