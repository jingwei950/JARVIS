"""Coding agents: Claude Code sessions that JARVIS starts on this computer.

JARVIS turns a spoken request into a brief and proposes it (status ``awaiting``). Nothing
runs until the user says "go ahead" or taps GO AHEAD. Each approved agent gets its own git
worktree and branch, so several can work on the same project at once, and runs
``claude -p ... --output-format stream-json``. Its output moves the agent's card on the HUD
(multi-agent mode) through READ, PLAN, EDIT, TEST and SHIP.

Settings (``config/settings.json``, key ``agents``), all optional:
    max_parallel     agents running at once (3)
    permission_mode  Claude Code permission mode for the sessions ("auto")
    model            Claude Code model alias or id ("" = Claude Code's default)
    projects_dir     where spoken project names are looked up ("~/side-project")
    default_project  project used when none is named (this JARVIS folder)
    ship             "pr" commit, push and open a pull request; "commit" commit only
    claude_path      the claude binary, if it isn't on PATH
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from jarvis.core.config import ROOT

from .state import AgentState

log = logging.getLogger("jarvis.agents")

MAX_SHOWN = 6           # the HUD has six slots
WORKTREES = Path.home() / ".jarvis" / "worktrees"

# A JARVIS started from the macOS app gets a bare PATH; Claude Code and the tools it runs
# (git, gh, npm, python) usually live in these.
EXTRA_PATH = ["/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin"),
              str(Path.home() / ".claude/local"), str(Path.home() / ".npm-global/bin"),
              str(Path.home() / ".bun/bin"), "/usr/bin", "/bin"]

SYSTEM = """You were started by JARVIS, the user's voice assistant, from something the user said out loud.
You are one of several agents working in parallel, each in its own git worktree.
- Work only inside this worktree, on branch {branch}. Do not switch branches.
- Read the project's own rules first (CLAUDE.md, AGENTS.md, README) and follow them.
- Keep the change to what the brief asks. If the brief is unclear, make the most likely reading and say which.
- Run the project's tests, type checks and linters that cover your change, and fix what fails.
- Never commit secrets, config or settings files, or memory files.
{ship}
- End with two or three plain sentences: what changed, and the test result."""

SHIP = {
    "pr": "- When done, commit with a clear message, push the branch to origin and open a pull request "
          "with `gh pr create` (fill in a short title and body). If there is no remote or gh fails, just commit.",
    "commit": "- When done, commit with a clear message. Do not push.",
}


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:32].strip("-") or "task"


def _env() -> dict[str, str]:
    env = dict(os.environ)
    parts = env.get("PATH", "").split(os.pathsep)
    env["PATH"] = os.pathsep.join(parts + [p for p in EXTRA_PATH if p not in parts])
    return env


def _git(folder: str | Path, *args: str, timeout: float = 30) -> str:
    out = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True,
                         timeout=timeout, env=_env())
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip() or f"git {args[0]} failed")
    return out.stdout.strip()


class AgentManager:
    def __init__(self, emit: Callable[[str, dict[str, Any]], None], say: Callable[[str], None],
                 settings: Callable[[], dict[str, Any]] | None = None) -> None:
        self._emit = emit
        self._say = say
        self._settings = settings or (lambda: {})
        self._lock = threading.RLock()
        self.agents: list[AgentState] = []
        self.procs: dict[str, subprocess.Popen[str]] = {}
        self.open = False
        self._n = 0
        self._done: dict[str, int] = {}
        self._last_publish = 0.0
        self._pending = False

    # --- settings and lookups ------------------------------------------------------

    def conf(self, key: str, default: Any) -> Any:
        value = (self._settings() or {}).get(key)
        return default if value in (None, "") else value

    def claude_bin(self) -> str | None:
        given = self.conf("claude_path", "")
        if given and Path(given).expanduser().exists():
            return str(Path(given).expanduser())
        return shutil.which("claude", path=_env()["PATH"])

    def resolve_project(self, name: str = "") -> Path:
        """A spoken project name ("jarvis", "the stock bot") to a git folder."""
        name = (name or "").strip()
        if not name:
            default = self.conf("default_project", "")
            return Path(default).expanduser() if default else ROOT
        p = Path(name).expanduser()
        if p.is_absolute() and p.is_dir():
            return p
        base = Path(self.conf("projects_dir", "~/side-project")).expanduser()
        want = _slug(name).replace("-", "")
        candidates = [d for d in (base.iterdir() if base.is_dir() else []) if d.is_dir() and (d / ".git").exists()]
        for d in candidates:
            if _slug(d.name).replace("-", "") == want:
                return d
        for d in candidates:
            if want and want in _slug(d.name).replace("-", ""):
                return d
        if want in ("jarvis", "this", "yourself", "you"):
            return ROOT
        raise ValueError(f"No project called {name!r} in {base}.")

    def find(self, ref: str) -> AgentState | None:
        """By id ("A-03", "3") or by words from its title."""
        ref = (ref or "").strip().upper()
        with self._lock:
            if not ref and self.agents:
                waiting = [a for a in self.agents if a.status == "awaiting"]
                return (waiting or self.agents)[-1]
            m = re.search(r"(\d+)", ref)
            if m:
                aid = f"A-{int(m.group(1)):02d}"
                for a in self.agents:
                    if a.id == aid:
                        return a
            for a in reversed(self.agents):
                if ref and ref in a.title.upper():
                    return a
        return None

    # --- the HUD -----------------------------------------------------------------------

    def publish(self, force: bool = True) -> None:
        """Send the board to the HUD, at most about five times a second while agents stream."""
        now = time.time()
        if not force and now - self._last_publish < 0.2:
            if not self._pending:
                self._pending = True
                threading.Timer(0.25, self._flush).start()
            return
        self._last_publish = now
        with self._lock:
            agents = [a.public() for a in self.agents[-MAX_SHOWN:]]
            done = self._done.get(date.today().isoformat(), 0)
        self._emit("agents", {"open": self.open, "agents": agents, "done_today": done})

    def _flush(self) -> None:
        self._pending = False
        self.publish()

    def show(self, open_: bool = True) -> None:
        self.open = open_
        self.publish()

    # --- lifecycle -----------------------------------------------------------------------

    def propose(self, brief: str, title: str = "", project: str = "") -> AgentState:
        brief = " ".join((brief or "").split()).lstrip("-").strip()
        if not brief:
            raise ValueError("The brief is empty.")
        folder = self.resolve_project(project)
        _git(folder, "rev-parse", "--git-dir")
        with self._lock:
            self._n += 1
            aid = f"A-{self._n:02d}"
            title = (title or " ".join(brief.split()[:3])).upper()[:28]
            a = AgentState(id=aid, title=title, brief=brief, repo=folder.name.upper(), folder=str(folder),
                           branch=f"jarvis/{_slug(title)}-{self._n:02d}")
            self.agents.append(a)
            self._prune()
        self.show(True)
        return a

    def _prune(self) -> None:
        """Keep the board to six: drop the oldest finished agents first."""
        while len(self.agents) > MAX_SHOWN:
            old = next((a for a in self.agents if a.status in ("done", "failed", "stopped")), None)
            if not old:
                break
            self.agents.remove(old)

    def approve(self, ref: str = "") -> list[AgentState]:
        with self._lock:
            if ref.strip().lower() in ("all", "everything", "every"):
                picked = [a for a in self.agents if a.status == "awaiting"]
            else:
                one = self.find(ref)
                picked = [one] if one and one.status == "awaiting" else []
            for a in picked:
                a.status = "queued"
        self._fill()
        self.publish()
        return picked

    def cancel(self, ref: str = "") -> AgentState | None:
        a = self.find(ref)
        if not a:
            return None
        proc = self.procs.get(a.id)
        with self._lock:
            if a.status == "awaiting":
                self.agents.remove(a)
            elif a.status in ("queued", "running"):
                a.status, a.action = "stopped", ""
                a.result = a.result or "Stopped by you."
                if a.started:
                    a.seconds = time.time() - a.started
        if proc and proc.poll() is None:
            proc.terminate()
        self.publish()
        return a

    def running(self) -> list[AgentState]:
        return [a for a in self.agents if a.status == "running"]

    def _fill(self) -> None:
        limit = int(self.conf("max_parallel", 3))
        with self._lock:
            queued = [a for a in self.agents if a.status == "queued"]
            free = max(0, limit - len(self.running()))
            starting = queued[:free]
            for a in starting:
                a.status, a.started, a.action = "running", time.time(), "Setting up the worktree"
        for a in starting:
            threading.Thread(target=self._run, args=(a,), name=f"agent-{a.id}", daemon=True).start()

    def _worktree(self, a: AgentState) -> None:
        a.base = _git(a.folder, "rev-parse", "HEAD")
        path = WORKTREES / Path(a.folder).name / a.branch.split("/", 1)[1]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
            _git(a.folder, "worktree", "prune")
        _git(a.folder, "worktree", "add", "-b", a.branch, str(path), a.base, timeout=120)
        a.worktree = str(path)

    def command(self, a: AgentState) -> list[str]:
        claude = self.claude_bin()
        if not claude:
            raise RuntimeError("Claude Code isn't installed here (no `claude` on PATH). Set agents.claude_path.")
        ship = SHIP.get(str(self.conf("ship", "pr")), SHIP["pr"])
        cmd = [claude, "-p", a.brief, "--output-format", "stream-json", "--verbose",
               "--permission-mode", str(self.conf("permission_mode", "auto")),
               "--append-system-prompt", SYSTEM.format(branch=a.branch, ship=ship),
               "--name", f"JARVIS {a.id} {a.title.title()}"]
        model = self.conf("model", "")
        if model:
            cmd += ["--model", str(model)]
        return cmd

    def _run(self, a: AgentState) -> None:
        err = ""
        try:
            self._worktree(a)
            a.action = "Starting Claude Code"
            self.publish()
            proc = subprocess.Popen(self.command(a), cwd=a.worktree, env=_env(), text=True, bufsize=1,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.procs[a.id] = proc
            tail: list[str] = []
            threading.Thread(target=lambda: tail.extend(proc.stderr or []), daemon=True).start()
            last_stat = 0.0
            for line in proc.stdout or []:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if a.status == "stopped":
                    continue
                with self._lock:
                    changed = a.apply(ev)
                if changed and a.phase in ("edit", "test", "ship") and time.time() - last_stat > 3:
                    last_stat = time.time()
                    self._diffstat(a)
                if changed or ev.get("type") == "result":
                    self.publish(force=ev.get("type") == "result")
            proc.wait()
            err = "".join(tail[-5:]).strip()
            if a.status == "running":   # no result line: it crashed or was killed
                a.status = "failed"
                a.result = err[-300:] or f"Claude Code stopped (exit {proc.returncode})."
        except Exception as exc:  # noqa: BLE001
            log.warning("agent %s failed: %s", a.id, exc)
            if a.status != "stopped":
                a.status, a.result = "failed", str(exc)[:300]
        finally:
            self.procs.pop(a.id, None)
            a.action = ""
            if a.started:
                a.seconds = time.time() - a.started
            if a.worktree:
                self._diffstat(a)
            if a.status == "done":
                key = date.today().isoformat()
                self._done[key] = self._done.get(key, 0) + 1
            self.publish()
            self._announce(a)
            self._fill()

    def _diffstat(self, a: AgentState) -> None:
        """Files and lines changed since the branch started, committed or not."""
        try:
            files, added, removed = set(), 0, 0
            for row in _git(a.worktree, "diff", "--numstat", a.base).splitlines():
                parts = row.split("\t")
                if len(parts) == 3:
                    files.add(parts[2])
                    added += int(parts[0]) if parts[0].isdigit() else 0
                    removed += int(parts[1]) if parts[1].isdigit() else 0
            for rel in _git(a.worktree, "ls-files", "--others", "--exclude-standard").splitlines():
                files.add(rel)
                try:
                    added += sum(1 for _ in open(Path(a.worktree) / rel, encoding="utf-8", errors="ignore"))
                except OSError:
                    pass
            a.files, a.added, a.removed = len(files), added, removed
        except Exception as exc:  # noqa: BLE001
            log.debug("diffstat %s: %s", a.id, exc)

    def _announce(self, a: AgentState) -> None:
        name = a.title.title()
        if a.status == "done":
            extra = f", pull request {a.pr}" if a.pr else ""
            self._say(f"{a.id}, {name}, is done{extra}.")
        elif a.status == "failed":
            self._say(f"{a.id}, {name}, failed. {a.result[:140]}")

    # --- for the voice tool --------------------------------------------------------

    def summary(self) -> str:
        with self._lock:
            if not self.agents:
                return "No coding agents yet."
            lines = []
            for a in self.agents:
                bits = [f"{a.id} {a.title.title()}: {a.status}"]
                if a.status == "running":
                    bits.append(f"phase {a.phase}, {a.action}")
                if a.files:
                    bits.append(f"{a.files} files, +{a.added} -{a.removed}")
                if a.tests:
                    bits.append(f"tests {a.tests['passed']}/{a.tests['total']}")
                if a.pr:
                    bits.append(f"PR {a.pr}")
                if a.status in ("done", "failed") and a.result:
                    bits.append(a.result[:200])
                lines.append("; ".join(bits))
            return "\n".join(lines)

    def stop_all(self) -> None:
        for a in list(self.running()):
            self.cancel(a.id)


_manager: AgentManager | None = None


def set_manager(m: AgentManager) -> None:
    global _manager
    _manager = m


def get_manager() -> AgentManager | None:
    return _manager
