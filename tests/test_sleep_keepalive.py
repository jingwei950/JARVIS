"""The sleep keepalive is long enough that Gemini Live keeps the session."""

from __future__ import annotations

import importlib

from jarvis import compat


def test_sleep_keepalive_is_one_second_of_silence() -> None:
    compat.activate()
    gemini = importlib.import_module("core.gemini")
    rate = 16000
    chunk = gemini.sleep_keepalive_chunk(rate)
    assert len(chunk) / (2 * rate) >= 1.0   # 16-bit mono: 0.1 s let the session die at 8 min
    assert set(chunk) == {0}
