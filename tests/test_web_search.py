"""web_search does what was asked, also when a small model fills in its arguments oddly."""

from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace
from typing import Any

import pytest

from jarvis import compat


@pytest.fixture
def ws(monkeypatch: pytest.MonkeyPatch):
    compat.activate()
    m = importlib.import_module("actions.web_search")
    m.asked = []

    def rows(kind: str) -> Any:
        def find(query: str, max_results: int = 6) -> list[dict[str, str]]:
            m.asked.append((kind, query, max_results))
            return [{"title": f"{query} story {i}", "snippet": "What happened.", "url": f"https://a.sg/{i}",
                     "source": "CNA"} for i in range(1, max_results + 1)]
        return find

    monkeypatch.setattr(m, "_ddg_news", rows("news"))
    monkeypatch.setattr(m, "_ddg_search", rows("web"))
    monkeypatch.setattr(m, "_local_first", lambda: True)
    return m


HUANG = {"query": "Jensen Huang news", "mode": "news", "items": ["5"]}


def test_a_number_in_items_is_how_many_and_the_question_is_kept(ws) -> None:
    out = ws.web_search(HUANG)
    assert ws.asked == [("news", "Jensen Huang news", 5)]
    assert "5. Jensen Huang news story 5" in out and "6." not in out and "Comparison" not in out


@pytest.mark.parametrize(("given", "mode", "items", "count"), [
    ({"query": "q", "mode": "news", "items": ["iPhone 17", "Pixel 10"]}, "news", [], 0),       # the mode wins
    ({"query": "q", "items": ["iPhone 17", "Pixel 10"]}, "compare", ["iPhone 17", "Pixel 10"], 0),
    ({"query": "q", "mode": "compare", "items": ["iPhone 17"]}, "search", [], 0),
    ({"query": "q", "mode": "compare", "items": ["5"]}, "search", [], 5),
    ({"query": "q", "mode": "compare"}, "search", [], 0),
    ({"query": "q", "items": ["iPhone 17", "iphone 17"]}, "search", [], 0),
    ({"query": "q", "items": ["5 articles"]}, "search", [], 5),
    ({"query": "q", "items": [3]}, "search", [], 3),
    ({"query": "q", "mode": "compare", "items": ["2023", "2024"]}, "compare", ["2023", "2024"], 0),
    ({"query": "q", "count": 99}, "search", [], 10),
    ({"query": "q", "count": "4", "items": ["7"]}, "search", [], 4),
    ({"query": "q", "mode": None, "items": None}, "search", [], 0),
])
def test_what_a_call_asks_for(ws, given: dict[str, Any], mode: str, items: list[str], count: int) -> None:
    wanted = ws.plan(given)
    assert (wanted["query"], wanted["mode"], wanted["items"], wanted["count"]) == ("q", mode, items, count)
    assert ws.plan(wanted) == wanted            # the live loop plans it first, the tool again


def test_a_real_comparison_keeps_what_was_asked_about(ws) -> None:
    out = ws.web_search({"query": "compare camera of iPhone 17 vs Pixel 10", "mode": "compare",
                         "items": ["iPhone 17", "Pixel 10"]})
    assert [q for _, q, _ in ws.asked] == ["iPhone 17 camera", "Pixel 10 camera"]
    assert "Comparison — CAMERA" in out and "▸ iPhone 17" in out and "▸ Pixel 10" in out


def test_a_count_reaches_every_mode(ws) -> None:
    for mode in ("search", "news", "research", "price"):
        ws.web_search({"query": "q", "mode": mode, "count": 3})
    assert [n for _, _, n in ws.asked] == [3] * 4


def test_the_model_is_told_what_items_are(ws) -> None:
    props = ws.TOOL["parameters"]["properties"]
    assert "Never a number of results" in props["items"]["description"] and props["count"]["type"] == "INTEGER"


def test_the_cards_follow_the_same_question_and_a_repeat_is_not_searched_again(ws, monkeypatch) -> None:
    import sys
    from types import ModuleType

    if "ui" not in sys.modules:
        ui_mod = ModuleType("ui")
        ui_mod.JarvisUI = object
        monkeypatch.setitem(sys.modules, "ui", ui_mod)
    import jarvis_live

    shown: list[Any] = []
    ran: list[Any] = []

    class UI:
        muted, current_file = True, ""

        def search_started(self, mode: str, query: str) -> None:
            shown.append(("started", mode, query))

        def show_search(self, mode: str, query: str, text: str) -> None:
            shown.append(("shown", mode, query, text))

        def __getattr__(self, name: str) -> Any:
            return lambda *a, **k: None

    def run(name: str, args: dict[str, Any], ctx: Any) -> str:
        ran.append(args)
        return ws.web_search(args)

    j = jarvis_live.JarvisLive.__new__(jarvis_live.JarvisLive)
    tools = SimpleNamespace(has=lambda n: True, run=run, scheduling=lambda n: "")
    plugins = SimpleNamespace(has=lambda n: False, scheduling=lambda n: "")
    j.__dict__.update(ui=UI(), _searched={}, _plugin_registry=SimpleNamespace(has=lambda n: False),

    async def ask() -> str:
        r = await j._execute_tool(SimpleNamespace(name="web_search", args=dict(HUANG), id="1"))
        return str(r.response)

    async def turn() -> tuple[str, str]:
        j._loop = asyncio.get_running_loop()
        return await ask(), await ask()

    first, second = asyncio.run(turn())
    assert shown[0] == ("started", "news", "Jensen Huang news")
    assert shown[1][:3] == ("shown", "news", "Jensen Huang news") and "Jensen Huang news story 5" in shown[1][3]
    assert "Jensen Huang news story 5" in first and "Jensen Huang news story 5" in second
    assert "already ran this search" in second and "already ran" not in first
    assert len(ran) == 1 and len(shown) == 2
