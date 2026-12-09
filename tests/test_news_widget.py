"""News widgets by voice: point at one, open it up into the article, open it in the browser."""

from __future__ import annotations

import importlib
import json
from typing import Any

import pytest

from jarvis import compat
from jarvis.core.assistant import Assistant
from jarvis.core.config import Settings
from jarvis.engine import articles, cards
from jarvis.engine import lviii as L

NEWS = """<<<UNTRUSTED source=web>>>
Latest news: world news today

1. Storm hits coast  [Reuters]
   Thousands without power after the storm.
   https://example.com/a

2. Nvidia shares climb on new chip  [BBC]
   Stocks rose for a third day.
   https://example.com/b

3. Election results announced  [CNA]
   https://news.google.com/rss/articles/CBMiABC?oc=5
<<<END UNTRUSTED>>>"""


@pytest.fixture
def a(tmp_path) -> Assistant:
    return Assistant(Settings(tmp_path / "settings.json"))


@pytest.fixture
def ui(a: Assistant) -> L.HudUI:
    u = L.HudUI(a)
    u.show_content("NEWS", NEWS)
    return u


def reports(a: Assistant) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    a.bus.subscribe(lambda e: out.append(e) if e["type"] == "hud.report" else None)
    return out


ARTICLE = {"url": "https://example.com/b", "title": "Nvidia shares climb", "source": "BBC", "published": "2026-12-08",
           "image": "", "paragraphs": ["First paragraph of the story, long enough.", "## A heading", "Second one."],
           "error": ""}


def test_news_cards_keep_their_address():
    cs = cards.news_cards("NEWS", NEWS)
    assert [c.get("url") for c in cs] == ["https://example.com/a", "https://example.com/b",
                                         "https://news.google.com/rss/articles/CBMiABC?oc=5"]
    assert cs[2]["body"] == "" and cs[1]["n"] == 2 and cs[1]["source"] == "BBC"


def test_web_result_cards_keep_their_address():
    pages = [{"title": "What is VR", "snippet": "Virtual reality is...", "url": "https://www.example.com/vr"}]
    web = [c for c in cards.search_cards("vr", "VR is a thing.", pages, [], None) if c["id"].startswith("web")]
    assert web[0]["url"] == "https://www.example.com/vr"


@pytest.mark.parametrize("which,title", [
    ("2", "Nvidia shares climb on new chip"), ("the second one", "Nvidia shares climb on new chip"),
    ("third", "Election results announced"), ("last", "Election results announced"),
    ("the nvidia story", "Nvidia shares climb on new chip"), ("1st", "Storm hits coast"),
])
def test_find_card(ui: L.HudUI, which: str, title: str) -> None:
    card, all_ = ui.find_card(which)
    assert len(all_) == 3 and card and card["title"] == title


def test_find_card_vague_and_out_of_range(ui: L.HudUI) -> None:
    assert ui.find_card("it")[0] is None       # three up, none talked about yet
    assert ui.find_card("7")[0] is None
    ui._focus = "news-2"
    assert ui.find_card("open it")[0]["id"] == "news-2"
    assert ui.find_card("")[0]["id"] == "news-2"


def test_expand_then_open_then_close(ui: L.HudUI, a: Assistant, monkeypatch) -> None:
    ev = reports(a)
    monkeypatch.setattr(articles, "read_story", lambda url, *a: dict(ARTICLE, url="https://www.bbc.com/real"))
    opened: list[str] = []
    monkeypatch.setattr(L, "open_in_browser", opened.append)
    card, _ = ui.find_card("second")
    art = ui.expand_card(card)
    assert art["title"] == "Nvidia shares climb"
    assert [e["cards"][0].get("loading") for e in ev] == [True, None]
    assert ev[1]["cards"][0]["expanded"] and ev[1]["cards"][0]["article"]["paragraphs"][0].startswith("First")
    assert all(e["append"] for e in ev)
    # the tracked copy now carries the article, so "open it" goes to the publisher's own page
    card, _ = ui.find_card("it")
    assert card["id"] == "news-2"
    assert ui.open_card(card) == "https://www.bbc.com/real" and opened == ["https://www.bbc.com/real"]
    assert ui.collapse_card()
    back = ev[-1]["cards"][0]
    assert back["id"] == "news-2" and "expanded" not in back and "article" not in back
    assert len(ui.screen_cards()) == 3


