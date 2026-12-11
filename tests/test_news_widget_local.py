"""news_widget and web_search when a small local model (gemma4 via Ollama) picks the tool."""

from __future__ import annotations

import importlib

from jarvis import compat


def _mod(name: str):
    compat.activate()
    return importlib.import_module(name)


def test_which_accepts_the_names_small_models_use() -> None:
    nw = _mod("actions.news_widget")
    # Seen from gemma4:12b on the PC: news_widget {'id': '3'} for "expand the third widget".
    assert nw.which_of({"id": "3"}) == "3"
    assert nw.which_of({"index": 2}) == "2"
    assert nw.which_of({"which": "second", "id": "5"}) == "second"
    assert nw.which_of({}) == ""


def test_briefs_send_expand_to_news_widget_not_web_search() -> None:
    nw = _mod("actions.news_widget").TOOL
    ws = _mod("actions.web_search").TOOL
    assert "expand" in nw["brief"] and "web" in nw["brief"].lower()
    assert "news_widget" in ws["brief"]
    assert "news_widget" in ws["description"]
