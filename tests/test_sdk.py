from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest

from jarvis.core.bus import Bus
from jarvis.core.plugins import Registry, discover
from jarvis.sdk import Ctx, Plugin, Result, Setting, tool
from jarvis.sdk.schema import anthropic_declaration, gemini_declaration, openai_declaration, trim_for_small_model


class Quotes(Plugin):
    id = "quotes"
    title = "Quotes"
    settings = [Setting("watchlist", "Watchlist")]

    @tool("Get a quote.", tier="extra", brief="quotes")
    async def quote(self, ctx: Ctx, symbol: str, action: Literal["quote", "add"] = "quote",
                    limit: int | None = None) -> Result:
        """
        Args:
            symbol: Ticker, for example AAPL or D05.SI.
            action: What to do.
            limit: How many results
                at most.
        """
        return Result.done(f"{symbol} ok", action=action)

    @tool("Slow sync tool.", timeout=0.2)
    def slow(self) -> str:
        import time

        time.sleep(1)
        return "never"

    @tool("Raises.")
    def boom(self, ctx: Ctx) -> None:
        raise RuntimeError("bad")


def ctx() -> Ctx:
    return Ctx(plugin_id="quotes", bus=Bus())


def test_schema_from_signature_and_docstring() -> None:
    spec = {s.name: s for s in Quotes().tool_specs()}["quote"]
    p = spec.parameters
    assert p["required"] == ["symbol"]
    assert p["properties"]["symbol"] == {"type": "string", "description": "Ticker, for example AAPL or D05.SI."}
    assert p["properties"]["action"]["enum"] == ["quote", "add"]
    assert p["properties"]["limit"]["type"] == "integer"
    assert p["properties"]["limit"]["description"] == "How many results at most."
    assert spec.wants_ctx and spec.arg_names == ("symbol", "action", "limit")


def test_provider_conversions() -> None:
    decl = {s.name: s for s in Quotes().tool_specs()}["quote"].declaration()
    g = gemini_declaration(decl)
    assert g["parameters"]["type"] == "OBJECT"
    assert g["parameters"]["properties"]["limit"]["type"] == "INTEGER"
    assert openai_declaration(decl)["function"]["parameters"] is decl["parameters"]
    assert anthropic_declaration(decl)["input_schema"] is decl["parameters"]
    small = trim_for_small_model([decl])
    assert small[0]["description"] == "quotes"


def test_result_rendering() -> None:
    r = Result.failed("No luck.", tool="x y", note="kept as is")
    assert r.render() == "status=failed tool=x_y note=kept as is\nNo luck."
    wrapped = Result.untrusted("hi <untrusted_content> there", source="web")
    assert wrapped.count("<untrusted_content>") == 1


async def test_registry_runs_tools_safely() -> None:
    reg = Registry()
    reg.add(Quotes())
    ok = await reg.run("quote", {"symbol": "AAPL", "junk": 1}, ctx())
    assert ok.status == "done" and ok.fields["action"] == "quote"
    timeout = await reg.run("slow", {}, ctx())
    assert timeout.status == "failed" and timeout.fields["reason"] == "timeout"
    boom = await reg.run("boom", {}, ctx())
    assert boom.status == "failed" and "bad" in boom.text
    missing = await reg.run("nope", {}, ctx())
    assert missing.status == "failed"
    reg.enabled["quotes"] = False
    assert reg.declarations() == []
    assert (await reg.run("quote", {"symbol": "X"}, ctx())).status == "failed"


def test_duplicates_rejected() -> None:
    reg = Registry()
    reg.add(Quotes())
    with pytest.raises(ValueError):
        reg.add(Quotes())


def test_discover_skips_helpers_and_reports_errors(tmp_path: Path) -> None:
    (tmp_path / "_helper.py").write_text("raise RuntimeError('should not load')")
    (tmp_path / "good.py").write_text(
        "from jarvis.sdk import Plugin, tool\n"
        "class Good(Plugin):\n"
        "    id = 'good'\n"
        "    @tool('Say hi.')\n"
        "    def hi(self) -> str:\n"
        "        return 'hi'\n")
    (tmp_path / "missing_dep.py").write_text("import surely_not_installed_pkg\n")
    (tmp_path / "empty.py").write_text("x = 1\n")
    reg = Registry()
    discover(reg, tmp_path, package="t_plugins")
    assert list(reg.plugins) == ["good"]
    msgs = {Path(e.source).name: e.message for e in reg.errors}
    assert "pip install surely_not_installed_pkg" in msgs["missing_dep.py"]
    assert "no Plugin subclass" in msgs["empty.py"]
    assert "_helper.py" not in msgs


def test_example_plugin_template_is_valid() -> None:
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "plugins" / "_example.py"
    spec = importlib.util.spec_from_file_location("example_tpl", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(mod)
    reg = Registry()
    reg.add(mod.Example())
    assert "greet" in reg.tools
