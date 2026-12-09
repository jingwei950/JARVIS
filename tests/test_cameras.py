"""Choosing the camera by what the user calls it: "iphone", "the MacBook camera", a device's name."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from core import cameras  # noqa: E402

CAMS = [
    {"index": 0, "name": "Immersed Camera", "builtin": False, "phone": False, "virtual": True},
    {"index": 1, "name": "Xyresicz Camera", "builtin": False, "phone": True, "virtual": False},
    {"index": 2, "name": "FaceTime HD Camera", "builtin": True, "phone": False, "virtual": False},
]


def name(said: str) -> str | None:
    cam = cameras.find(said, CAMS)
    return cam["name"] if cam else None


def test_kinds_and_labels():
    assert [cameras.kind(c) for c in CAMS] == ["virtual", "iphone", "mac"]
    assert [cameras.label(c) for c in CAMS] == ["IMMERSED CAMERA", "IPHONE", "MACBOOK"]


def test_find_by_words():
    assert name("use my iPhone camera") == "Xyresicz Camera"
    assert name("phone") == "Xyresicz Camera"
    assert name("the MacBook camera") == "FaceTime HD Camera"
    assert name("built-in camera") == "FaceTime HD Camera"
    assert name("Xyresicz Camera") == "Xyresicz Camera"
    assert name("immersed") == "Immersed Camera"


def test_find_nothing_for_vague_words():
    assert name("camera") is None
    assert name("") is None
