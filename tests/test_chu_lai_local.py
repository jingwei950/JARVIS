"""Chu Lai home tool when a small local model calls it (Ollama gets the short brief)."""

from __future__ import annotations

from jarvis import compat


def _plugin():
    compat.activate()
    import importlib

    return importlib.import_module("plugins.chu_lai")


def test_missing_action_with_a_setting_means_change() -> None:
    cl = _plugin()
    assert cl.action_of({"kind": "light", "room": "my room", "power": False}) == "change"
    assert cl.action_of({"kind": "fan", "speed": 3}) == "change"


def test_missing_action_without_settings_means_read() -> None:
    cl = _plugin()
    assert cl.action_of({"kind": "light", "room": "my room"}) == "read"
    assert cl.action_of({}) == "read"


def test_an_explicit_action_wins() -> None:
    cl = _plugin()
    assert cl.action_of({"action": "read", "power": True}) == "read"
    assert cl.action_of({"action": "CHANGE"}) == "change"


def test_brief_tells_a_small_model_about_action_and_power() -> None:
    brief = _plugin().PLUGIN["brief"]
    assert "action" in brief and "power" in brief
