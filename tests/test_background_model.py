"""Background jobs (side calls, task brain, web search) follow the per-machine ENGINE setting:
Gemini as before by default, or a local model (Ollama + Gemma 4) only / first."""

from __future__ import annotations

import importlib
import json

import pytest

from jarvis import compat


@pytest.fixture
def g(monkeypatch: pytest.MonkeyPatch):
    compat.activate()
    gemini = importlib.import_module("core.gemini")
    monkeypatch.setattr(gemini, "_cooldown", {})
    monkeypatch.setattr(gemini, "_gone", set())
    monkeypatch.setattr(gemini, "api_key", lambda refresh=False: "k")
    asked: list[str] = []

    def live(contents, config, timeout_ms, key):
        asked.append(gemini.LIVE)
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    def provider(model, contents, config, timeout_ms):
        asked.append(model)
        return gemini._Reply("local answer")

    class Models:
        def generate_content(self, model, contents, config=None):
            asked.append(model)
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

    class Client:
        models = Models()

    monkeypatch.setattr(gemini, "_live_call", live)
    monkeypatch.setattr(gemini, "_provider_call", provider)
    monkeypatch.setattr(gemini, "client", lambda timeout_ms=0, key="": Client())
    monkeypatch.setattr(gemini, "_provider_sees", lambda pid: False)
    gemini.asked = asked
    return gemini


def setting(g, monkeypatch, pid: str, policy: str) -> None:
    monkeypatch.setattr(g, "_provider_settings", lambda: (pid, policy))


OLLAMA = "openai_compat@ollama"


def test_default_is_the_gemini_ladder_unchanged(g, monkeypatch) -> None:
    setting(g, monkeypatch, "", g.GEMINI_FIRST)
    assert g.background_policy() == "gemini" and g.gemini_for_background() and not g.local_first()
    assert g.call("hi", tier=g.FAST) is None
    assert g.asked == list(g._LADDERS[g.FAST])
    assert len(g.asked) <= 4  # a short ladder: few failed requests when the quota is spent


def test_local_only_never_touches_gemini(g, monkeypatch) -> None:
    setting(g, monkeypatch, OLLAMA, g.LOCAL_ONLY)
    assert g.text("summarise this", tier=g.SMART) == "local answer"
    assert g.asked == ["prov:" + OLLAMA]
    assert not g.gemini_for_background() and g.local_first()


def test_local_first_falls_back_to_rest_but_not_live(g, monkeypatch) -> None:
    setting(g, monkeypatch, OLLAMA, g.LOCAL_FIRST)

    def down(model, contents, config, timeout_ms):
        g.asked.append(model)
        raise RuntimeError("connection refused")

    monkeypatch.setattr(g, "_provider_call", down)
    assert g.call("hi", tier=g.SMART) is None
    assert g.asked[0] == "prov:" + OLLAMA and g.LIVE not in g.asked
    assert g.asked[1:] == [m for m in g._LADDERS[g.SMART] if m != g.LIVE]


def test_gemini_first_keeps_the_old_order(g, monkeypatch) -> None:
    setting(g, monkeypatch, OLLAMA, g.GEMINI_FIRST)
    assert g.text("hi", tier=g.FAST) == "local answer"
    assert g.asked == [*g._LADDERS[g.FAST], "prov:" + OLLAMA]


def test_a_picture_the_local_model_cannot_see_goes_to_gemini(g, monkeypatch) -> None:
    setting(g, monkeypatch, OLLAMA, g.LOCAL_ONLY)
    pic = {"inline_data": {"mime_type": "image/jpeg", "data": "eA=="}}
    g.call([pic, "what is this"], tier=g.SMART)
    assert "prov:" + OLLAMA not in g.asked and g.asked[0] == g.LIVE
    g.asked.clear()
    monkeypatch.setattr(g, "_provider_sees", lambda pid: True)
    assert g.text([pic, "what is this"], tier=g.SMART) == "local answer"


