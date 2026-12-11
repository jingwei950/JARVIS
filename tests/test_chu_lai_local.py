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


def _run_and_capture(monkeypatch, args: dict) -> tuple[str, dict]:
    cl = _plugin()
    seen: dict = {}

    def fake_call(action, base, key, p, player=None):
        seen.update(action=action, p=p)
        return "ok"

    monkeypatch.setattr(cl, "_settings", lambda: ("http://home", "key"))
    monkeypatch.setattr(cl, "_call", fake_call)
    cl._run(args)
    return seen["action"], seen["p"]


def test_turn_off_verb_means_change_with_power_off(monkeypatch) -> None:
    # Seen from gemma4:12b on the PC: {'action': 'turn_off', 'device': 'fan', 'room': 'my room'}
    action, p = _run_and_capture(monkeypatch, {"action": "turn_off", "device": "fan", "room": "my room"})
    assert action == "change"
    assert p["power"] is False
    assert p["kind"] == "fan" and "device" not in p
    assert p["room"] == "my room"


def test_turn_on_verb_means_power_on(monkeypatch) -> None:
    action, p = _run_and_capture(monkeypatch, {"action": "Turn On", "device": "lights"})
    assert action == "change" and p["power"] is True and p["kind"] == "light"


def test_a_real_device_name_is_kept(monkeypatch) -> None:
    _, p = _run_and_capture(monkeypatch, {"action": "read", "kind": "aircon", "device": "Daikin left"})
    assert p["device"] == "Daikin left" and p["kind"] == "aircon"


def test_brightness_under_other_names_and_with_a_percent_sign(monkeypatch) -> None:
    cl = _plugin()
    for args in ({"action": "set_brightness", "kind": "light", "level": "50%"},
                 {"device": "light", "brightness": "50%"},
                 {"action": "change", "kind": "lights", "percentage": 50},
                 {"action": "dim", "device": "lamp", "value": "50 percent"}):
        action, p = _run_and_capture(monkeypatch, args)
        assert action == "change", args
        body, problem = cl._build_change(p)
        assert problem is None, (args, problem)
        assert body["kind"] == "light" and body["command"] == {"brightness": 50}, args


def test_power_given_as_a_word_is_not_always_true(monkeypatch) -> None:
    cl = _plugin()
    _, p = _run_and_capture(monkeypatch, {"action": "change", "kind": "fan", "power": "off"})
    body, _ = cl._build_change(p)
    assert body["command"] == {"power": False}


def test_other_settings_under_other_names(monkeypatch) -> None:
    cl = _plugin()
    _, p = _run_and_capture(monkeypatch, {"kind": "aircon", "temperature": "24°C"})
    assert cl._build_change(p)[0]["command"] == {"target": 24}
    _, p = _run_and_capture(monkeypatch, {"device": "fan", "fan_speed": "3"})
    assert cl._build_change(p)[0]["command"] == {"speed": 3}
    _, p = _run_and_capture(monkeypatch, {"kind": "ac", "power": "on"})
    assert cl._build_change(p)[0] == {"kind": "aircon", "command": {"power": True}}
