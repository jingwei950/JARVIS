"""A dropped Live session must not set a good Live model aside for six hours."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from core import gemini  # noqa: E402

# Seen on the Air after a "1011 Internal error encountered" drop.
SESSION_GONE = [
    "1008 None. BidiGenerateContent session not found or expired",
    "1008 None. BidiGenerateContent session history not found",
]


@pytest.fixture(autouse=True)
def _fresh_ladder():
    gemini._cooldown.clear()
    gemini._gone.clear()
    yield
    gemini._cooldown.clear()
    gemini._gone.clear()


@pytest.mark.parametrize("err", SESSION_GONE)
def test_lost_session_does_not_demote_the_model(err: str) -> None:
    top = gemini.LIVE_MODELS[0]
    assert gemini.note_live_failure(top, err) is False
    assert gemini.live_model() == top


@pytest.mark.parametrize("err", SESSION_GONE)
def test_lost_session_drops_the_resumption_handle(err: str) -> None:
    assert gemini.is_resume_rejected(err)


def test_a_model_that_is_really_gone_is_still_set_aside() -> None:
    top = gemini.LIVE_MODELS[0]
    assert gemini.note_live_failure(top, "404 NOT_FOUND. models/x is not found for API version v1beta")
    assert gemini.live_model() != top


def test_quota_still_moves_down_the_ladder() -> None:
    top = gemini.LIVE_MODELS[0]
    assert gemini.note_live_failure(top, "429 RESOURCE_EXHAUSTED")
    assert gemini.live_model() != top


def test_ordinary_drops_are_not_resume_rejections() -> None:
    assert not gemini.is_resume_rejected("1011 None. Internal error encountered.")
