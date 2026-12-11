"""Smart home widgets: Chu Lai's GET /devices answer becomes one card per device, for every device."""

from __future__ import annotations

from typing import Any

from jarvis.core.assistant import Assistant
from jarvis.core.config import Settings
from jarvis.engine import home_cards as H
from jarvis.engine import lviii as L

DEVICES = {"rooms": [
    {"id": "r1", "name": "Jw's room", "devices": [
        {"id": "d1", "name": "Aircon", "kind": "aircon", "reading": {"power": True, "mode": "cool", "target": 24},
         "line": "on, cool, set to 24°, fan auto, room 29°"},
        {"id": "d2", "name": "Ceiling fan", "kind": "fan", "remembered": True,
         "line": "I last set it to on, speed 3, light off"},
        {"id": "d5", "name": "Light", "kind": "light", "line": "on, 70%, 4000 K"},
    ]},
    {"id": "r2", "name": "Living room", "devices": [
        {"id": "d3", "name": "Aircon", "kind": "aircon", "line": "off, room 30°"},
        {"id": "d4", "name": "Air purifier", "kind": "purifier",
         "problem": {"reason": "notAnswering", "message": "not answering"}, "line": "not answering right now"},
    ]},
]}


def by_id(cs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {c["id"]: c for c in cs}


def test_whole_home_has_summary_devices_and_temperatures() -> None:
    cs = H.home_cards(DEVICES, outside=27.3)
    assert cs[0]["id"] == "home-summary" and cs[-1]["id"] == "home-temp"
    assert len(cs) == 7
    s = cs[0]
    assert s["big"] == "3" and s["caption"] == ["OF 5", "DEVICES ON"]
    assert s["note"] == "Jw's room 29°. Living room 30°. Outside 27°."
    assert "sir" not in " ".join(str(c.get("note", "")) for c in cs)
    t = cs[-1]
    assert [i["label"] for i in t["items"]] == ["JW'S ROOM", "LIVING ROOM", "OUTSIDE"]
    assert t["peak"] == "LIVING ROOM"


def test_each_device_kind() -> None:
    c = by_id(H.home_cards(DEVICES))
    ac = c["home-r1-d1"]
    assert ac["label"] == "AIRCON // JW'S ROOM" and ac["big"] == "24°" and ac["power"] is True
    assert ac["rows"] == [["MODE", "COOL"], ["FAN", "AUTO"]] and ac["meter"]["mark"] == 29
    fan = c["home-r1-d2"]
    assert fan["label"] == "CEILING FAN // JW'S ROOM" and fan["big"] == "3" and fan["tag"] == "REMEMBERED"
    assert fan["meter"] == {"type": "blocks", "min": 0, "max": 9, "value": 3}
    light = c["home-r1-d5"]
    assert light["big"] == "70" and light["rows"] == [["WHITE", "4000 K"]] and light["meter2"]["value"] == 4000
    off = c["home-r2-d3"]
    assert off["state"] == "off" and off["title"] == "OFF" and off["rows"] == [["ROOM", "30°"]]
    bad = c["home-r2-d4"]
    assert bad["state"] == "problem" and bad["note"] == "Device not answering." and bad["power"] is None


def test_a_narrow_read_shows_every_device_asked_about_first() -> None:
    cs = H.home_cards(DEVICES, room="jw's room", kind="aircon")
    assert [c["id"] for c in cs] == ["home-r1-d1", "home-r1-d2", "home-r1-d5", "home-r2-d3", "home-r2-d4"]
    assert not any(c["id"] in ("home-summary", "home-temp") for c in cs)
    cs = H.home_cards(DEVICES, kind="aircon")
    assert [c["id"] for c in cs][:2] == ["home-r1-d1", "home-r2-d3"] and len(cs) == 5


def test_nothing_matching_shows_no_widgets() -> None:
    assert H.home_cards(DEVICES, room="Kitchen") == []


def test_a_big_home_shows_more_than_eight_devices() -> None:
    big = {"rooms": [{"id": "r", "name": "Room", "devices": [
        {"id": f"d{i}", "name": f"Light {i}", "kind": "light", "line": "on, 50%"} for i in range(10)]}]}
    assert len(H.home_cards(big, kind="light")) == 10
    assert len(H.home_cards(big)) == 11  # the summary and every device


def test_hud_shows_home_widgets(tmp_path, monkeypatch) -> None:
    a = Assistant(Settings(tmp_path / "settings.json"))
    ev: list[dict[str, Any]] = []
    a.bus.subscribe(ev.append)
    ui = L.HudUI(a)
    ui.show_home(DEVICES, room="Living room", kind="aircon")
    rep = [e for e in ev if e["type"] == "hud.report"][-1]
    assert rep["append"] is True and [c["id"] for c in rep["cards"]] == [
        "home-r2-d3", "home-r1-d1", "home-r1-d2", "home-r1-d5", "home-r2-d4"]
    monkeypatch.setattr(L, "_outside_temp", lambda: 27.0)
    monkeypatch.setattr(L.threading, "Thread", lambda target, **k: type("T", (), {"start": staticmethod(target)})())
    ui.show_home(DEVICES, whole=True)
    rep = [e for e in ev if e["type"] == "hud.report"][-1]
    assert rep["append"] is False and rep["cards"][0]["id"] == "home-summary"
