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


def test_the_fans_own_light(monkeypatch) -> None:
    cl = _plugin()
    for args, level in (
            ({"action": "change", "kind": "fan", "light": True}, "high"),
            ({"action": "turn_on", "device": "fan light"}, "high"),
            ({"action": "turn_off", "kind": "fan_light", "room": "my room"}, "off"),
            ({"kind": "fan", "fan_light": "on"}, "high"),
            ({"action": "change", "device": "fan's light", "fan_light": "dim"}, "low"),
            ({"action": "turn_on", "kind": "fan", "device": "fan light"}, "high")):
        action, p = _run_and_capture(monkeypatch, args)
        assert action == "change", args
        body, problem = cl._build_change(p)
        assert problem is None, (args, problem)
        assert body["kind"] == "fan" and body["command"] == {"light": level}, (args, body)


def test_the_ceiling_light_and_the_fan_itself_are_unchanged(monkeypatch) -> None:
    cl = _plugin()
    _, p = _run_and_capture(monkeypatch, {"action": "turn_on", "device": "light"})
    assert cl._build_change(p)[0] == {"kind": "light", "command": {"power": True}}
    _, p = _run_and_capture(monkeypatch, {"action": "turn_off", "device": "fan"})
    assert cl._build_change(p)[0] == {"kind": "fan", "command": {"power": False}}


def test_the_whole_request_in_action_seen_on_the_pc(monkeypatch) -> None:
    # Every one of these came from gemma4:12b on 2026-12-11 and read the status instead.
    cl = _plugin()
    for args, command, kind in (
            ({"action": "set brightness to 20%", "device": "light", "room": "my room"}, {"brightness": 20}, "light"),
            ({"action": "brightness 20%", "device": "light", "room": "my room"}, {"brightness": 20}, "light"),
            ({"action": "brightness 50", "device": "light", "room": "my room"}, {"brightness": 50}, "light"),
            ({"action": "set to 50%", "device": "light", "room": "my room"}, {"brightness": 50}, "light"),
            ({"action": "turn_on", "device": "fan_light", "room": "my room"}, {"light": "high"}, "fan"),
            ({"action": "turn on the fan light"}, {"light": "high"}, "fan"),
            ({"action": "set the aircon to 24 degrees cool"}, {"target": 24, "mode": "cool"}, "aircon"),
            ({"action": "fan speed 3", "kind": "fan"}, {"speed": 3}, "fan"),
            ({"action": "switch off the lights"}, {"power": False}, "light")):
        action, p = _run_and_capture(monkeypatch, args)
        assert action == "change", (args, p)
        body, problem = cl._build_change(p)
        assert problem is None, (args, problem)
        assert body["kind"] == kind and body["command"] == command, (args, body)


def test_a_status_question_in_action_stays_a_read(monkeypatch) -> None:
    action, _ = _run_and_capture(monkeypatch, {"action": "status of the fan light", "kind": "fan"})
    assert action == "read"


# Every way a small model might split up "turn on the fan's light". Before the
# fix, 9 of these reached the ceiling light, the fan's power or nothing.
FAN_LIGHT_SHAPES = (
    {"action": "turn_on", "kind": "light", "device": "fan"},
    {"action": "turn_on", "kind": "fan", "device": "light"},
    {"action": "turn_on", "device": "fan light", "kind": "light"},
    {"action": "change", "kind": "light", "device": "fan's light", "power": True},
    {"action": "change", "kind": "light", "device": "fan", "power": True},
    {"action": "turn on the fan light", "device": "light"},
    {"action": "turn on the fan's light", "kind": "light", "room": "my room"},
    {"action": "turn_on", "device": "fan_light", "room": "my room"},
    {"action": "change", "kind": "fan", "light": "on"},
    {"action": "turn_on", "kind": "fan", "light": True},
    {"action": "change", "kind": "light", "fan_light": "high"},
    {"action": "turn_on", "kind": "light", "room": "my room", "device": "Fan"},
    {"action": "turn_on", "device": "light on the fan"},
    {"action": "turn_on", "device": "ceiling fan light"},
)


def test_every_way_of_naming_the_fans_light(monkeypatch) -> None:
    cl = _plugin()
    for args in FAN_LIGHT_SHAPES:
        action, p = _run_and_capture(monkeypatch, args)
        assert action == "change", args
        body, problem = cl._build_change(p)
        assert problem is None, (args, problem)
        assert body["kind"] == "fan" and body["command"] == {"light": "high"}, (args, body)
        assert "device" not in body, (args, body)


def test_the_ceiling_light_the_fan_and_named_devices_stay_as_they_were(monkeypatch) -> None:
    cl = _plugin()
    for args, want in (
            ({"action": "turn_on", "kind": "light", "room": "my room"},
             {"room": "my room", "kind": "light", "command": {"power": True}}),
            ({"action": "turn_off", "kind": "fan"}, {"kind": "fan", "command": {"power": False}}),
            ({"action": "change", "kind": "fan", "speed": 3}, {"kind": "fan", "command": {"speed": 3}}),
            ({"action": "set brightness to 20%", "device": "light"},
             {"kind": "light", "command": {"brightness": 20}}),
            ({"action": "turn_on", "kind": "aircon", "device": "Daikin left"},
             {"kind": "aircon", "device": "Daikin left", "command": {"power": True}})):
        _, p = _run_and_capture(monkeypatch, args)
        assert cl._build_change(p)[0] == want, args
