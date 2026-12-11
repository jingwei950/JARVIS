"""Every tool and plugin, called the sloppy ways small local models call them.

For each parameter of each real declaration (main.py's inline tools, every
action, every plugin) the call is made with the name and value mangled the way
gemma4 does it on the PC, and providers/args_fix.py must turn it back into
exactly what the declaration asks for."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from jarvis import compat

ROOT = Path(__file__).resolve().parent.parent / "lviii"


def _declarations() -> list[dict]:
    compat.activate()
    from core.action_loader import discover_actions
    from core.plugin_loader import discover_plugins

    decls: list[dict] = []
    tree = ast.parse((ROOT / "jarvis_live.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", "") == "TOOL_DECLARATIONS" for t in node.targets):
            decls.extend(ast.literal_eval(node.value))
            break
    decls.extend(discover_actions(ROOT / "actions", logger=lambda m: None).get_tool_declarations())
    core = {d["name"] for d in decls if isinstance(d, dict)}
    plugins = discover_plugins(ROOT / "plugins", core, logger=lambda m: None)
    decls.extend(plugins.get_tool_declarations())
    return [d for d in decls if isinstance(d, dict)]


DECLS = _declarations()


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(w.title() for w in rest)


def _cases():
    for d in DECLS:
        props = (d.get("parameters") or {}).get("properties") or {}
        for p, spec in props.items():
            t = str(spec.get("type") or "").lower()
            enum = spec.get("enum")
            if t == "boolean":
                good, sloppy = True, "true"
            elif t == "integer":
                good, sloppy = 5, "5"
            elif t == "number":
                good, sloppy = 2.5, "2.5"
            elif t == "string" and enum:
                good = enum[-1]
                sloppy = good.upper() if good.upper() != good else good.title()
            elif t == "string":
                good, sloppy = "kitchen", "kitchen"
            elif t == "array":
                good, sloppy = ["kitchen"], "kitchen"
            else:
                continue
            key = _camel(p) if "_" in p else p.upper()
            yield pytest.param(d, p, key, sloppy, good, id=f"{d['name']}.{p}")


def test_every_tool_was_found() -> None:
    names = {d["name"] for d in DECLS}
    assert len(DECLS) >= 30, len(DECLS)
    for must in ("open_app", "web_search", "news_widget", "chu_lai", "reminder", "routines"):
        assert must in names, must


@pytest.mark.parametrize("decl,param,key,sloppy,good", list(_cases()))
def test_a_sloppy_call_is_put_right(decl, param, key, sloppy, good) -> None:
    from providers.args_fix import fix_args

    args, _ = fix_args(decl, {key: sloppy})
    assert args == {param: good}


def test_a_correct_call_is_left_exactly_alone() -> None:
    from providers.args_fix import fix_args

    for d in DECLS:
        props = (d.get("parameters") or {}).get("properties") or {}
        args = {}
        for p, spec in props.items():
            t = str(spec.get("type") or "").lower()
            args[p] = {"boolean": False, "integer": 3, "number": 1.5, "array": ["x"]}.get(
                t, (spec.get("enum") or ["text"])[0])
        fixed, notes = fix_args(d, args)
        assert fixed == args and notes == [], d["name"]


def test_seen_on_the_pc() -> None:
    from providers.args_fix import fix_args

    by = {d["name"]: d for d in DECLS}
    assert fix_args(by["news_widget"], {"id": "3"})[0] == {"which": "3"}
    assert fix_args(by["chu_lai"], {"kind": "light", "brightness": "50%"})[0] == {
        "kind": "light", "brightness": 50}
    assert fix_args(by["chu_lai"], {"kind": "fan", "power": "off"})[0] == {
        "kind": "fan", "power": False}
