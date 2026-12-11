"""Exercise every JARVIS tool once through the real voice loop's dispatch.

    python scripts/sweep/run.py            # all cases, table + exit code
    python scripts/sweep/run.py web_search reminder   # only these tools
    python scripts/sweep/run.py --json out.json

Copies the repo (code only: no .git, .venv, node_modules, config/ or memory/) into a temp
folder, runs ``harness.py`` there under this interpreter, prints one line per case and
exits 1 if any case failed, a tool has no case, or the voice loop could not be built.
Your real settings, memory, reminders and routines are never touched.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache",
             "_sweep_files"}
USER_DATA = {"config", "memory", "settings.json"}  # at the repo root only: the person's own data
TIMEOUT = 600


def _ignore(folder: str, names: list[str]) -> list[str]:
    top = Path(folder).resolve() == REPO
    return [n for n in names if n in SKIP_DIRS or (top and n in USER_DATA) or n.endswith((".pyc", ".log"))]


def sweep(tools: list[str] | None = None, python: str = sys.executable) -> dict[str, Any]:
    """Run the harness in a fresh copy; return its report plus ``missing``/``failed``."""
    with tempfile.TemporaryDirectory(prefix="jarvis-sweep-") as tmp:
        copy = Path(tmp) / "repo"
        shutil.copytree(REPO, copy, ignore=_ignore)
        out = Path(tmp) / "report.json"
        proc = subprocess.run([python, str(HERE / "harness.py"), str(copy), str(out), *(tools or [])],
                              cwd=copy, capture_output=True, text=True, timeout=TIMEOUT)
        if not out.exists():
            return {"build": f"harness exited {proc.returncode} with no report:\n{proc.stderr[-3000:]}",
                    "inventory": {}, "cases": [], "missing": [], "failed": []}
        report = json.loads(out.read_text())
    cov = report.get("coverage") or {}
    report["declared"] = cov.get("declared", [])
    report["missing"] = [] if tools else cov.get("missing", [])
    report["missing_actions"] = [] if tools else cov.get("missing_actions", [])
    report["stale"] = [] if tools else cov.get("stale", [])
    report["failed"] = [c for c in report["cases"] if not c["ok"]]
    return report


LIVE_SCENARIOS = ("resume_expired", "resume_already_connected", "quota", "model_retired", "offline_then_wake",
                  "asleep_wake_slow_audio", "voice_change", "audio_device_change", "bad_key")


def live_sweep(names: tuple[str, ...] = LIVE_SCENARIOS, python: str = sys.executable) -> list[dict[str, Any]]:
    """Each Live fault-injection scenario in its own process, all at once, in one copy."""
    with tempfile.TemporaryDirectory(prefix="jarvis-live-") as tmp:
        procs = []
        for name in names:
            copy = Path(tmp) / name
            shutil.copytree(REPO, copy, ignore=_ignore)
            out = Path(tmp) / f"{name}.json"
            p = subprocess.Popen([python, str(HERE / "live_harness.py"), str(copy), str(out), name], cwd=copy,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            procs.append((name, p, out))
        results = []
        for name, p, out in procs:
            try:
                _, err = p.communicate(timeout=120)
            except subprocess.TimeoutExpired:
                p.kill()
                err = "timed out"
            if out.exists():
                results.append(json.loads(out.read_text()))
            else:
                results.append({"scenario": name, "ok": False, "problems": [f"no report: {err[-800:]}"]})
        return results


def _line(c: dict[str, Any]) -> str:
    name = c["tool"] + (f" ({c['label']})" if c.get("label") else "")
    if c["ok"]:
        return f"  PASS  {name:<38} {c['ms']:>6} ms"
    return f"  FAIL  {name:<38} {c['ms']:>6} ms  " + " | ".join(c["problems"])[:400]


def main(argv: list[str]) -> int:
    dump = None
    if "--live" in argv:
        rs = live_sweep()
        print(f"Live fault injection: {len(rs)} scenarios (fake Gemini Live server, real voice loop)")
        for r in rs:
            mark = "PASS" if r["ok"] else "FAIL"
            tail = "" if r["ok"] else "  " + " | ".join(r["problems"])[:500]
            print(f"  {mark}  {r['scenario']:<26} {r.get('about', '')}{tail}")
        bad = sum(not r["ok"] for r in rs)
        print(f"{len(rs) - bad} passed, {bad} failed")
        return 1 if bad else 0
    if "--json" in argv:
        i = argv.index("--json")
        dump = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    r = sweep(argv or None)
    if dump:
        Path(dump).write_text(json.dumps(r, indent=1, default=str))
    if r["build"]:
        print("FAIL  the voice loop could not be built:\n" + r["build"])
        return 1
    inv = r["inventory"]
    print(f"Module sweep: {len(r['declared'])} tools declared "
          f"({len(inv.get('inline', []))} built in, {len(inv.get('actions', []))} actions, "
          f"{len(inv.get('plugins', []))} plugins), "
          f"{(r.get('coverage') or {}).get('actions_total', 0)} actions, {len(r['cases'])} cases")
    for c in r["cases"]:
        print(_line(c))
    bad = 0
    for b in inv.get("broken", []):
        print(f"  FAIL  did not load: {b}")
        bad += 1
    for m in r["missing"]:
        print(f"  FAIL  {m}: declared but has no case in scripts/sweep/cases.py")
        bad += 1
    for m in r["missing_actions"]:
        print(f"  FAIL  {m}: action has no case (add one, or a SKIP_ACTIONS reason)")
        bad += 1
    for s in r.get("stale", []):
        print(f"  FAIL  {s}: has a case but is no longer declared")
        bad += 1
    bad += len(r["failed"])
    print(f"{len(r['cases']) - len(r['failed'])} passed, {bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
