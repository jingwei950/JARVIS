"""Hold whole local voice conversations, offline, and check what the user would notice.

    python scripts/sweep/voice.py                    # every scenario
    python scripts/sweep/voice.py esc_mid_reply      # only these

Each scenario runs in its own process and its own copy of the repo (see ``run.py``), a few
at a time: they are timed against the clock, so a crowded processor would fail them.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from run import HERE, REPO, _ignore

SCENARIOS = ("esc_mid_reply", "esc_while_playing_out", "esc_when_silent", "esc_while_thinking",
             "esc_while_tool_runs", "ask_while_tool_runs", "tool_talks_or_fails_after_esc",
             "screenshot_after_esc", "esc_in_a_shortcut", "esc_when_muted", "timed_open_mic",
             "timed_push_to_talk", "slow_first_word", "dead_model_is_recovered", "model_error_is_recovered",
             "gemini_esc", "gemini_silent")
AT_ONCE = 6


def talk(names: tuple[str, ...] = SCENARIOS, python: str = sys.executable) -> dict[str, dict[str, Any]]:
    """Every named scenario's report, by name."""
    with tempfile.TemporaryDirectory(prefix="jarvis-voice-") as tmp:

        def one(name: str) -> dict[str, Any]:
            copy, out = Path(tmp) / name, Path(tmp) / f"{name}.json"
            shutil.copytree(REPO, copy, ignore=_ignore)
            try:
                p = subprocess.run([python, str(HERE / "voice_harness.py"), str(copy), str(out), name], cwd=copy,
                                   capture_output=True, text=True, timeout=120)
                err = p.stderr
            except subprocess.TimeoutExpired:
                err = "timed out"
            if out.exists():
                return json.loads(out.read_text())
            return {"scenario": name, "ok": False, "problems": [f"no report: {err[-800:]}"]}

        with ThreadPoolExecutor(AT_ONCE) as pool:
            return dict(zip(names, pool.map(one, names), strict=True))


def main(argv: list[str]) -> int:
    reports = talk(tuple(a for a in argv if not a.startswith("-")) or SCENARIOS)
    for name, r in reports.items():
        print(f"  {'PASS' if r['ok'] else 'FAIL'}  {name:<30} {r.get('about', '')}")
        for p in r["problems"]:
            print(f"          {p[:400]}")
        if "-v" in argv:
            print(json.dumps({k: r.get(k) for k in ("logs", "told", "heard")}, indent=1), r.get("console", ""))
    bad = sum(not r["ok"] for r in reports.values())
    print(f"{len(reports) - bad} passed, {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
