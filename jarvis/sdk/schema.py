"""Tool schemas.

Parameters are read from a tool's signature and docstring into plain JSON Schema. The
converters at the bottom turn that one schema into what each provider expects, so a
plugin never writes provider-specific JSON.
"""

from __future__ import annotations

import enum
import inspect
import re
import types
import typing
from collections.abc import Callable
from typing import Any, Literal, Union, get_args, get_origin

_ARGS_HEADER = re.compile(r"^\s*(Args|Arguments|Parameters):\s*$")
_ARG_LINE = re.compile(r"^\s{2,}(\w+)\s*(?:\([^)]*\))?:\s*(.*)$")


def _doc_args(fn: Callable[..., Any]) -> dict[str, str]:
    doc = inspect.getdoc(fn) or ""
    out: dict[str, str] = {}
    in_args, current = False, None
    for line in doc.splitlines():
        if _ARGS_HEADER.match(line):
            in_args = True
            continue
        if not in_args:
            continue
        if line.strip() == "":
            current = None
            continue
        if not line.startswith(" "):
            break
        m = _ARG_LINE.match(line)
        if m:
            current = m.group(1)
            out[current] = m.group(2).strip()
        elif current:
            out[current] += " " + line.strip()
    return out


def _type_schema(tp: Any) -> tuple[dict[str, Any], bool]:
    """Return (schema, optional) for a Python annotation."""
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        args = [a for a in get_args(tp) if a is not type(None)]
        optional = len(args) < len(get_args(tp))
        if len(args) == 1:
            schema, _ = _type_schema(args[0])
            return schema, optional
        return {"anyOf": [_type_schema(a)[0] for a in args]}, optional
    if origin is Literal:
        values = list(get_args(tp))
        base = _type_schema(type(values[0]))[0]
        return {**base, "enum": values}, False
    if origin in (list, tuple, set, typing.Sequence) or tp in (list, tuple, set):
        inner = get_args(tp)
        item = _type_schema(inner[0])[0] if inner else {"type": "string"}
        return {"type": "array", "items": item}, False
    if origin is dict or tp is dict:
        return {"type": "object"}, False
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return {"type": "string", "enum": [e.value for e in tp]}, False
    if tp is bool:
        return {"type": "boolean"}, False
    if tp is int:
        return {"type": "integer"}, False
    if tp is float:
        return {"type": "number"}, False
    if tp is str or tp is inspect.Parameter.empty or tp is Any:
        return {"type": "string"}, False
    raise TypeError(f"unsupported parameter type: {tp!r}")


def params_schema(fn: Callable[..., Any]) -> tuple[dict[str, Any], tuple[str, ...], bool]:
    """Build the JSON Schema for a tool function.

    Returns (schema, argument names, whether the function takes ``ctx``).
    """
    sig = inspect.signature(fn)
    hints = typing.get_type_hints(fn)
    docs = _doc_args(fn)
    props: dict[str, Any] = {}
    required: list[str] = []
    names: list[str] = []
    wants_ctx = False
    for pname, param in sig.parameters.items():
        if pname == "self":
            continue
        if pname == "ctx":
            wants_ctx = True
            continue
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        schema, optional = _type_schema(hints.get(pname, str))
        if pname in docs:
            schema = {**schema, "description": docs[pname]}
        props[pname] = schema
        names.append(pname)
        if param.default is inspect.Parameter.empty and not optional:
            required.append(pname)
    out: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        out["required"] = required
    return out, tuple(names), wants_ctx


# --- provider converters -------------------------------------------------------------

def to_gemini(schema: dict[str, Any]) -> dict[str, Any]:
    """Gemini wants upper-case type names and no anyOf at the top of a property."""
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.upper()
        elif k == "properties":
            out[k] = {name: to_gemini(p) for name, p in v.items()}
        elif k == "items":
            out[k] = to_gemini(v)
        elif k == "anyOf":
            # Gemini's function schema has no union; fall back to the first branch.
            first = to_gemini(v[0])
            out.update({kk: vv for kk, vv in first.items() if kk not in out})
        elif k == "enum":
            out[k] = [str(x) for x in v]
        else:
            out[k] = v
    return out


def gemini_declaration(decl: dict[str, Any]) -> dict[str, Any]:
    out = {"name": decl["name"], "description": decl["description"],
           "parameters": to_gemini(decl["parameters"])}
    if not decl.get("blocking", True):
        out["behavior"] = "NON_BLOCKING"
    return out


def openai_declaration(decl: dict[str, Any]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": decl["name"], "description": decl["description"],
                                             "parameters": decl["parameters"]}}


def anthropic_declaration(decl: dict[str, Any]) -> dict[str, Any]:
    return {"name": decl["name"], "description": decl["description"], "input_schema": decl["parameters"]}


def trim_for_small_model(decls: list[dict[str, Any]], budget: int = 24) -> list[dict[str, Any]]:
    """Keep every core tool, then extras, and use the short ``brief`` descriptions."""
    core = [d for d in decls if d.get("tier", "core") == "core"]
    extra = [d for d in decls if d.get("tier") == "extra"]
    keep = (core + extra)[:budget]
    return [{**d, "description": d.get("brief") or d["description"]} for d in keep]
