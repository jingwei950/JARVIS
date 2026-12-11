"""Every tool and every Live failure path, through the real voice loop.

The sweep (scripts/sweep) builds jarvis_live.JarvisLive on the HUD bridge in a throwaway
copy of the repo, with no network, no programs started and fake audio, then:

- calls every declared tool, and every action each tool lists, through _execute_tool;
- drives run() against a scripted fake Gemini Live server (expired sessions, quota,
  a retired model, Wi-Fi down then the Mac waking, a slow audio device, bad key).

For a readable table instead of an assertion, run ``python scripts/sweep/run.py`` and
``python scripts/sweep/run.py --live``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "sweep"))

import run as sweep  # noqa: E402


@pytest.fixture(scope="module")
def report() -> dict:
    return sweep.sweep()


def test_voice_loop_builds(report: dict) -> None:
    assert not report["build"], report["build"]
    assert not report["inventory"]["broken"], report["inventory"]["broken"]


def test_every_tool_has_a_case(report: dict) -> None:
    assert len(report["declared"]) >= 30
    assert not report["missing"], f"declared tools with no case in scripts/sweep/cases.py: {report['missing']}"
    assert not report["stale"], f"cases for tools that no longer exist: {report['stale']}"


def test_every_action_has_a_case(report: dict) -> None:
    assert not report["missing_actions"], (
        "actions with no case in scripts/sweep/cases.py (add one, or a SKIP_ACTIONS reason): "
        f"{report['missing_actions']}")


def test_every_case_passes(report: dict) -> None:
    lines = [f"{c['tool']} ({c['label']}): {' | '.join(c['problems'])}" for c in report["failed"]]
    assert not lines, "\n".join(lines)


def test_live_connection_survives_every_failure() -> None:
    results = sweep.live_sweep()
    assert len(results) == len(sweep.LIVE_SCENARIOS)
    bad = [f"{r['scenario']}: {' | '.join(r['problems'])}" for r in results if not r["ok"]]
    assert not bad, "\n".join(bad)
