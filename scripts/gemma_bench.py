"""How reliably the local model turns spoken home commands into the right tool call.

    python scripts/gemma_bench.py                 # both tool designs, 3 tries each
    python scripts/gemma_bench.py --reps 5 --only current

Run it on the computer where Ollama and the model live, from the repo root, with
the repo's own Python (the one that runs JARVIS). It uses YOUR settings: the model,
address and Tool limit chosen in the ENGINE tab, and your memory, exactly as the
pipeline engine would.

NOTHING IS SWITCHED. The model is only asked which call it would make; the call is
then checked against what was meant and never sent to the Home service. The build
runs in a temporary copy of the repo with the sweep's guards on (no programs are
started, nothing but this computer is reached), so the real folder is not touched.

Two designs are compared, on the same sentences:

  current   the one `chu_lai` tool with all its settings, plus the fix-ups that
            run on its arguments today (args_fix, chu_lai.tidy)
  split     a prototype of one small tool per device: fan_light, table_lamp, fan,
            aircon, purifier and home_status. Only declared here, for the test.

The meaning of the words is the NEW one: "light" is the fan's light and "lamp" is
the table lamp (the Shelly light, which keeps its kind `light` in the Home service).

Writes gemma_bench.json and gemma_bench.md beside this script and prints the table.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache",
             "_sweep_files", "dist"}

# (sentence, expected). expected is ("read", kind or None) or ("change", kind, command)
# where command is exactly what the Home service should receive.
CASES: list[tuple[str, tuple]] = [
    ("turn off the fan's light", ("change", "fan", {"light": "off"})),
    ("turn on the fan's light", ("change", "fan", {"light": "high"})),
    ("turn off the light", ("change", "fan", {"light": "off"})),
    ("turn on the light", ("change", "fan", {"light": "high"})),
    ("set the fan light to low", ("change", "fan", {"light": "low"})),
    ("switch off the lights on the fan", ("change", "fan", {"light": "off"})),
    ("turn off the table lamp", ("change", "light", {"power": False})),
    ("turn on the lamp", ("change", "light", {"power": True})),
    ("set the lamp to 30 percent", ("change", "light", {"brightness": 30})),
    ("turn off the fan", ("change", "fan", {"power": False})),
    ("turn on the fan", ("change", "fan", {"power": True})),
    ("set the fan to speed 3", ("change", "fan", {"speed": 3})),
    ("turn on the living room aircon, cool, 24 degrees",
     ("change", "aircon", {"power": True, "mode": "cool", "target": 24})),
    ("put the purifier on night mode", ("change", "purifier", {"night": True})),
    ("is the aircon on in my room?", ("read", "aircon")),
    ("what's on at home?", ("read", None)),
]

# ── The prototype: one small tool per device ─────────────────────────────────

_ROOM = {"type": "STRING", "description": "Room, only if the user names one"}
_SWITCH = {"type": "STRING", "enum": ["on", "off"], "description": "Turn it on or off"}

SPLIT_TOOLS: list[dict[str, Any]] = [
    {"name": "fan_light",
     "description": ("The light on the ceiling fan. When the user says 'the light' or 'the fan's "
                     "light', it is this. 'on' = high, 'off' = off."),
     "parameters": {"type": "OBJECT", "properties": {
         "level": {"type": "STRING", "enum": ["off", "low", "medium", "high"],
                   "description": "off, low, medium or high. Turn on = high."}},
         "required": ["level"]}},
    {"name": "table_lamp",
     "description": ("The table lamp (also 'lamp' or 'desk lamp'). Switch it, or set brightness, "
                     "colour or white tone. Not the fan's light."),
     "parameters": {"type": "OBJECT", "properties": {
         "switch": _SWITCH,
         "brightness": {"type": "INTEGER", "description": "1 to 100 percent"},
         "colour": {"type": "STRING", "description": "One of the user's saved colour names"},
         "white": {"type": "STRING", "description": "warm, white, cold, or kelvin 2700 to 6500"}}}},
    {"name": "fan",
     "description": "The ceiling fan itself: switch it, set its speed 1 to 9, breeze mode. Not its light.",
     "parameters": {"type": "OBJECT", "properties": {
         "switch": _SWITCH,
         "speed": {"type": "INTEGER", "description": "1 (slowest) to 9 (fastest)"},
         "breeze": {"type": "STRING", "enum": ["on", "off"],
                    "description": "Natural breeze (1/f Yuragi) mode"}}}},
    {"name": "aircon",
     "description": "An aircon: switch it, set mode, temperature, fan speed or swing.",
     "parameters": {"type": "OBJECT", "properties": {
         "room": _ROOM, "switch": _SWITCH,
         "mode": {"type": "STRING", "enum": ["auto", "cool", "dry", "fan", "heat"]},
         "temperature": {"type": "INTEGER", "description": "Set point in °C, 18 to 32"},
         "fan_speed": {"type": "STRING", "description": "auto, quiet, or 1 to 5"},
         "swing": {"type": "STRING", "enum": ["off", "vertical", "horizontal", "both"]}}}},
    {"name": "purifier",
     "description": "The air purifier: switch it, set its mode, or night mode.",
     "parameters": {"type": "OBJECT", "properties": {
         "switch": _SWITCH,
         "mode": {"type": "STRING", "enum": ["auto", "low", "medium", "high"]},
         "night_mode": {"type": "STRING", "enum": ["on", "off"]}}}},
    {"name": "home_status",
     "description": ("What the home devices are doing right now: 'is the aircon on?', "
                     "'what's on at home?'. Changes nothing."),
     "parameters": {"type": "OBJECT", "properties": {
         "room": _ROOM,
         "device": {"type": "STRING",
                    "enum": ["aircon", "purifier", "fan", "fan_light", "table_lamp"],
                    "description": "Only if the user asks about one device"}}}},
]


HOME_TOOLS = {"chu_lai", *(t["name"] for t in SPLIT_TOOLS)}


def _onoff(v: Any) -> bool | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    t = str(v).strip().lower()
    return True if t in ("on", "true", "yes", "1") else False if t in ("off", "false", "no", "0") else None


def _int(v: Any) -> Any:
    try:
        return int(float(str(v).strip().rstrip("%°c ")))
    except (TypeError, ValueError):
        return v


def split_to_request(name: str, a: dict) -> tuple:
    """What a prototype call would ask the Home service for, in CASES' shape."""
    cmd: dict[str, Any] = {}

    def put(key: str, value: Any) -> None:
        if value is not None and value != "":
            cmd[key] = value

    if name == "home_status":
        dev = str(a.get("device") or "").lower() or None
        return ("read", {"fan_light": "fan", "table_lamp": "light"}.get(dev, dev))
    if name == "fan_light":
        level = str(a.get("level") or "").strip().lower()
        put("light", {"on": "high"}.get(level, level))
        return ("change", "fan", cmd)
    put("power", _onoff(a.get("switch")))
    if name == "table_lamp":
        put("brightness", _int(a.get("brightness")) if a.get("brightness") not in (None, "") else None)
        put("colour", a.get("colour"))
        put("white", a.get("white"))
        return ("change", "light", cmd)
    if name == "fan":
        put("speed", _int(a.get("speed")) if a.get("speed") not in (None, "") else None)
        put("yuragi", _onoff(a.get("breeze")))
        return ("change", "fan", cmd)
    if name == "aircon":
        put("mode", a.get("mode"))
        put("target", _int(a.get("temperature")) if a.get("temperature") not in (None, "") else None)
        put("fan", a.get("fan_speed"))
        put("swing", a.get("swing"))
        return ("change", "aircon", cmd)
    if name == "purifier":
        put("mode", a.get("mode"))
        put("night", _onoff(a.get("night_mode")))
        return ("change", "purifier", cmd)
    return ("other", name, a)


