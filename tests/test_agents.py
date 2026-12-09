"""Coding agents: stream-json parsing, and a whole run against a fake `claude`."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from jarvis.agents import AgentManager, AgentState
from jarvis.agents.state import describe, parse_tests, phase_of


def _tool(name: str, args: dict, tid: str = "t1") -> dict:
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": args}],
                                             "usage": {"output_tokens": 50}}}


def _result(tid: str, text: str) -> dict:
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": text}]}}


def test_phases_from_tools() -> None:
    assert phase_of("Read", {}) == "read"
    assert phase_of("TodoWrite", {}) == "plan"
    assert phase_of("Edit", {"file_path": "a.py"}) == "edit"
    assert phase_of("Bash", {"command": "python -m pytest -q"}) == "test"
    assert phase_of("Bash", {"command": "cd hud && npm run typecheck"}) == "test"
    assert phase_of("Bash", {"command": "git commit -m x && git push -u origin b"}) == "ship"
    assert phase_of("Bash", {"command": "ls"}) is None


def test_describe_shortens_paths() -> None:
    assert describe("Edit", {"file_path": "/w/x/hud/App.tsx"}, "/w/x") == ("EDIT", "hud/App.tsx")
    assert describe("Bash", {"command": "pytest   -q"}) == ("BASH", "pytest -q")
    assert describe("Grep", {"pattern": "weather"}) == ("GREP", '"weather"')


def test_parse_tests() -> None:
    assert parse_tests("===== 3 failed, 38 passed in 2.1s =====") == (38, 41)
    assert parse_tests("41 passed in 1.0s") == (41, 41)
    assert parse_tests("Tests:  2 failed, 30 passed, 32 total") == (30, 32)
    assert parse_tests("nothing here") is None


def test_state_follows_the_stream() -> None:
    a = AgentState(id="A-01", title="X", brief="b", repo="R", worktree="/w", status="running")
    a.apply({"type": "system", "subtype": "init", "session_id": "s1"})
    assert a.session == "s1"
    assert a.apply(_tool("Read", {"file_path": "/w/a.py"}))
    assert (a.phase, a.action) == ("read", "READ a.py")
    a.apply(_tool("Edit", {"file_path": "/w/a.py"}, "t2"))
    a.apply(_tool("Bash", {"command": "pytest -q"}, "t3"))
    a.apply(_result("t3", "1 failed, 9 passed"))
    assert a.phase == "test" and a.tests == {"passed": 9, "total": 10}
    a.apply(_tool("Edit", {"file_path": "/w/a.py"}, "t4"))
    assert a.phase == "edit"            # a failing test sends it back to editing
    a.apply(_tool("Read", {"file_path": "/w/b.py"}, "t5"))
    assert a.phase == "edit"            # but never back to reading
    a.apply(_tool("Bash", {"command": "gh pr create --fill"}, "t6"))
    a.apply(_result("t6", "https://github.com/me/proj/pull/42\n"))
    assert a.pr == "42" and a.phase == "ship"
    a.apply({"type": "result", "subtype": "success", "is_error": False, "result": "Done.  All good.",
             "total_cost_usd": 0.31, "usage": {"input_tokens": 1000, "output_tokens": 200}})
    assert (a.status, a.result, a.cost, a.tokens) == ("done", "Done. All good.", 0.31, 1200)
    pub = a.public()
    assert "worktree" not in pub and "_calls" not in pub and pub["pr"] == "42"


FAKE = textwrap.dedent("""\
    #!{py}
    import json, sys, pathlib
    def out(o): print(json.dumps(o), flush=True)
    out({{"type": "system", "subtype": "init", "session_id": "fake"}})
    out({{"type": "assistant", "message": {{"content": [{{"type": "tool_use", "id": "1", "name": "Write",
        "input": {{"file_path": str(pathlib.Path.cwd() / "hello.txt"), "content": "hi"}}}}]}}}})
    pathlib.Path("hello.txt").write_text("hi\\nthere\\n")
    out({{"type": "assistant", "message": {{"content": [{{"type": "tool_use", "id": "2", "name": "Bash",
        "input": {{"command": "pytest -q"}}}}]}}}})
    out({{"type": "user", "message": {{"content": [
        {{"type": "tool_result", "tool_use_id": "2", "content": "5 passed"}}]}}}})
    out({{"type": "result", "subtype": "success", "is_error": False,
         "result": "Wrote hello. " + " ".join(sys.argv[1:3]), "total_cost_usd": 0.05, "usage": {{}}}})
