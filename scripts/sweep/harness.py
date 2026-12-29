"""The module sweep's child process. Never imported by the app or by pytest directly.

    python scripts/sweep/harness.py <copy of the repo> <out.json> [tool ...]

Runs inside a throwaway copy of the repo (``run.py`` makes it), so whatever a tool saves
(reminders, routines, memory, settings) lands in the copy and never in the real folder.
It builds the REAL voice loop object, ``jarvis_live.JarvisLive``, on the REAL HUD bridge
(``HudUI`` on an ``Assistant`` bus), exactly as ``LegacyEngine.run`` does, but never opens a
Live session. Then it calls ``JarvisLive._execute_tool`` once per case in ``cases.py``,
which is the same dispatch a Gemini function call goes through, and records what came
back: the result text, any traceback, the HUD events the call emitted and the side effects
it attempted (see ``guards.py``).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import io
import json
import re
import sys
import threading
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import guards  # noqa: E402

guards.install()

ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2])
ONLY = set(sys.argv[3:])
sys.path.insert(0, str(ROOT))
# A home folder inside the copy: tools that save to ~ (Desktop, Documents, projects) and
# file_controller's "only inside your home folder" rule both land in the sandbox.
HOME = ROOT / "_home"
for sub in ("Desktop", "Documents", "Downloads", "Pictures"):
    (HOME / sub).mkdir(parents=True, exist_ok=True)
import os  # noqa: E402

os.environ["HOME"] = str(HOME)
os.environ["USERPROFILE"] = str(HOME)
os.environ["JARVIS_MEMORY_SYNC"] = "off"    # never the user's shared memory or vault
os.environ["JARVIS_LOCAL_ENGINES"] = "1"    # so ask_hermes is swept on every computer
os.environ["JARVIS_ENGINES_HOME"] = str(HOME / ".jarvis")

import cases  # noqa: E402

TRACES: list[str] = []
_real_print_exc = traceback.print_exc


def _print_exc(*a: Any, **k: Any) -> None:
    TRACES.append(traceback.format_exc(limit=8)[-2000:])
    _real_print_exc(*a, **k)


traceback.print_exc = _print_exc  # type: ignore[assignment]


def _names(decls: list[Any]) -> list[str]:
    return [d.get("name") if isinstance(d, dict) else getattr(d, "name", "") for d in decls]


def build() -> tuple[Any, Any, list[dict[str, Any]]]:
    from jarvis import compat
    from jarvis.core.assistant import Assistant
    from jarvis.core.config import Settings
    from jarvis.engine import lviii as L

    compat.activate()
    guards.stub_models()
    a = Assistant(Settings(ROOT / "settings.json"))
    events: list[dict[str, Any]] = []
    a.bus.subscribe(events.append)
    ui = L.HudUI(a)
    L._install_ui_module()
    import jarvis_live

    live = jarvis_live.JarvisLive(ui)
    # What run() binds before the first session; the sweep never calls run().
    from core import confirm

    confirm.bind(show=ui.show_confirm, hide=ui.hide_confirm, log=ui.write_log)
    return jarvis_live, live, events


_PIPES = re.compile(r"^\s*([a-z_]+(?:\s*\|\s*[a-z_]+)+)")


def _actions(decl: dict[str, Any]) -> list[str]:
    """The actions a tool says it has: its `action` enum, or a leading 'a | b | c' list."""
    spec = (decl.get("parameters") or {}).get("properties", {}).get("action") or {}
    if spec.get("enum"):
        return list(spec["enum"])
    m = _PIPES.match(str(spec.get("description", "")))
    return [a.strip() for a in m.group(1).split("|")] if m else []


def coverage(inv: dict[str, Any], all_cases: list[Any]) -> dict[str, Any]:
    declared = set(inv["inline"]) | set(inv["actions"]) | set(inv["plugins"])
    tools = {c.tool for c in all_cases}
    acts = {(c.tool, str(c.args.get("action")) if isinstance(c.args, dict) else c.label) for c in all_cases}
    acts |= {(c.tool, c.label) for c in all_cases}
    missing_actions = [f"{t}.{a}" for t, al in sorted(inv["actions_of"].items()) for a in al
                       if (t, a) not in acts and (t, a) not in cases.SKIP_ACTIONS and t not in cases.SKIP]
    return {"declared": sorted(declared), "missing": sorted(declared - tools - set(cases.SKIP)),
            "stale": sorted(tools - declared), "missing_actions": missing_actions,
            "actions_total": sum(len(v) for v in inv["actions_of"].values())}


def inventory(jl: Any, live: Any) -> dict[str, Any]:
    from jarvis.core import plugins as new_plugins

    inv: dict[str, Any] = {
        "inline": _names(jl.TOOL_DECLARATIONS),
        "actions": sorted(live._action_registry.names()),
        "plugins": sorted(_names(live._plugin_registry.get_tool_declarations())),
        "broken": [],
    }
    for rec in getattr(live._action_registry, "_all_records", []) or []:
        if not getattr(rec, "valid", True) and not str(getattr(rec, "error", "")).startswith("No module-level"):
            inv["broken"].append(f"action {rec.name}: {rec.error}")
    for rec in (getattr(live._plugin_registry, "_plugins", {}) or {}).values():
        if not getattr(rec, "valid", True):
            inv["broken"].append(f"plugin {rec.name}: {getattr(rec, 'error', '')}")
    decls = live._action_registry.get_tool_declarations() + live._plugin_registry.get_tool_declarations()
    inv["actions_of"] = {d["name"]: _actions(d) for d in decls if _actions(d)}
    decl = {d["name"]: d for d in decls}
    props = decl.get("routines", {}).get("parameters", {}).get("properties", {})
    inv["routine_builtins"] = sorted(props.get("builtin", {}).get("enum", []))
    try:
        reg = new_plugins.load_all(ROOT / "plugins")
        inv["new_plugins"] = sorted(reg.tools)
        inv["broken"] += [f"new plugin {e.source}: {e.message}" for e in getattr(reg, "errors", [])]
    except Exception as e:  # noqa: BLE001
        inv["broken"].append(f"new plugin registry: {e}")
    return inv


LOOP = asyncio.new_event_loop()
threading.Thread(target=LOOP.run_forever, name="sweep-loop", daemon=True).start()


def _one(live: Any, name: str, args: dict[str, Any], timeout: float) -> str:
    """One function call through the real dispatch, on a loop that outlives a stuck tool.

    asyncio.run() would wait for a hung executor job on the way out; this loop never
    shuts down, so a tool that hangs costs its timeout and the sweep moves on."""
    from google.genai import types

    fc = types.FunctionCall(id=f"sweep-{name}", name=name, args=args)
    fut = asyncio.run_coroutine_threadsafe(live._execute_tool(fc), LOOP)
    try:
        resp = fut.result(timeout)
    except concurrent.futures.TimeoutError as e:
        fut.cancel()
        raise TimeoutError from e
    return str((resp.response or {}).get("result", ""))


def run_case(live: Any, events: list[dict[str, Any]], case: cases.Case) -> dict[str, Any]:
    guards.take()
    TRACES.clear()
    events.clear()
    guards.MODEL_REPLY["text"] = case.model_reply
    ctx = cases.Context(ROOT, live)
    args = case.args(ctx) if callable(case.args) else dict(case.args)
    buf = io.StringIO()
    t0 = time.monotonic()
    result, error = "", ""
    try:
        if case.before:
            case.before(ctx)
        with redirect_stdout(buf), redirect_stderr(buf):
            result = _one(live, case.tool, args, case.timeout)
    except TimeoutError:
        error = f"timed out after {case.timeout:.0f}s"
    except BaseException as e:  # noqa: BLE001
        error = f"{type(e).__name__}: {e}"
        TRACES.append(traceback.format_exc(limit=8)[-2000:])
    took = time.monotonic() - t0
    if case.after:
        try:
            case.after(ctx)
        except Exception as e:  # noqa: BLE001
            error = error or f"after-hook failed: {e}"
    rec = {"tool": case.tool, "label": case.label, "args": args, "result": result[:600], "error": error,
           "traces": list(TRACES), "events": sorted({e.get("type", "?") for e in events}),
           "effects": guards.take(), "ms": round(took * 1000), "log": buf.getvalue()[-1500:]}
    problems = cases.judge(case, rec, ctx)
    rec["problems"] = problems
    rec["ok"] = not problems
    return rec


def main() -> None:
    report: dict[str, Any] = {"build": "", "inventory": {}, "cases": []}
    try:
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            jl, live, events = build()
    except BaseException:  # noqa: BLE001
        report["build"] = traceback.format_exc(limit=12)[-4000:]
        OUT.write_text(json.dumps(report, indent=1, default=str))
        return
    report["boot_log"] = buf.getvalue()[-3000:]
    report["inventory"] = inventory(jl, live)
    todo = cases.all_cases()
    report["coverage"] = coverage(report["inventory"], todo)
    for case in todo:
        if ONLY and case.tool not in ONLY:
            continue
        report["cases"].append(run_case(live, events, case))
        OUT.write_text(json.dumps(report, indent=1, default=str))
    OUT.write_text(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    import os

    os._exit(0)  # background threads the voice loop started must not hold the sweep open
