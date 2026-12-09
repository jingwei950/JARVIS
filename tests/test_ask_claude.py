"""Thinking with Claude: reading Claude Code's stream-json, the command line, and the tool with a fake CLI."""
from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from actions import ask_claude as ac  # noqa: E402

posix_only = pytest.mark.skipif(os.name == "nt", reason="the fake CLI is a shebang script")


def test_feed_follows_a_run_to_its_answer():
    run = ac.Run("plan my week")
    run.feed({"type": "system", "subtype": "init", "session_id": "s1", "model": "claude-opus-5-5"})
    assert run.status == "thinking" and run.session == "s1"
    run.feed({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "thinking"}}})
    run.feed({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "WebSearch", "input": {"query": "weather singapore next week"}}]}})
    assert run.status == "working"
    run.feed({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "text"}}})
    for part in ("Headline", ": rest early.\n- Mon gym"):
        run.feed({"type": "stream_event", "event": {"type": "content_block_delta",
                                                     "delta": {"type": "text_delta", "text": part}}})
    assert run.status == "writing" and run.text == "Headline: rest early.\n- Mon gym"
    run.feed({"type": "result", "subtype": "success", "is_error": False, "result": "Final answer",
              "session_id": "s1", "total_cost_usd": 0.12})
    assert run.finished and run.status == "done" and run.result == "Final answer"
    board = run.board()
    assert board["text"] == "Final answer" and board["title"] == "CLAUDE · claude-opus-5-5"
    assert [s["msg"] for s in board["steps"]] == [
        "Searching the web: weather singapore next week", "Thinking", "Claude is on it"]


def test_feed_error_result_and_subagent_text_ignored():
    run = ac.Run("x")
    run.feed({"type": "stream_event", "parent_tool_use_id": "t1",
              "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "helper"}}})
    assert run.text == ""
    run.feed({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "Not logged in"})
    assert run.status == "failed" and run.error == "Not logged in"


def test_describe_tool():
    assert ac.describe_tool("WebFetch", {"url": "https://www.bbc.com/news/x"}) == "Reading www.bbc.com"
    assert ac.describe_tool("Read", {"file_path": "/tmp/camera-1.jpg"}) == "Looking at the camera picture"
    assert ac.describe_tool("Mystery", {}) == "Using Mystery"


def test_build_command_is_read_only_and_mentions_the_picture():
    cmd = ac.build_command("claude", "what is this?", image=Path("/w/camera-1.jpg"), resume="s1", model="opus")
    assert cmd[:3] == ["claude", "-p", cmd[2]] and "camera-1.jpg" in cmd[2]
    assert cmd[cmd.index("--output-format") + 1] == "stream-json" and "--verbose" in cmd
    assert cmd[cmd.index("--allowedTools") + 1] == ac.TOOLS
    assert "Bash" not in ac.TOOLS and "Edit" not in ac.TOOLS and "Write" not in ac.TOOLS
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert cmd[cmd.index("--resume") + 1] == "s1" and cmd[cmd.index("--model") + 1] == "opus"
    assert "--bare" not in cmd  # bare mode would need an API key instead of the user's plan


class Bus:
    def __init__(self):
        self.events = []

    def emit(self, kind, data):
        self.events.append((kind, data))


class Player:
    camera_open = True

    def __init__(self):
        self.bus = Bus()


STREAM = [
    {"type": "system", "subtype": "init", "session_id": "sess-9", "model": "fake"},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebSearch", "input": {"query": "q"}}]}},
    {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "A"}}},
    {"type": "result", "subtype": "success", "is_error": False, "result": "The answer.", "session_id": "sess-9"},
]


def _script(tmp_path: Path, lines: list[dict], then: str = "") -> Path:
    """A stand-in `claude` that prints these stream-json lines, then runs `then`."""
    exe = tmp_path / "claude"
    exe.write_text(f"#!{sys.executable}\nimport json, time\n"
                   f"for o in json.loads({json.dumps(lines)!r}):\n"
                   f"    print(json.dumps(o), flush=True)\n{then}\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


def _wait(pred, secs=10.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


@posix_only
def test_tool_runs_the_cli_streams_to_the_board_and_hands_the_answer_back(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CLAUDE_BIN", str(_script(tmp_path, STREAM)))
    monkeypatch.setattr(ac, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(ac, "_current", None)
    said: list[str] = []
    p = Player()
    out = ac.ask_claude({"brief": "plan my week"}, player=p, speak=said.append)
    assert "status=started" in out
    assert _wait(lambda: said), "the answer never came back to the voice"
    assert "[CLAUDE FINISHED]" in said[0] and "The answer." in said[0]
    boards = [d["claude"] for k, d in p.bus.events if k == "hud.board"]
    assert boards[0]["status"] == "starting" and boards[-1]["status"] == "done"
    assert boards[-1]["text"] == "The answer."
    assert ac._last_session == "sess-9"
    assert "already" not in ac.ask_claude({"action": "status"}, player=p)


def test_missing_cli_and_empty_brief_fail_cleanly(monkeypatch):
    monkeypatch.setattr(ac, "_current", None)
    assert "brief" in ac.ask_claude({}, player=Player())
    monkeypatch.setenv("JARVIS_CLAUDE_BIN", "")
    monkeypatch.setattr(ac, "find_claude", lambda: None)
    assert "not installed" in ac.ask_claude({"brief": "x"}, player=Player())


@posix_only
def test_cancel_stops_a_running_job(tmp_path, monkeypatch):
    exe = _script(tmp_path, [{"type": "system", "subtype": "init"}], then="time.sleep(30)")
    monkeypatch.setenv("JARVIS_CLAUDE_BIN", str(exe))
    monkeypatch.setattr(ac, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(ac, "_current", None)
    said: list[str] = []
    p = Player()
    ac.ask_claude({"brief": "think"}, player=p, speak=said.append)
    assert _wait(lambda: ac._current.proc is not None and ac._current.status == "thinking")
    assert "still working" in ac.ask_claude({"brief": "another"}, player=p)
    assert "stopped" in ac.ask_claude({"action": "cancel"}, player=p)
    assert _wait(lambda: ac._current.status == "cancelled")
    assert said == []  # a cancelled job says nothing


def test_tool_is_discovered():
    from core import action_loader

    registry = action_loader.discover_actions(Path(ac.__file__).parent, logger=lambda _m: None)
    assert "ask_claude" in [d["name"] for d in registry.get_tool_declarations()]