""")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "proj"
    r.mkdir()
    for cmd in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(r), *cmd], check=True)
    (r / "README.md").write_text("x\n")
    subprocess.run(["git", "-C", str(r), "add", "."], check=True)
    subprocess.run(["git", "-C", str(r), "commit", "-qm", "init"], check=True)
    return r


def test_whole_run_with_a_fake_claude(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "claude"
    fake.write_text(FAKE.format(py=sys.executable))
    fake.chmod(0o755)
    monkeypatch.setattr("jarvis.agents.manager.WORKTREES", tmp_path / "wt")
    events: list[dict] = []
    said: list[str] = []
    m = AgentManager(lambda t, p: events.append({"type": t, **p}), said.append,
                     lambda: {"claude_path": str(fake), "projects_dir": str(tmp_path)})

    a = m.propose("Add a hello file.", "hello file", "proj")
    assert a.status == "awaiting" and a.repo == "PROJ" and events[-1]["open"] is True
    assert not list((tmp_path).glob("wt/*/*"))       # nothing runs before the OK

    assert m.approve("A-01") == [a]
    for _ in range(200):      # wait for the run to wind up, not just for the result line
        if a.status in ("done", "failed") and said:
            break
        time.sleep(0.05)
    assert a.status == "done", a.result
    assert a.result.startswith("Wrote hello. -p Add a hello file.")
    assert a.tests == {"passed": 5, "total": 5}
    assert (a.files, a.added) == (1, 2)
    assert Path(a.worktree, "hello.txt").exists()
    assert not (repo / "hello.txt").exists()          # the user's checkout is untouched
    branches = subprocess.run(["git", "-C", str(repo), "branch"], capture_output=True, text=True).stdout
    assert a.branch in branches
    assert said and "done" in said[-1]
    time.sleep(0.3)
    last = [e for e in events if e["type"] == "agents"][-1]
    assert last["done_today"] == 1 and last["agents"][0]["status"] == "done"


def test_cancel_before_start_drops_it(tmp_path: Path, repo: Path) -> None:
    m = AgentManager(lambda t, p: None, lambda s: None, lambda: {"projects_dir": str(tmp_path)})
    a = m.propose("Do a thing.", "thing", "proj")
    assert m.cancel(a.id) is a
    assert m.agents == []


def test_unknown_project(tmp_path: Path) -> None:
    m = AgentManager(lambda t, p: None, lambda s: None, lambda: {"projects_dir": str(tmp_path)})
    with pytest.raises(ValueError):
        m.propose("x", "y", "nothing-called-this")


def test_plugin_proposes_but_never_runs(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    from jarvis.agents import set_manager

    m = AgentManager(lambda t, p: None, lambda s: None,
                     lambda: {"projects_dir": str(tmp_path), "claude_path": sys.executable})
    set_manager(m)
    spec = importlib.util.spec_from_file_location("cc", Path(__file__).parents[1] / "lviii/plugins/claude_code.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = mod.run({"action": "start", "brief": "Fix it.", "title": "fix", "project": "proj"})
    assert "A-01" in out and "go ahead" in out
    assert m.agents[0].status == "awaiting"
    assert "A-01 Fix: awaiting" in mod.run({"action": "status"})
    assert json.dumps(m.agents[0].public())
    set_manager(None)  # type: ignore[arg-type]