def current_to_request(args: dict) -> tuple:
    """What today's chu_lai tool would ask for, after today's fix-ups."""
    from plugins import chu_lai

    p = chu_lai.tidy(dict(args or {}))
    if chu_lai.action_of(p) == "read":
        return ("read", p.get("kind") or None)
    body, say = chu_lai._build_change(p)
    if say:
        return ("says", say)
    return ("change", body.get("kind"), body.get("command"))


def _matches(expected: tuple, got: tuple) -> bool:
    if expected[0] == "read":
        return got[0] == "read" and (expected[1] is None or got[1] == expected[1])
    return got[:2] == expected[:2] and got[2] == expected[2]


# ── Child: build the real config in the copy, then ask the model ─────────────

def child(root: Path, out: Path, design: str, reps: int) -> None:
    sys.path.insert(0, str(root / "scripts" / "sweep"))
    import guards

    guards.install()
    sys.path.insert(0, str(root))
    from jarvis import compat
    from jarvis.core.assistant import Assistant
    from jarvis.core.config import Settings
    from jarvis.engine import lviii as L

    compat.activate()
    a = Assistant(Settings(root / "settings.json"))
    ui = L.HudUI(a)
    L._install_ui_module()
    import jarvis_live
    from memory.config_manager import get_pipeline, get_provider_config
    from providers import registry
    from providers.args_fix import fix_args
    from providers.engine_pipeline import PipelineEngine

    live = jarvis_live.JarvisLive(ui)
    if design == "split":
        real = live._plugin_registry.get_tool_declarations

        def swapped() -> list:
            return [d for d in real() if d.get("name") != "chu_lai"] + [dict(t) for t in SPLIT_TOOLS]

        live._plugin_registry.get_tool_declarations = swapped  # type: ignore[method-assign]
    live._engine_caps = live._resolve_engine_caps()
    if live._engine_caps is None:
        raise SystemExit("The ENGINE tab is not set to the local pipeline with a working model.")
    config = live._build_config()
    llm_id = str(get_pipeline().get("llm") or "")
    llm = registry.build(llm_id, get_provider_config(llm_id))
    engine = PipelineEngine(llm, config=config, log=lambda *_: None)
    decls = {(d.get("name") if isinstance(d, dict) else getattr(d, "name", "")): d
             for d in engine._declarations}
    offered = sorted(decls)
    system = engine._system

    rows = []
    for sentence, expected in CASES:
        for _ in range(reps):
            t0 = time.monotonic()
            try:
                text, calls = llm.complete(
                    [{"role": "system", "content": system}, {"role": "user", "content": sentence}],
                    engine._tools, timeout=180)
                err = ""
            except Exception as e:  # noqa: BLE001 - reported, not raised
                text, calls, err = "", [], str(e)
            secs = round(time.monotonic() - t0, 1)
            call = calls[0] if calls else None
            raw = dict(call.args or {}) if call else {}
            if call is None:
                got: tuple = ("no call", text[:120] or err)
            else:
                fixed, _notes = fix_args(decls.get(call.name, {}), raw) if call.name in decls else (raw, [])
                if design == "split":
                    got = split_to_request(call.name, fixed)
                elif call.name == "chu_lai":
                    got = current_to_request(fixed)
                else:
                    got = ("other", call.name, raw)
            rows.append({"sentence": sentence, "expected": list(expected), "got": list(got),
                         "ok": _matches(expected, got), "tool": call.name if call else "",
                         "args": raw, "calls": len(calls), "secs": secs})
            print(f"[{design}] {'PASS' if rows[-1]['ok'] else 'FAIL'} {secs:5.1f}s  {sentence!r} -> "
                  f"{rows[-1]['tool']} {json.dumps(raw)}", flush=True)
    out.write_text(json.dumps({"design": design, "model": getattr(llm, "model", ""),
                               "tools_offered": offered, "tool_count": len(offered),
                               "system_chars": len(system), "rows": rows}, indent=1))


