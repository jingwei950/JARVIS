"""Which tools a local model gets, and that JARVIS claims no others."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from test_local_engines import card, fake, providers, unused_port  # noqa: F401  - fixtures

from jarvis import compat
from jarvis.engines import local, magnitude, route

ROOT = Path(__file__).resolve().parent.parent / "lviii"
QWEN = {"context": 65_536, "params": 35 * 10**9}
MISTRAL = {"context": 32_768, "params": 24 * 10**9}
GEMMA = {"context": 65_536, "params": 12 * 10**9}


class _UI:
    muted, current_file = True, ""

    def __getattr__(self, name: str) -> Any:
        return lambda *a, **k: None


@pytest.fixture
def talk(monkeypatch: pytest.MonkeyPatch, providers):  # noqa: F811
    """JARVIS's own prompt and tool list for a model of Magnitude's, with a made-up Chu Lai."""
    if "ui" not in sys.modules:
        ui = ModuleType("ui")
        ui.JarvisUI = object    # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "ui", ui)
    import jarvis_live
    from actions import ask_hermes
    from core import plugin_loader
    from core.action_loader import discover_actions
    from providers.llm_openai import OpenAICompatLLM

    monkeypatch.setattr(route, "facts", {})
    monkeypatch.setattr(route, "moved", {})
    monkeypatch.setattr(plugin_loader, "get_plugin_enabled", lambda name: True)
    actions = discover_actions(ROOT / "actions", logger=lambda m: None)
    core = {d["name"] for d in jarvis_live.TOOL_DECLARATIONS + actions.get_tool_declarations()}
    plugins = plugin_loader.discover_plugins(ROOT / "plugins", core, logger=lambda m: None)
    hermes = {"name": "ask_hermes", "tier": "core", "description": "Hands a long job to Hermes. " * 25,
              "brief": "Hands a long job to Hermes.", "parameters": {"type": "OBJECT", "properties": {}}}
    offered = actions.get_tool_declarations()
    if ask_hermes.TOOL is None:         # only offered on Windows
        monkeypatch.setattr(actions, "get_tool_declarations", lambda: [*offered, hermes])

    changes: list[tuple[str, dict[str, Any]]] = []
    chu_lai = plugins._plugins["chu_lai"].run.__globals__       # the loader has its own copy of the module
    monkeypatch.setitem(chu_lai, "_settings", lambda: ("http://home.invalid", "key"))
    monkeypatch.setitem(chu_lai, "_call", lambda action, base, key, p, player=None:
                        changes.append((action, dict(p))) or "Fan in My Room: Off.")

    def config(model: str, fact: dict[str, int] | None = None, **chosen: str) -> SimpleNamespace:
        if fact:
            route.facts[model] = fact
        llm = OpenAICompatLLM({"base_url": magnitude.BASE_URL, "model": model, "vision": True, **chosen})
        llm.fit_tools()
        j = jarvis_live.JarvisLive.__new__(jarvis_live.JarvisLive)
        j.__dict__.update(ui=_UI(), _searched={}, _action_registry=actions, _plugin_registry=plugins,
                          _engine_caps=dict(llm.caps), _resume_handle=None, _enhanced_live=False, _tuned_live=False)
        cfg = j._build_config()
        declared = [t for g in cfg.tools for t in g.function_declarations]
        return SimpleNamespace(cfg=cfg, jarvis=j, llm=llm, prompt=cfg.system_instruction,
                               names=[t.name for t in declared], tools=declared)

    return SimpleNamespace(config=config, changes=changes, plugins=plugins)


@pytest.mark.parametrize(("model", "fact", "limits"), [
    ("qwen4", QWEN, (None, 145_608)),
    ("mistral", MISTRAL, (None, 47_304)),
    ("gemma", GEMMA, (20, 16_000)),
    ("hf:Qwen/Qwen4-35B-A3B:Q4", None, (None, 47_304)),     # before Magnitude has answered
    ("hf:google/gemma-4-12b-it:Q4", None, (20, 16_000)),
    ("mystery-a3b", None, (20, 16_000)),
    ("qwen4", {"context": 16_384, "params": 35 * 10**9}, (None, 8_000)),    # leaves the conversation its room
])
def test_the_budget_follows_the_model_and_its_context(monkeypatch, model, fact, limits) -> None:
    monkeypatch.setattr(route, "facts", {model: fact} if fact else {})
    monkeypatch.setattr(route, "moved", {})
    assert route.tool_limits(model) == limits


@pytest.mark.parametrize("fact", [QWEN, MISTRAL])
def test_a_bigger_model_gets_every_tool(talk, fact, capsys) -> None:
    from providers import schema

    got = talk.config("m", fact)
    assert len(got.names) >= 39 and {"chu_lai", "ask_hermes", "web_search"} <= set(got.names)
    assert "has no room for them" not in got.prompt
    line = next(x for x in capsys.readouterr().out.splitlines() if "tools declared" in x)
    assert line.endswith("Left out: none")
    # Read by providers that count characters: the short descriptions are the ones sent.
    assert schema.payload_size(got.tools) < 47_304


def test_a_small_model_gets_the_useful_ones_and_the_rest_is_named(talk, capsys) -> None:
    from providers import schema

    got = talk.config("gemma", GEMMA)
    assert {"chu_lai", "web_search", "open_app", "reminder", "weather_report", "ask_hermes"} <= set(got.names)
    assert "flight_finder" not in got.names and len(set(got.names) - schema.CONTROL_TOOLS) <= 20
    line = next(x for x in capsys.readouterr().out.splitlines() if "tools declared" in x)
    assert "flight_finder" in line.split("Left out: ")[1]


def test_the_prompt_claims_only_what_can_be_called(talk) -> None:
    got = talk.config("gemma", GEMMA)
    can, cannot = got.prompt.split("[WHAT YOU CANNOT DO]")
    claimed = {x[2:].split(":")[0] for x in can.split("[WHAT YOU CAN DO]")[1].splitlines() if x.startswith("- ")}
    assert claimed == set(got.names)
    assert "  flight finder: " in cannot and "isn't available to this model" in cannot
    assert "Do not search the web instead" in cannot


def test_a_plugin_that_was_left_out_adds_no_notes_either(talk, monkeypatch) -> None:
    vault = talk.plugins._plugins["obsidian_vault"]
    monkeypatch.setattr(vault, "context", lambda: "VAULT NOTES: use obsidian_vault")
    assert "VAULT NOTES" in talk.config("qwen4", QWEN).prompt
    small = talk.config("gemma", GEMMA)
    assert "obsidian_vault" not in small.names and "VAULT NOTES" not in small.prompt


def test_home_control_is_kept_by_the_tightest_budget(talk) -> None:
    assert "chu_lai" in talk.config("m", max_tools="1", max_tool_chars="100").names


def test_a_plugin_that_is_off_is_not_offered(talk, monkeypatch) -> None:
    from core import plugin_loader

    monkeypatch.setattr(plugin_loader, "get_plugin_enabled", lambda name: name != "chu_lai")
    got = talk.config("qwen4", QWEN)
    assert "chu_lai" not in got.names and "chu_lai" not in got.prompt


def test_a_limit_the_user_chose_wins(talk) -> None:
    from providers.schema import CONTROL_TOOLS

    assert len(set(talk.config("qwen4", QWEN, max_tools="5").names) - CONTROL_TOOLS) == 5


def test_the_tools_are_the_same_in_every_turn_and_session(talk) -> None:
    import json

    from providers.engine_pipeline import PipelineEngine

    def block() -> str:
        got = talk.config("gemma", GEMMA)
        return json.dumps(PipelineEngine(got.llm, config=got.cfg)._tools)

    assert block() == block()


@pytest.mark.parametrize("fact", [QWEN, GEMMA])
def test_turn_off_the_fan_reaches_chu_lai(talk, fact) -> None:
    """The model is a script that picks home control when it is offered, and a web search when it isn't."""
    from providers.base import FunctionCall
    from providers.engine_pipeline import PipelineEngine

    got = talk.config("m", fact)
    sent: list[list[str]] = []

    class Model:
        caps = got.llm.caps

        async def chat(self, messages: Any, tools: Any = None, **kw: Any) -> Any:
            names = [t["function"]["name"] for t in tools or []]
            sent.append(names)
            if messages[-1]["role"] == "tool":
                yield {"text": "The fan is off, sir."}
            elif "chu_lai" in names:
                yield {"tool_calls": [FunctionCall(id="1", name="chu_lai", args={
                    "action": "change", "kind": "fan", "power": False})]}
            else:
                yield {"tool_calls": [FunctionCall(id="1", name="web_search", args={"query": "turn off the fan"})]}

    async def turn() -> list[str]:
        got.jarvis._loop = asyncio.get_running_loop()
        engine = PipelineEngine(Model(), config=got.cfg)
        await engine.send_client_content(turns={"role": "user", "parts": [{"text": "turn off the fan"}]})
        ran = []
        async for m in engine.receive():
            if m.tool_call:
                answers = [await got.jarvis._execute_tool(c) for c in m.tool_call.function_calls]
                ran += [c.name for c in m.tool_call.function_calls]
                await engine.send_tool_response(function_responses=answers)
            if m.server_content and m.server_content.turn_complete:
                break
        return ran

    assert asyncio.run(asyncio.wait_for(turn(), 20)) == ["chu_lai"]
    assert set(sent[0]) == set(got.names) and sent[0] == sent[1]
    [(action, p)] = talk.changes
    assert action == "change" and p["kind"] == "fan" and p["power"] is False


