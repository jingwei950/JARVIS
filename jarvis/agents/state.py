"""One coding agent's state, and how Claude Code's stream-json output moves it along.

``claude -p --output-format stream-json --verbose`` prints one JSON object per line:
``system`` (init, with the session id), ``assistant`` (text and tool calls, with token
usage), ``user`` (tool results) and finally ``result`` (summary, cost, error flag).
``AgentState.apply`` reads those lines and keeps only the facts the HUD shows.
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any

PHASES = ("read", "plan", "edit", "test", "ship")

_READ_TOOLS = {"Read", "Glob", "Grep", "LS", "WebFetch", "WebSearch", "NotebookRead"}
_PLAN_TOOLS = {"TodoWrite", "ExitPlanMode", "TaskCreate", "TaskUpdate", "Task", "Agent"}
_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_TEST_CMD = re.compile(
    r"\b(pytest|unittest|tox|nox|ruff|mypy|pyright|tsc|typecheck|eslint|jest|vitest|"
    r"npm (run )?(test|lint|build|check)|pnpm (run )?(test|lint|build)|yarn (test|lint|build)|"
    r"cargo (test|check|clippy)|go (test|vet)|make (test|check))\b")
_SHIP_CMD = re.compile(r"\b(git (commit|push)|gh (pr|api))\b")
_PYTEST = re.compile(r"(?:(\d+) failed)?[ ,]*(\d+) passed(?:[ ,]*(\d+) failed)?")
_JEST = re.compile(r"Tests:\s+(?:(\d+) failed, )?(?:\d+ skipped, )?(\d+) passed, (\d+) total")
_PR = re.compile(r"github\.com/[\w.-]+/[\w.-]+/pull/(\d+)")


def _text(content: Any) -> str:
    """Tool results come as a string or as a list of text blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return ""


def _short(path: str, root: str) -> str:
    if root and path.startswith(root.rstrip("/") + "/"):
        return path[len(root.rstrip("/")) + 1:]
    return path


def describe(tool: str, args: dict[str, Any], root: str = "") -> tuple[str, str]:
    """A tool call as the HUD shows it: ("EDIT", "hud/src/App.tsx")."""
    if tool in _EDIT_TOOLS or tool in ("Read", "NotebookRead"):
        name = {"MultiEdit": "EDIT", "NotebookEdit": "EDIT", "NotebookRead": "READ"}.get(tool, tool.upper())
        return name, _short(str(args.get("file_path") or args.get("notebook_path") or ""), root)
    if tool == "Bash":
        cmd = " ".join(str(args.get("command", "")).split())
        return "BASH", cmd[:90]
    if tool == "Grep":
        where = f" in {_short(str(args['path']), root)}" if args.get("path") else ""
        return "GREP", f'"{args.get("pattern", "")}"{where}'
    if tool == "Glob":
        return "GLOB", str(args.get("pattern", ""))
    if tool == "TodoWrite":
        todos = args.get("todos") or []
        return "TODO", f"{len(todos)} steps" if isinstance(todos, list) else ""
    if tool in ("Task", "Agent"):
        return "AGENT", str(args.get("description", ""))[:80]
    if tool in ("WebFetch", "WebSearch"):
        return tool.upper(), str(args.get("url") or args.get("query") or "")[:80]
    return tool.upper()[:12], ""


def phase_of(tool: str, args: dict[str, Any]) -> str | None:
    if tool in _EDIT_TOOLS:
        return "edit"
    if tool in _READ_TOOLS:
        return "read"
    if tool in _PLAN_TOOLS:
        return "plan"
    if tool == "Bash":
        cmd = str(args.get("command", ""))
        if _SHIP_CMD.search(cmd):
            return "ship"
        if _TEST_CMD.search(cmd):
            return "test"
    return None


def parse_tests(out: str) -> tuple[int, int] | None:
    """(passed, total) from pytest or jest/vitest output, if the output has a summary."""
    m = _JEST.search(out)
    if m:
        return int(m.group(2)), int(m.group(3))
    found = None
    for m in _PYTEST.finditer(out):
        passed = int(m.group(2))
        failed = int(m.group(1) or m.group(3) or 0)
        found = (passed, passed + failed)
    return found


@dataclass
class AgentState:
    id: str
    title: str
    brief: str
    repo: str                  # the project's folder name
    folder: str = ""           # the project itself
    worktree: str = ""         # where this agent works
    branch: str = ""
    base: str = ""             # the commit the branch started from
    status: str = "awaiting"   # awaiting | queued | running | done | failed | stopped
    phase: str = "read"
    action: str = ""
    started: float = 0.0
    seconds: float = 0.0
    files: int = 0
    added: int = 0
    removed: int = 0
    tests: dict[str, int] | None = None
    tokens: int = 0
    cost: float = 0.0
    steps: list[dict[str, Any]] = field(default_factory=list)
    result: str = ""
    pr: str = ""
    session: str = ""
    created: float = field(default_factory=time.time)
    _calls: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict, repr=False)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("_calls", "folder", "worktree", "base", "session", "created"):
            d.pop(k, None)
        d["seconds"] = round(self.seconds)
        d["cost"] = round(self.cost, 2)
        return d

    def _move(self, phase: str | None) -> None:
        """Phases only go forward, except that a failing test sends the agent back to editing."""
        if not phase:
            return
        cur, new = PHASES.index(self.phase), PHASES.index(phase)
        if new >= cur or (phase == "edit" and self.phase == "test"):
            self.phase = phase

    def apply(self, ev: dict[str, Any]) -> bool:
        """Fold one stream-json event in. True when something the HUD shows changed."""
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            self.session = str(ev.get("session_id", ""))
            return False
        if kind == "assistant":
            msg = ev.get("message") or {}
            usage = msg.get("usage") or {}
            self.tokens += int(usage.get("output_tokens", 0) or 0)
            changed = False
            for block in msg.get("content") or []:
                if block.get("type") != "tool_use":
                    continue
                tool, args = str(block.get("name", "")), block.get("input") or {}
                self._calls[str(block.get("id", ""))] = (tool, args)
                name, detail = describe(tool, args, self.worktree)
                self.action = f"{name} {detail}".strip()
                self.steps = (self.steps + [{"t": time.time(), "tool": name, "detail": detail}])[-12:]
                self._move(phase_of(tool, args))
                changed = True
            return changed
        if kind == "user":
            changed = False
            for block in (ev.get("message") or {}).get("content") or []:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                tool, args = self._calls.pop(str(block.get("tool_use_id", "")), ("", {}))
                out = _text(block.get("content"))
                if tool == "Bash":
                    counts = parse_tests(out)
                    if counts and phase_of(tool, args) == "test":
                        self.tests = {"passed": counts[0], "total": counts[1]}
                        changed = True
                pr = _PR.search(out)
                if pr:
                    self.pr = pr.group(1)
                    changed = True
            return changed
        if kind == "result":
            self.cost = float(ev.get("total_cost_usd") or self.cost or 0.0)
            usage = ev.get("usage") or {}
            total = sum(int(usage.get(k, 0) or 0) for k in
                        ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            if total:
                self.tokens = total
            text = str(ev.get("result") or "").strip()
            self.result = " ".join(text.split())[:400]
            self.status = "failed" if ev.get("is_error") or ev.get("subtype") != "success" else "done"
            if self.status == "done":
                self.phase = "ship"
            self.action = ""
            return True
        return False