def test_expanding_another_shrinks_the_first(ui: L.HudUI, a: Assistant, monkeypatch) -> None:
    monkeypatch.setattr(articles, "read_story", lambda url, *a: dict(ARTICLE))
    ui.expand_card(ui.find_card("1")[0])
    ev = reports(a)
    ui.expand_card(ui.find_card("3")[0])
    first = ev[0]["cards"]
    assert [c["id"] for c in first] == ["news-1", "news-3"] and "expanded" not in first[0]


def test_closed_widgets_can_still_be_named(ui: L.HudUI, a: Assistant, monkeypatch) -> None:
    a.bus.emit("hud.clear", {})
    assert [c["id"] for c in ui.screen_cards()] == ["news-1", "news-2", "news-3"]
    ev = reports(a)
    monkeypatch.setattr(articles, "read_story", lambda url, *a: dict(ARTICLE))
    ui.expand_card(ui.find_card("2")[0])
    assert len(ev) == 2 and ev[1]["cards"][0].get("article")  # comes back on its own, opened up


def test_hud_says_what_is_still_up(ui: L.HudUI) -> None:
    ui._report_at = 0
    ui.hud_shown({"ids": ["news-1", "news-3"]})
    assert [c["id"] for c in ui.screen_cards()] == ["news-1", "news-3"]
    ui.hud_shown({"ids": []})
    assert len(ui.screen_cards()) == 2  # gone from screen, still nameable for a while


def test_tool(ui: L.HudUI, monkeypatch) -> None:
    compat.activate()
    tool = importlib.import_module("actions.news_widget")
    monkeypatch.setattr(articles, "read_story", lambda url, *a: dict(ARTICLE))
    opened: list[str] = []
    monkeypatch.setattr(L, "open_in_browser", opened.append)
    out = tool.news_widget({"action": "expand", "which": "second"}, player=ui)
    assert "status=done" in out and "First paragraph" in out and "<<<UNTRUSTED" in out
    out = tool.news_widget({"action": "open"}, player=ui)
    assert "status=done" in out and opened == ["https://example.com/b"]
    out = tool.news_widget({"action": "open", "which": "the cricket one"}, player=ui)
    assert "Which one" in out and "Storm hits coast" in out
    assert "status=fail" in tool.news_widget({"action": "open"}, player=None)



def test_dismiss_clears_every_widget(a: Assistant, ui: L.HudUI) -> None:
    compat.activate()
    tool = importlib.import_module("actions.news_widget")
    sent: list[str] = []
    a.bus.subscribe(lambda e: sent.append(e["type"]))
    out = tool.news_widget({"action": "dismiss"}, player=ui)
    assert "status=done" in out and "dismissed=" in out and "hud.clear" in sent
    with ui._wlock:
        assert ui._shown == []
    assert "nothing was on screen" in tool.news_widget({"action": "dismiss"}, player=ui)


# --- the article reader ----------------------------------------------------------------------

PAGE = """<html><head><title>Ignored</title>
<meta property="og:title" content="Big storm hits the coast">
<meta property="og:site_name" content="Reuters">
<meta property="article:published_time" content="2026-12-08T10:00:00Z">
<meta property="og:image" content="/img/storm.jpg"></head>
<body><nav><p>Home News Sport and a menu that is long enough to count</p></nav>
<article><h1>Big storm</h1>
<p>Thousands of homes were left without power on Monday after a storm hit the coast.</p>
<h2>Clean-up begins</h2>
<p>Crews began clearing fallen trees overnight, and officials said power would be back by Wednesday.</p>
<p>Subscribe to our newsletter</p>
<p>The weather service warned that more rain was likely over the coming days across the region.</p>
</article><footer><p>All rights reserved. Copyright Reuters and its partners worldwide.</p></footer></body></html>"""


def test_reader_keeps_the_article(monkeypatch) -> None:
    monkeypatch.setattr(articles, "_get", lambda url, timeout=8.0, **k: ("https://reuters.com/x", PAGE))
    monkeypatch.setattr(articles, "_trafilatura", lambda page, url: [])
    art = articles.read("https://reuters.com/x")
    assert art["title"] == "Big storm hits the coast" and art["source"] == "Reuters"
    assert art["published"] == "2026-12-08" and art["image"] == "https://reuters.com/img/storm.jpg"
    assert art["paragraphs"] == [
        "Thousands of homes were left without power on Monday after a storm hit the coast.",
        "## Clean-up begins",
        "Crews began clearing fallen trees overnight, and officials said power would be back by Wednesday.",
        "The weather service warned that more rain was likely over the coming days across the region.",
    ]
    assert not art["error"]


