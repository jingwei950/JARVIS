"""The ROUTINES and PLUGINS panels, against the old routine engine and the old plugins."""

from __future__ import annotations

import json
import types
from typing import Any

import pytest

from jarvis import compat
from jarvis.core.bus import Bus
from jarvis.engine.lviii import Panels

compat.activate()


@pytest.fixture
def setup(tmp_path, monkeypatch: pytest.MonkeyPatch):
    import memory.config_manager as cm
    from core.plugin_loader import discover_plugins
    from core.routines import desktop
    from core.routines.engine import RoutineEngine

    monkeypatch.setattr(cm, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cm, "CONFIG_FILE", tmp_path / "api_keys.json")
    (tmp_path / "api_keys.json").write_text(json.dumps(
        {"plugin_config": {"chu_lai": {"address": "100.1.2.3", "home_key": "secret"}}}))
    reg = discover_plugins(compat.LVIII / "plugins", set(), logger=lambda m: None)
    eng = RoutineEngine(tmp_path / "routines.json", None, log=lambda m: None, autostart=False)
    desktop.seed_defaults(eng, True)
    monkeypatch.setattr(desktop, "_engine", eng)
    bus = Bus()
    seen: list[dict[str, Any]] = []
    bus.subscribe(seen.append)
    return Panels(bus, types.SimpleNamespace(_plugin_registry=reg)), seen, tmp_path, eng


def test_routines_list_and_toggle(setup) -> None:
    panels, seen, _, eng = setup
    panels.publish_routines()
    names = [r["name"] for r in seen[-1]["items"]]
    assert names == ["Opening briefing", "Check-in", "News watch"]
    rid = seen[-1]["items"][1]["id"]
    panels.routine({"type": "routine.toggle", "id": rid, "enabled": False})
    assert eng.get(rid)["enabled"] is False
    assert seen[-1]["items"][1]["enabled"] is False


def test_builtin_routines_cannot_be_deleted(setup) -> None:
    panels, seen, _, _ = setup
    panels.publish_routines()
    rid = seen[-1]["items"][0]["id"]
    panels.routine({"type": "routine.remove", "id": rid})
    assert "turned off, not deleted" in seen[-1]["note"]


def test_plugins_never_send_secrets(setup) -> None:
    panels, seen, _, _ = setup
    panels.publish_plugins()
    plugins = {p["id"]: p for p in seen[-1]["plugins"]}
    assert set(plugins) == {"chu_lai", "obsidian_vault", "stock_quote", "telegram_account"}
    fields = {f["key"]: f for f in plugins["chu_lai"]["settings"]["fields"]}
    assert fields["address"]["value"] == "100.1.2.3"
    assert fields["home_key"] == {**fields["home_key"], "set": True} and "value" not in fields["home_key"]
    assert "secret" not in json.dumps(seen[-1])


def test_saving_keeps_a_secret_left_empty(setup) -> None:
    panels, seen, tmp, _ = setup
    panels.plugin({"type": "plugin.config", "namespace": "chu_lai", "values": {"address": "100.9.9.9", "home_key": ""}})
    stored = json.loads((tmp / "api_keys.json").read_text())["plugin_config"]["chu_lai"]
    assert stored == {"address": "100.9.9.9", "home_key": "secret"}
    note = {p["id"]: p["note"] for p in seen[-1]["plugins"]}["chu_lai"]
    assert note == "Saved."


def test_enable_switch_is_saved(setup) -> None:
    panels, seen, tmp, _ = setup
    panels.plugin({"type": "plugin.enable", "id": "stock_quote", "enabled": False})
    assert {p["id"]: p["enabled"] for p in seen[-1]["plugins"]}["stock_quote"] is False


def test_language_setting_is_saved_and_becomes_a_prompt_rule(setup) -> None:
    import memory.config_manager as cm

    panels, seen, tmp, _ = setup
    panels.voice({"type": "voice.refresh"})
    assert seen[-1]["language"] == "en_zh"
    assert [x["id"] for x in seen[-1]["languages"]] == ["en_zh", "en", "zh"]
    panels.voice({"type": "voice.set", "language": "zh"})
    assert json.loads((tmp / "api_keys.json").read_text())["language"] == "zh"
    assert seen[-1]["language"] == "zh"
    assert "ONLY Mandarin Chinese" in cm.language_rule()
    assert "ONLY English or Mandarin" in cm.language_rule("en_zh")
    cm.save_language("fr")  # not offered: falls back to the default
    assert cm.get_language() == "en_zh"


def test_output_volume_slider(setup, monkeypatch: pytest.MonkeyPatch) -> None:
    from core import audio_devices as ad

    panels, seen, _, _ = setup
    monkeypatch.setattr(ad, "list_devices", lambda kind, refresh=False: [])
    monkeypatch.setattr(ad, "get_output_volume", lambda name="": 40)
    calls: list[tuple[int, str]] = []
    monkeypatch.setattr(ad, "set_output_volume", lambda v, name="": calls.append((v, name)) or True)
    panels.voice({"type": "voice.refresh"})
    assert seen[-1]["volume"] == 40
    panels.voice({"type": "voice.volume", "value": 150, "device": "Speakers"})
    assert calls == [(100, "Speakers")]
    assert seen[-1]["note"] == "Volume 100%."
    monkeypatch.setattr(ad, "get_output_volume", lambda name="": None)
    panels.voice({"type": "voice.refresh"})
    assert seen[-1]["volume"] is None  # the HUD hides the slider where the system won't say
