"""
Tool arguments from small local models, put into the shape the tool declared.

WHY
    Gemini follows a tool's schema. A 12B model on Ollama mostly does, and the
    rest of the time sends the same intent in a slightly different shape:
    `appName` for `app_name`, `"true"` for true, `"50%"` for 50, `"Search"` for
    the enum value `search`, `{'id': '3'}` for `{'which': '3'}`. Each of those
    reached a tool that then did nothing, or the wrong thing, while the model
    said it had done it.

    This runs only in the pipeline engine (local and other chat models), on
    every tool call, against the very declaration the model was given. Gemini
    Live never goes through it.

WHAT IT CHANGES, AND WHAT IT LEAVES
    * A key that is not a parameter, renamed to the parameter it plainly means:
      same letters ignoring case and _ - spaces (appName -> app_name), a known
      synonym (id/index/number -> which), or a very close spelling (color ->
      colour). Never onto a parameter the model already gave.
    * Values coerced to the declared type: booleans from "true"/"on"/"yes",
      numbers from "50%", "24°C", "3"; strings from numbers; enum values matched
      ignoring case, spaces and dashes; a lone string for an array becomes a list.
    * null values dropped, so a tool's own default applies.
    Anything it cannot place is passed through untouched: the tool may still
    know what to do with it, and dropping it would hide a mistake.
"""

from __future__ import annotations

import difflib
import re
from typing import Any

# Names models use for "which one" and for free text, by the parameter they mean.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "which": ("id", "index", "number", "n", "item", "widget", "card", "position"),
    "query": ("q", "search", "search_query", "term", "text", "topic"),
    "app_name": ("app", "application", "name", "program"),
    "action": ("command", "operation", "op", "verb", "intent"),
    "message": ("msg", "text", "body", "content"),
    "url": ("link", "address", "website", "site"),
    "path": ("file", "file_path", "filepath", "filename", "folder"),
}
_TRUE = {"true", "yes", "on", "1", "y", "enable", "enabled"}
_FALSE = {"false", "no", "off", "0", "n", "disable", "disabled", "none"}


def _squash(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _props(decl: Any) -> dict:
    params = (decl.get("parameters") if isinstance(decl, dict)
              else getattr(decl, "parameters", None)) or {}
    if not isinstance(params, dict):
        return {}
    props = params.get("properties") or {}
    return props if isinstance(props, dict) else {}


def _type_of(spec: dict) -> str:
    return str((spec or {}).get("type") or "").lower()


def _number(value: Any, integer: bool) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return int(value) if integer and float(value).is_integer() else value
    m = re.search(r"-?\d+(?:\.\d+)?", str(value))
    if not m or len(re.sub(r"[\d.\s%°a-zA-Z-]", "", str(value))) > 2:
        return value
    n = float(m.group(0))
    if integer and n.is_integer():
        return int(n)
    return n


def _value(spec: dict, value: Any) -> Any:
    kind = _type_of(spec)
    enum = spec.get("enum") if isinstance(spec, dict) else None
    if kind == "boolean" and isinstance(value, str):
        t = value.strip().lower()
        return True if t in _TRUE else False if t in _FALSE else value
    if kind in ("integer", "number"):
        return _number(value, kind == "integer")
    if kind == "string":
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, (int, float)):
            value = str(int(value)) if float(value).is_integer() else str(value)
        if enum and isinstance(value, str) and value not in enum:
            squashed = {_squash(e): e for e in enum}
            return squashed.get(_squash(value), value)
        return value
    if kind == "array" and isinstance(value, str):
        parts = [p.strip() for p in value.split(",")] if "," in value else [value]
        return [p for p in parts if p]
    return value


def _target(key: str, props: dict, given: dict) -> str | None:
    """The parameter an unknown key means, or None."""
    free = [p for p in props if p not in given]
    if not free:
        return None
    sq = _squash(key)
    for p in free:
        if _squash(p) == sq:
            return p
    for p in free:
        if key.lower() in _SYNONYMS.get(p, ()):
            return p
    close = difflib.get_close_matches(key.lower(), [p.lower() for p in free], n=1, cutoff=0.8)
    if close:
        return next(p for p in free if p.lower() == close[0])
    return None


def fix_args(decl: Any, args: dict | None) -> tuple[dict, list[str]]:
    """(arguments in the declared shape, what was changed, for the log)."""
    props = _props(decl)
    args = dict(args or {})
    if not props:
        return args, []
    notes: list[str] = []
    out: dict[str, Any] = {}
    unknown: list[str] = []
    for k, v in args.items():
        if v is None:
            notes.append(f"dropped {k}=null")
            continue
        if k in props:
            out[k] = v
        else:
            unknown.append(k)
    for k in unknown:
        t = _target(k, props, out)
        if t:
            out[t] = args[k]
            notes.append(f"{k} -> {t}")
        else:
            out[k] = args[k]
    for k, v in list(out.items()):
        spec = props.get(k)
        if isinstance(spec, dict):
            fixed = _value(spec, v)
            if fixed != v or type(fixed) is not type(v):
                out[k] = fixed
                notes.append(f"{k}: {v!r} -> {fixed!r}")
    return out, notes