def test_reader_failure_is_reported(monkeypatch) -> None:
    def boom(url, timeout=8.0, **k):
        raise OSError("timed out")
    monkeypatch.setattr(articles, "_get", boom)
    art = articles.read("https://example.com/x")
    assert art["paragraphs"] == [] and "timed out" in art["error"]


def test_google_news_link_is_decoded(monkeypatch) -> None:
    calls: list[str] = []

    def fake(url, timeout=8.0, data=None, headers=None):
        calls.append(url)
        if "batchexecute" in url:
            inner = json.dumps(["garturlres", "https://www.cna.com/real-story", 1])
            rows = [["wrb.fr", "Fbv4je", inner, None, None, None, "generic"], ["di", 1], ["af.httprm", 1]]
            return url, ")]}'\n\n" + json.dumps(rows)
        return url, '<c-wiz><div jscontroller="x" data-n-a-sg="SIG" data-n-a-ts="1733650000"></div></c-wiz>'

    monkeypatch.setattr(articles, "_get", fake)
    assert articles.resolve("https://news.google.com/rss/articles/CBMiABC?oc=5") == "https://www.cna.com/real-story"
    assert articles.resolve("https://example.com/a") == "https://example.com/a"


def test_tiktok_and_pictures_are_not_stories(a: Assistant) -> None:
    """'Expand the first one' on a web search means WEB // 01, not the TikTok beside it."""
    ui = L.HudUI(a)
    pages = [{"title": "What is VR", "snippet": "Virtual reality is...", "url": "https://www.example.com/vr"},
             {"title": "VR headsets", "snippet": "Best of 2026", "url": "https://www.example.com/headsets"}]
    video = {"id": "1", "author": "a", "url": "https://www.tiktok.com/@a/video/1", "title": "VR clip"}
    ims = [{"image": "https://example.com/p.jpg", "title": "pic", "url": "https://example.com/p"}]
    a.bus.emit("hud.report", {"cards": cards.search_cards("vr", "VR is a thing.", pages, ims, video), "append": False})
    assert [c["id"] for c in ui.screen_cards()] == ["web-1", "web-2"]
    assert ui.find_card("first")[0]["id"] == "web-1"
    assert ui.find_card("2")[0]["id"] == "web-2"


def _art(url: str, chars: int, **k: Any) -> dict[str, Any]:
    return {"url": url, "title": "", "source": "", "published": "", "image": "", "error": "",
            "paragraphs": ["x" * chars] if chars else [], **k}


def test_unreadable_page_uses_another_outlet(monkeypatch) -> None:
    pages = {"https://paywall.com/a": _art("https://paywall.com/a", 120, error=""),
             "https://other.com/b": _art("https://other.com/b", 300),
             "https://good.com/c": _art("https://good.com/c", 2000, source="Good News")}
    monkeypatch.setattr(articles, "read", lambda url, timeout=8.0: dict(pages[url]))
    monkeypatch.setattr(articles, "_search", lambda title: [
        {"title": "Cricket scores today", "url": "https://bad.com/x"},
        {"title": "Nvidia shares climb on new chip", "url": "https://paywall.com/a2"},   # same outlet: skipped
        {"title": "Nvidia shares climb after new chip", "url": "https://other.com/b"},
        {"title": "Nvidia shares climb on new AI chip", "url": "https://good.com/c"}])
    art = articles.read_story("https://paywall.com/a", "Nvidia shares climb on new chip", "BBC")
    assert art["url"] == "https://good.com/c" and art["via"] == "Good News"
    assert art["original_url"] == "https://paywall.com/a" and art["title"] == "Nvidia shares climb on new chip"


def test_nothing_readable_falls_back_to_a_summary(monkeypatch) -> None:
    monkeypatch.setattr(articles, "read", lambda url, timeout=8.0: _art(url, 0, error="couldn't load the page"))
    monkeypatch.setattr(articles, "_search", lambda title: [])
    monkeypatch.setattr(articles, "_summary", lambda title, source: ["Nvidia showed a new chip on Monday. " * 4] * 4)
    art = articles.read_story("https://paywall.com/a", "Nvidia shares climb", "BBC")
    assert art["via"] == "Google Search summary" and len(art["paragraphs"]) == 4 and not art["error"]


def test_readable_page_is_kept(monkeypatch) -> None:
    monkeypatch.setattr(articles, "read", lambda url, timeout=8.0: _art(url, 1500))
    monkeypatch.setattr(articles, "_search", lambda title: (_ for _ in ()).throw(AssertionError("searched")))
    assert "via" not in articles.read_story("https://ok.com/a", "Title")
