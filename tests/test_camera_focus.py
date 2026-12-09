"""Highlighting objects in the camera view: reading Gemini's boxes, and the tool itself without a camera."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from actions import camera_focus as cf  # noqa: E402


def test_parse_boxes_converts_gemini_order_to_xyxy():
    reply = [{"label": "pumpkin", "box_2d": [500, 300, 700, 450]}]
    assert cf.parse_boxes(reply) == [{"label": "PUMPKIN", "box": [0.3, 0.5, 0.45, 0.7]}]


def test_parse_boxes_tolerates_wrappers_swaps_and_junk():
    reply = {"objects": [
        {"label": "mug", "box_2d": [900, 800, 600, 1200]},      # corners swapped, past the edge
        {"label": "nothing", "box_2d": [10, 10, 10, 10]},         # empty
        {"label": "bad", "box_2d": ["a", 1, 2, 3]},
        "text",
        {"box_2d": [0, 0, 100, 100]},
    ]}
    out = cf.parse_boxes(reply, ["mug"])
    assert out[0] == {"label": "MUG", "box": [0.8, 0.6, 1.0, 0.9]}
    assert out[1]["label"] == "MUG"  # one name asked for: an unlabelled box is that
    assert len(out) == 2


def test_parse_boxes_orders_by_what_was_asked():
    reply = [{"label": "coffee mug", "box_2d": [0, 0, 100, 100]},
             {"label": "keyboard", "box_2d": [200, 200, 300, 300]}]
    assert [b["label"] for b in cf.parse_boxes(reply, ["keyboard", "mug"])] == ["KEYBOARD", "COFFEE MUG"]


def test_union():
    boxes = [{"label": "A", "box": [0.1, 0.2, 0.3, 0.4]}, {"label": "B", "box": [0.5, 0.1, 0.6, 0.3]}]
    assert cf.union(boxes) == [0.1, 0.1, 0.6, 0.4]
    assert cf.union([]) is None


class Bus:
    def __init__(self):
        self.events = []

    def emit(self, kind, data):
        self.events.append((kind, data))


class Player:
    camera_open = True

    def __init__(self):
        self.bus = Bus()


def test_clear_empties_the_overlay():
    p = Player()
    out = cf.camera_focus({"action": "clear"}, player=p)
    assert "cleared" in out
    assert p.bus.events == [("hud.media", {"kind": "focus", "boxes": [], "zoom": None})]


def test_highlight_emits_boxes_and_zoom(monkeypatch):
    p = Player()
    monkeypatch.setattr(cf, "_frame", lambda player, full=False: object())
    monkeypatch.setattr(cf, "_detect", lambda img, objects: [
        {"label": "KEYBOARD", "box": [0.1, 0.3, 0.5, 0.5]}, {"label": "MUG", "box": [0.6, 0.2, 0.7, 0.4]}])
    monkeypatch.setattr(cf, "_follow", lambda *a: None)
    out = cf.camera_focus({"action": "zoom", "objects": ["keyboard", "mug", "pumpkin"]}, player=p)
    kind, data = p.bus.events[-1]
    assert data["kind"] == "focus" and len(data["boxes"]) == 2
    assert data["zoom"] == [0.1, 0.2, 0.7, 0.5]
    assert "pumpkin" in out  # reported as not found


def test_tool_is_discovered():
    from core import action_loader

    registry = action_loader.discover_actions(Path(cf.__file__).parent, logger=lambda _m: None)
    assert "camera_focus" in [d["name"] for d in registry.get_tool_declarations()]


def test_no_frame_never_raises():
    assert cf._detect(None, []) is None
    assert cf._read(None, None, "") == ""


def _fast_follow(monkeypatch):
    from core import camera_feed, gemini

    monkeypatch.setattr(cf, "_REFRESH_S", 0.0)
    monkeypatch.setattr(cf.time, "sleep", lambda _s: None)
    monkeypatch.setattr(camera_feed, "latest", lambda max_age=1.0: object())
    return gemini


def test_follow_stops_when_the_vision_model_is_out_of_quota(monkeypatch):
    gemini = _fast_follow(monkeypatch)
    calls = []
    monkeypatch.setattr(gemini, "_cooling", lambda model: True)
    monkeypatch.setattr(cf, "_detect", lambda img, objects: calls.append(1) or [])
    cf._follow(Player(), cf._gen, ["mug"], False)
    assert calls == []   # never falls through to the Live rung the conversation needs


def test_follow_stops_at_the_first_look_nobody_answered(monkeypatch):
    gemini = _fast_follow(monkeypatch)
    calls = []
    monkeypatch.setattr(gemini, "_cooling", lambda model: False)
    monkeypatch.setattr(cf, "_detect", lambda img, objects: calls.append(1) and None)
    cf._follow(Player(), cf._gen, ["mug"], False)
    assert len(calls) == 1