# --- the saved limits -------------------------------------------------------------------------------


def _limits(cm: Any) -> tuple[Any, Any]:
    saved = cm.get_provider_config(local.SERVICE)
    return saved.get("max_tools"), saved.get("max_tool_chars")


@pytest.mark.parametrize(("saved", "kept"), [
    (("20", "16000"), ("", "")), (("20", "9000"), ("20", "9000")), (("12", ""), ("12", ""))])
def test_only_the_limits_jarvis_wrote_itself_are_dropped(card, providers, saved, kept) -> None:  # noqa: F811
    providers.save_providers(mode="pipeline", creds={local.SERVICE: {
        "base_url": magnitude.BASE_URL, "model": "quick", "max_tools": saved[0], "max_tool_chars": saved[1]}})
    card.wire("clever")
    assert _limits(providers) == kept
    # Whoever types that pair afterwards means it.
    providers.save_providers(creds={local.SERVICE: {"max_tools": "20", "max_tool_chars": "16000"}})
    card.wire("quick")
    assert _limits(providers) == ("20", "16000")


def test_the_size_and_context_come_from_magnitude_and_are_saved(card, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(route, "facts", {})
    row = magnitude.row({"modelId": "q", "explore": {"parameterization": {"totalParameters": 35 * 10**9}},
                         "servingState": {"assessment": {"_tag": "Fits", "served": {"contextLength": 65_536}}}})
    card.engines._learn_facts([row, None])
    assert route.facts == {"q": QWEN} == card.engines.conf["facts"]


compat.activate()
