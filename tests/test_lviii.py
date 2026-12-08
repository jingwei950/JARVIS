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
    assert "close_after" not in reports[0] and "close_after" not in reports[1]
    # During the opening briefing the same widgets close after a minute.
    ui.mark_briefing()
    ui.show_content("NEWS — top world news today", NEWS)
    ui.show_weather(WEATHER)
    assert [e.get("close_after") for e in ev if e["type"] == "hud.report"][-2:] == [60_000, 60_000]

    from concurrent.futures import Future

    import jarvis.engine.web_media as wm

    def ready(v):
        f: Future = Future()
        f.set_result(v)
        return f

    monkeypatch.setattr(wm, "start", lambda q: {"pages": ready([{"title": "VR guide", "url": "https://x.com/a"}]),
                                                "images": ready([]),
                                                "video": ready({"id": "1", "author": "a", "title": "t", "url": "u"})})
    monkeypatch.setattr(wm, "download_tiktok", lambda v: None)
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


def test_file_and_folder_handed_over(a: Assistant, tmp_path) -> None:
    ev = events(a)
    ui = L.HudUI(a)
    said: list[str] = []
    ui.on_text_command = said.append
    doc = tmp_path / "notes.txt"
    doc.write_text("hello")
    proj = tmp_path / "proj"
    (proj / "node_modules").mkdir(parents=True)
    (proj / "node_modules" / "x.js").write_text("")
    (proj / "app.py").write_text("")
    ui.load_file(str(doc))
    ui.load_file(str(proj))
    import time as _t
    _t.sleep(0.2)
    files = [e for e in ev if e["type"] == "file"]
    assert files[0]["name"] == "notes.txt" and files[0]["detail"] == "5 B"
    assert files[1]["kind"] == "folder" and files[1]["detail"] == "1 files"
    assert ui.current_file == str(proj)
    assert said[0].startswith("[FILE_UPLOADED]") and said[1].startswith("[FOLDER_UPLOADED]")
    ui.clear_file()
    assert ui.current_file is None and ev[-1]["name"] == ""


def test_quiz_code_job_and_review(a: Assistant) -> None:
    import time as _t
    ev = events(a)
    ui = L.HudUI(a)
    said: list[str] = []
    ui.on_text_command = said.append
    qs = [{"question": "2+2?", "options": ["3", "4"], "answer": "4", "type": "mc"},
          {"question": "Capital of France?", "answer": "Paris", "type": "open"}]
    ui.show_quiz("maths", qs, lambda q, g: (g == q["answer"]) if q["type"] == "mc" else None)
    board = [e for e in ev if e["type"] == "hud.board"]
    assert board[-1]["quiz"]["question"] == "2+2?" and "answer" not in board[-1]["quiz"]
    ui.quiz_command({"type": "quiz.answer", "given": "4"})
    assert [e for e in ev if e["type"] == "hud.board"][-1]["quiz"]["result"]["correct"] is True
    ui.quiz_command({"type": "quiz.next"})
    ui.quiz_command({"type": "quiz.answer", "given": "paris"})
    ui.quiz_command({"type": "quiz.next"})
    _t.sleep(0.2)
    assert said and said[0].startswith("[QUIZ_DONE] topic=maths | auto-marked 1/2 correct, 1 still need")
    assert [e for e in ev if e["type"] == "hud.board"][-1]["closed"] == "quiz"

    ui.show_code_job({"status": "writing", "started": 0, "request": "add tests", "folder": "app", "model": "m",
                      "files": {"a.py": {"state": "done", "what": "x"}}, "steps": [(1.0, "read"), (2.0, "plan")]})
    code = [e for e in ev if e["type"] == "hud.board"][-1]["code"]
    assert code["files"][0]["path"] == "a.py" and code["steps"][0]["msg"] == "plan"
    ui.show_review("Contract", "Two issues.",
                   [{"heading": "b", "severity": "note"}, {"heading": "a", "severity": "serious"}])
    assert [f["heading"] for f in ev[-1]["review"]["findings"]] == ["a", "b"]


