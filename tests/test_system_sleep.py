"""Waking the computer: noticed from the wall clock, and reconnecting does not crawl."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from core.system_sleep import (  # noqa: E402
    MAX_BACKOFF,
    RECENT_WAKE_RETRY,
    SleepDetector,
    retry_delay,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_regular_ticks_are_not_a_sleep() -> None:
    clock = Clock()
    det = SleepDetector(threshold=30, interval=5, clock=clock)
    for _ in range(10):
        clock.now += 5.4          # a busy loop runs a little late
        assert det.tick() == 0.0


def test_a_long_gap_is_reported_once() -> None:
    clock = Clock()
    det = SleepDetector(threshold=30, interval=5, clock=clock)
    clock.now += 5 + 3600         # an hour asleep
    assert det.tick() == 3600
    clock.now += 5
    assert det.tick() == 0.0


def test_clock_set_backwards_is_not_a_sleep() -> None:
    clock = Clock()
    det = SleepDetector(threshold=30, interval=5, clock=clock)
    clock.now -= 600
    assert det.tick() == 0.0


def test_network_failures_back_off_up_to_a_minute() -> None:
    delay = 1.0
    seen = []
    for _ in range(8):
        delay = retry_delay(delay, network_error=True, seconds_since_wake=None)
        seen.append(delay)
    assert seen[:3] == [2, 4, 8]
    assert seen[-1] == MAX_BACKOFF


def test_just_after_a_wake_retries_stay_quick() -> None:
    assert retry_delay(60, network_error=True, seconds_since_wake=5) == RECENT_WAKE_RETRY
    assert retry_delay(60, network_error=True, seconds_since_wake=600) == MAX_BACKOFF


def test_other_errors_wait_three_seconds() -> None:
    assert retry_delay(60, network_error=False, seconds_since_wake=None) == 3
