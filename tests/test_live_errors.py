"""Telling a dead Live session apart from a missing or exhausted Live model."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from core import gemini  # noqa: E402

# What the server said when a stale resumption handle was replayed (jarvis.log, 2026-12-11).
EXPIRED = "1008 None. BidiGenerateContent session not found or expired"
NO_HISTORY = "1008 None. BidiGenerateContent session history not found"
NO_MODEL = "404 NOT_FOUND. models/gemini-9-live is not found for API version v1beta"
QUOTA = "429 RESOURCE_EXHAUSTED. You exceeded your current quota"


def test_an_expired_session_is_not_a_missing_model() -> None:
    for err in (EXPIRED, NO_HISTORY):
        assert gemini.is_session_error(err)
        assert not gemini.is_gone_error(err)


def test_a_missing_model_is_still_gone() -> None:
    assert gemini.is_gone_error(NO_MODEL)
    assert not gemini.is_session_error(NO_MODEL)
    assert not gemini.is_session_error(QUOTA)


def test_an_expired_session_keeps_the_model_on_the_ladder() -> None:
    model = gemini.LIVE_MODELS[0]
    try:
        assert gemini.note_live_failure(model, EXPIRED) is False
        assert gemini.live_model() == model
    finally:
        gemini._cooldown.pop(model, None)