def test_tiktok_file_replaces_embed(a: Assistant, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    import jarvis.engine.web_media as wm
    f = tmp_path / "123.mp4"
    f.write_bytes(b"x" * 20_000)
    monkeypatch.setattr(wm, "download_tiktok", lambda v: f)
    ev = events(a)
    L.HudUI(a)._play_tiktok_file("vr", {"id": "123", "author": "a", "url": "u"})
    e = [e for e in ev if e["type"] == "hud.report"][-1]
    card = e["cards"][0]
    assert e["replace_only"] and e["append"] and card["id"] == "tiktok" and card["file"] is True
    assert card["src"].startswith("/media/") and card["src"].endswith("/123.mp4")


def test_search_progress_then_widgets(a: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    from concurrent.futures import Future

    import jarvis.engine.web_media as wm

    def done(v):
        f: Future = Future()
        f.set_result(v)
        return f

    slow: Future = Future()
    monkeypatch.setattr(wm, "start", lambda q: {"pages": done([{"title": "VR guide", "url": "https://x.com/a"}]),
                                                "images": slow, "video": done(None)})
    ev = events(a)
    ui = L.HudUI(a)
    ui.search_started("search", "VR")
    shown = threading.Event()
    a.bus.subscribe(lambda e: e["type"] == "hud.report" and shown.set())
    ui.show_search("search", "VR", "VR is virtual reality.")
    assert shown.wait(5)
    tasks = [e for e in ev if e["type"] == "hud.task"]
    assert tasks and tasks[0]["title"] == "WEB SEARCH" and tasks[-1].get("done") is True
    first = [e for e in ev if e["type"] == "hud.report"][0]
    assert [c["kind"] for c in first["cards"]] == ["text", "news"]
    # a picture that arrives later joins the widgets, only while they are up
    late = threading.Event()
    a.bus.subscribe(lambda e: e["type"] == "hud.report" and e.get("append") and late.set())
    slow.set_result([{"image": "https://x/i.jpg", "title": "pic"}])
    assert late.wait(5)
    last = [e for e in ev if e["type"] == "hud.report"][-1]
    assert last["if_showing"] == "summary" and [c["kind"] for c in last["cards"]] == ["image"]


def test_listening_while_asleep_stays_sleeping(a: Assistant) -> None:
    ev = events(a)
    ui = L.HudUI(a)
    ui.wake_get_state = lambda: {"enabled": True, "awake": False, "ready": True}
    ui.set_state("SLEEPING")
    ui.set_state("LISTENING")  # the goodnight line's audio ending
    assert [e["state"] for e in ev if e["type"] == "state"][-2:] == ["sleeping", "sleeping"]
    ui.wake_get_state = lambda: {"enabled": True, "awake": True, "ready": True}
    ui.set_state("LISTENING")
    assert [e["state"] for e in ev if e["type"] == "state"][-1] == "standby"


def test_several_searches_make_one_set_of_widgets(a: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    from concurrent.futures import Future

    import jarvis.engine.web_media as wm

    def ready(v):
        f: Future = Future()
        f.set_result(v)
        return f

    monkeypatch.setattr(wm, "start", lambda q: {"pages": ready([{"title": f"{q} page", "url": f"https://x.com/{q}"}]),
                                                "images": ready([]), "video": ready(None)})
    ev = events(a)
    ui = L.HudUI(a)
    ui.search_started("search", "quest 3")
    ui.show_search("search", "quest 3", "Quest 3 is a headset.")
    ui.search_started("search", "vision pro")
    ui.show_search("search", "vision pro", "Vision Pro is a headset.")
    shown = threading.Event()
    a.bus.subscribe(lambda e: e["type"] == "hud.report" and shown.set())
    ui.set_state("SPEAKING")  # JARVIS starts answering: everything goes up at once
    assert shown.wait(5)
    reports = [e for e in ev if e["type"] == "hud.report"]
    assert len(reports) == 1
    titles = [c.get("title") for c in reports[0]["cards"] if c["kind"] == "news"]
    assert titles == ["quest 3 page", "vision pro page"]
    tasks = [e for e in ev if e["type"] == "hud.task"]
    assert sum(1 for t in tasks if t.get("done")) == 1