# ── Parent: copy, run each design, report ────────────────────────────────────

def _ignore(folder: str, names: list[str]) -> list[str]:
    return [n for n in names if n in SKIP_DIRS or n.endswith((".pyc", ".log"))]


def _table(results: list[dict]) -> str:
    lines = []
    for r in results:
        rows = r["rows"]
        ok = sum(x["ok"] for x in rows)
        secs = sorted(x["secs"] for x in rows)
        lines.append(f"## {r['design']}: {ok}/{len(rows)} right "
                     f"({r['model']}, {r['tool_count']} tools offered, median {secs[len(secs) // 2]} s)\n")
        home = [t for t in r["tools_offered"] if t in HOME_TOOLS]
        lines.append(f"Home tools offered to the model: {', '.join(home) or 'NONE (the Tool limit cut them)'}. "
                     f"All {r['tool_count']}: {', '.join(r['tools_offered'])}\n")
        lines.append("| sentence | right | what it did |\n|---|---|---|")
        by: dict[str, list[dict]] = {}
        for x in rows:
            by.setdefault(x["sentence"], []).append(x)
        for sentence, xs in by.items():
            wrong = [x for x in xs if not x["ok"]]
            note = "" if not wrong else "; ".join(
                f"{x['tool'] or 'no tool'} {json.dumps(x['args'])} → {x['got']}" for x in wrong[:2])
            lines.append(f"| {sentence} | {len(xs) - len(wrong)}/{len(xs)} | {note} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--only", choices=["current", "split"])
    ap.add_argument("--child", nargs=3, metavar=("ROOT", "OUT", "DESIGN"), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.child:
        child(Path(args.child[0]), Path(args.child[1]), args.child[2], args.reps)
        return 0

    results = []
    with tempfile.TemporaryDirectory(prefix="jarvis-bench-") as tmp:
        copy = Path(tmp) / "repo"
        shutil.copytree(REPO, copy, ignore=_ignore)
        for design in [args.only] if args.only else ["current", "split"]:
            out = Path(tmp) / f"{design}.json"
            proc = subprocess.run([sys.executable, str(copy / "scripts" / "gemma_bench.py"),
                                   "--reps", str(args.reps), "--child", str(copy), str(out), design],
                                  cwd=copy)
            if not out.exists():
                print(f"{design}: the run stopped (exit {proc.returncode}); see the lines above.")
                continue
            results.append(json.loads(out.read_text()))
    if not results:
        return 1
    report = _table(results)
    (HERE / "gemma_bench.json").write_text(json.dumps(results, indent=1))
    (HERE / "gemma_bench.md").write_text(report)
    print("\n" + report)
    print(f"Saved {HERE / 'gemma_bench.md'} and gemma_bench.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