def test_task_brain_follows_local_only(g, monkeypatch) -> None:
    brain = importlib.import_module("core.tasks.brain")
    setting(g, monkeypatch, OLLAMA, g.LOCAL_ONLY)
    used: list[str] = []
    monkeypatch.setattr(brain, "_ask_provider", lambda m, *a: used.append(m) or {"text": "ok", "calls": []})
    monkeypatch.setattr(brain, "_ask_gemini", lambda m, *a: used.append(m) or {"text": "g", "calls": []})
    assert brain.ask("sys", [{"role": "user", "text": "hi"}], None)["text"] == "ok"
    assert used == ["prov:" + OLLAMA]


def test_web_search_uses_duckduckgo_when_local(g, monkeypatch) -> None:
    ws = importlib.import_module("actions.web_search")
    setting(g, monkeypatch, OLLAMA, g.LOCAL_ONLY)
    monkeypatch.setattr(ws, "_ddg_search", lambda q, max_results=6: [{"title": "T", "snippet": "S", "url": "u"}])
    out = ws._search("weather")
    assert "T" in out and "S" in out and g.asked == []
    # Nothing on DuckDuckGo and Gemini not allowed: an honest empty answer, no grounded call.
    monkeypatch.setattr(ws, "_ddg_search", lambda q, max_results=6: [])
    assert ws._search("weather").startswith("No results") and g.asked == []
    # explain() writes the paragraphs on the local model from the search results.
    monkeypatch.setattr(ws, "_ddg_search", lambda q, max_results=6: [{"title": "T", "snippet": "S", "url": "u"}])
    assert ws.explain("Explain it", "story") == "local answer"


def test_settings_default_to_gemini_and_read_old_configs(tmp_path, monkeypatch) -> None:
    compat.activate()
    cm = importlib.import_module("memory.config_manager")
    data: dict = {}
    monkeypatch.setattr(cm, "load_api_keys", lambda: data)
    assert cm.get_sidecar_provider() == ""                       # Gemini only, as before
    data["providers"] = {"sidecar": "x", "sidecar_first": True}  # written by the old panel
    assert cm.get_sidecar_policy() == cm.SIDECAR_LOCAL_FIRST
    data["providers"] = {"sidecar": "x"}
    assert cm.get_sidecar_policy() == cm.SIDECAR_GEMINI_FIRST
    data["providers"] = {"sidecar": OLLAMA, "sidecar_policy": "local"}
    assert cm.get_sidecar_policy() == cm.SIDECAR_LOCAL_ONLY and cm.get_sidecar_first()
    cfg = cm.get_provider_config(OLLAMA)
    assert cfg["model"] == "gemma4" and cfg["base_url"].endswith("11434/v1") and cfg["vision"] == "1"
    data["providers"]["creds"] = {OLLAMA: {"model": "gemma4:26b"}}
    assert "vision" not in cm.get_provider_config(OLLAMA)        # TEST measures a typed model
    json.dumps(data)


def test_search_works_without_the_ddgs_package(monkeypatch) -> None:
    """The Windows run had neither ddgs nor duckduckgo_search: news must still reach Google News,
    and a web search DuckDuckGo's HTML page, instead of an ImportError ending in 'No news found'."""
    import builtins
    import io

    compat.activate()
    ws = importlib.import_module("actions.web_search")
    real_import = builtins.__import__

    def no_ddg(name, *a, **k):
        if name in ("ddgs", "duckduckgo_search"):
            raise ImportError(name)
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_ddg)
    assert ws._get_ddgs() is None
    monkeypatch.setattr(ws, "_google_news", lambda q, max_results=8: [{"title": "Huang at the Senate", "url": "u"}])
    assert ws._ddg_news("Jensen Huang")[0]["title"] == "Huang at the Senate"

    page = ('<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fnvidia.com%2Fa&amp;rut=x">'
            'Nvidia <b>CEO</b></a> <a class="result__snippet" href="x">Jensen &amp; co.</a>')

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=0: Resp(page.encode()))
    assert ws._ddg_search("Jensen Huang") == [{"title": "Nvidia CEO", "snippet": "Jensen & co.",
                                                "url": "https://nvidia.com/a"}]
