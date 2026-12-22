"""Interrupting, timing and slow starts, through the whole local voice conversation.

The real voice loop and the real pipeline engine, with stand-ins for the microphone,
speaker, recognition, model and voice (scripts/sweep/voice_harness.py). The scenarios'
own docstrings say what each one is about; ``python scripts/sweep/voice.py`` prints them.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "sweep"))

import voice  # noqa: E402


@pytest.fixture(scope="module")
def reports() -> dict:
    return voice.talk()


@pytest.mark.parametrize("name", voice.SCENARIOS)
def test_conversation(reports: dict, name: str) -> None:
    r = reports[name]
    assert r["ok"], f"{r.get('about', '')}\n" + "\n".join(r["problems"])
