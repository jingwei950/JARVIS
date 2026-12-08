"""The JARVIS-LVIII bridge: the old loop's window calls become HUD events."""

from __future__ import annotations

import json
from typing import Any

import pytest

from jarvis import compat
from jarvis.core.assistant import Assistant
from jarvis.core.config import Settings
from jarvis.engine import lviii as L
from jarvis.engine import resolve


@pytest.fixture
def a(tmp_path) -> Assistant:
    return Assistant(Settings(tmp_path / "settings.json"))


def events(a: Assistant) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    a.bus.subscribe(out.append)
    return out


def test_log_lines_become_transcripts(a: Assistant) -> None:
    ev = events(a)
    ui = L.HudUI(a)
    ui.write_log("You: what's on today")
    ui.write_log("JARVIS: Two meetings, sir.")
    ui.write_log("SYS: Awake — wake word.")
    ui.write_log("ERR: web_search — timeout")
    got = [(e["type"], e.get("role"), e.get("text"), e.get("level")) for e in ev]
    assert got == [
        ("transcript", "user", "what's on today", None),
        ("transcript", "jarvis", "Two meetings, sir.", None),
        ("log", None, "SYS: Awake — wake word.", "info"),
        ("log", None, "ERR: web_search — timeout", "error"),
    ]


def test_states_and_voice_levels(a: Assistant) -> None:
    ui = L.HudUI(a)
    ui.set_state("SPEAKING")
    assert a.state == "speaking"
    ui.set_state("LISTENING")
    assert a.state == "standby"
    for _ in range(20):
        ui.set_audio_level(0.02)  # room
    ui.set_audio_level(0.6)       # a voice
    assert a.state == "listening"
    ui.set_state("SLEEPING")
    assert a.state == "sleeping"


def test_confirm_and_content(a: Assistant) -> None:
    ev = events(a)
    ui = L.HudUI(a)
    ui.show_confirm("Delete 3 files", "They go to the trash")
    ui.show_content("SEARCH — weather", "Sunny, 31 C")
    ui.hide_confirm()
    kinds = [e["type"] for e in ev]
    assert kinds == ["confirm.request", "hud.report", "confirm.closed"]
    assert ev[1]["cards"][0]["body"] == "Sunny, 31 C"


def test_unknown_window_calls_do_not_crash(a: Assistant) -> None:
    L.HudUI(a).show_quiz_overlay(1, 2, x=3)


def test_refused_key_waits_for_a_new_one(a: Assistant, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    keys = tmp_path / "api_keys.json"
    keys.write_text(json.dumps({"gemini_api_key": "old"}))
    monkeypatch.setattr(compat, "api_keys_file", lambda: keys)
    ui = L.HudUI(a)
    assert ui._win._ready
    ui.prompt_reconfig()
    assert a.state == "error" and not ui._win._ready
    keys.write_text(json.dumps({"gemini_api_key": "new"}))
    assert ui._win._ready


def test_auto_prefers_the_lviii_loop_when_set_up(a: Assistant, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    keys = tmp_path / "api_keys.json"
    monkeypatch.setattr(compat, "api_keys_file", lambda: keys)
    assert resolve("auto", a.settings) == "demo"
    keys.write_text(json.dumps({"gemini_api_key": "k"}))
    assert resolve("auto", a.settings) == "lviii"
    assert resolve("gemini", a.settings) == "gemini"


def test_json_schema_lowercases_types() -> None:
    assert compat.json_schema({"type": "OBJECT", "properties": {"q": {"type": "STRING", "description": "Type"}}}) == \
        {"type": "object", "properties": {"q": {"type": "string", "description": "Type"}}}


def test_news_weather_and_search_widgets(a: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from tests.test_cards import NEWS, WEATHER
    ev = events(a)
    ui = L.HudUI(a)
    ui.show_content("NEWS — top world news today", NEWS)
    ui.show_weather(WEATHER)
    reports = [e for e in ev if e["type"] == "hud.report"]
    assert [c["kind"] for c in reports[0]["cards"]] == ["news", "news"] and reports[0]["append"] is False
    assert reports[1]["cards"][0]["kind"] == "weather" and reports[1]["append"] is True

    import jarvis.engine.web_media as wm
    monkeypatch.setattr(wm, "gather", lambda q: ([{"title": "VR guide", "url": "https://x.com/a"}], [],
                                                 {"id": "1", "author": "a", "title": "t", "url": "u"}))
    done = threading.Event()
    a.bus.subscribe(lambda e: e["type"] == "hud.report" and done.set())
    ui.show_search("search", "VR", "VR is virtual reality.")
    assert done.wait(3)
    last = [e for e in ev if e["type"] == "hud.report"][-1]
    assert [c["kind"] for c in last["cards"]] == ["text", "video", "news"]


def test_video_player_round_trip(a: Assistant, tmp_path) -> None:
    from jarvis.core import media
    ev = events(a)
    ui = L.HudUI(a)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    ui.show_video(str(clip), "clip.mp4")
    shown = [e for e in ev if e["type"] == "hud.media"][-1]
    assert shown["open"] and shown["src"].startswith("/media/")
    assert media.lookup(shown["src"].split("/")[2]) == clip.resolve()
    assert ui.video_is_playing() and ui.video_state()["kind"] == "video"
    ui.media_report({"type": "media.state", "seq": shown["seq"], "position": 12.5, "duration": 60, "paused": True})
    assert ui.video_state() == {"kind": "video", "position": 12.5, "duration": 60.0, "paused": True}
    ui.seek_video(10)
    assert ev[-1]["cmd"] == "seek"
    ui.media_report({"type": "media.closed"})
    assert not ui.video_is_playing()
    assert media.lookup("nope") is None
