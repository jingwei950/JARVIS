# Thinking with Claude: "think this through", "plan my week", "research X properly", "look at this
# and tell me what you make of it".
#
# Gemini Live stays the voice. For a job that needs real thinking it calls this tool, which runs the
# Claude Code CLI on this computer (`claude -p ... --output-format stream-json`), so the work is done
# on the user's own Claude plan with no API key. The tool answers at once and the conversation goes on;
# Claude's progress streams to the board on the left of the HUD (hud/src/components/Board.tsx, kind
# "claude"), and when Claude is done its answer is handed back to Gemini to say a short version of.
#
# With camera=true the current camera frame is saved next to the run and Claude is told to look at it
# (its Read tool reads images), for "look at this and think about it".
#
# Claude gets read-only tools here (reading the picture, web search, reading pages). It cannot change
# files or run commands: that is the coding agents' job, not this one.

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core import outcome

NAME = "ask_claude"
WORK_DIR = Path.home() / ".jarvis" / "claude"
TOOLS = "Read,Glob,Grep,WebSearch,WebFetch"
TIMEOUT_S = 15 * 60
EMIT_EVERY_S = 0.4            # the board is updated at most this often while text streams in
MAX_STEPS = 14
SPOKEN_CHARS = 3000           # how much of the answer Gemini is given to speak from

# Where the CLI usually lives on a Mac; an app started from Finder has a short PATH.
_CANDIDATES = (
    "~/.claude/local/claude", "~/.local/bin/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude",
    "~/.npm-global/bin/claude", "~/.bun/bin/claude",
)

SYSTEM = (
    "You are the deep-thinking half of JARVIS, a voice assistant. JARVIS's live voice (another model) "
    "handed you this job because it needs real thought: planning, research, analysis or a long answer. "
    "Work it out properly, using web search when facts could have changed. Write the answer for the "
    "screen: a one-line headline first, then the substance in short sections or bullets. No preamble, "
    "no questions back (nobody can answer them mid-run): where something is unclear, pick the most "
    "likely reading and say which one you took. The voice will read your headline and speak a short "
    "version, so put the most important thing first."
)

_lock = threading.Lock()
_current: Run | None = None
_last_session = ""            # the last finished run's Claude session, for follow-ups


def find_claude() -> str | None:
    """The claude CLI: $JARVIS_CLAUDE_BIN, then PATH, then the usual install places."""
    env = os.environ.get("JARVIS_CLAUDE_BIN", "").strip()
    if env and Path(env).expanduser().is_file():
        return str(Path(env).expanduser())
    found = shutil.which("claude")
    if found:
        return found
    for c in _CANDIDATES:
        p = Path(c).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def build_command(exe: str, brief: str, image: Path | None = None, resume: str = "",
                  model: str = "") -> list[str]:
    prompt = brief.strip()
    if image is not None:
        prompt += (f"\n\nThe user is showing you something on their desk camera. The current frame is "
                   f"the image file {image.name} in your working directory: read it first and base "
                   f"your answer on what you actually see in it.")
    cmd = [exe, "-p", prompt, "--output-format", "stream-json", "--verbose", "--include-partial-messages",
           "--allowedTools", TOOLS, "--permission-mode", "dontAsk",
           "--append-system-prompt", SYSTEM]
    if resume:
        cmd += ["--resume", resume]
    if model:
        cmd += ["--model", model]
    return cmd


def _short(text: Any, n: int = 90) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def describe_tool(name: str, args: dict[str, Any]) -> str:
    """One line for the board about what Claude is doing with a tool."""
    args = args or {}
    if name == "WebSearch":
        return f"Searching the web: {_short(args.get('query'), 70)}"
    if name == "WebFetch":
        url = str(args.get("url") or "")
        host = url.split("//", 1)[-1].split("/", 1)[0]
        return f"Reading {host or 'a page'}"
    if name == "Read":
        path = str(args.get("file_path") or "")
        if Path(path).name.startswith("camera-"):
            return "Looking at the camera picture"
        return f"Reading {Path(path).name or 'a file'}"
    if name in ("Grep", "Glob"):
        return f"Searching files: {_short(args.get('pattern'), 60)}"
    if name in ("Task", "Agent"):
        return f"Starting a helper: {_short(args.get('description'), 60)}"
    if name == "TodoWrite":
        return "Planning the steps"
    return f"Using {name}"


class Run:
    """One Claude run, built up from its stream-json lines. `feed` is pure, so it is tested alone."""

    def __init__(self, brief: str, camera: bool = False) -> None:
        self.brief = brief
        self.camera = camera
        self.started = time.time()
        self.ended = 0.0
        self.status = "starting"       # starting, thinking, working, writing, done, failed, cancelled
        self.steps: list[tuple[float, str]] = []
        self.text = ""                 # the answer as it streams; replaced by the final result
        self.result = ""
        self.error = ""
        self.session = ""
        self.model = ""
        self.cost = 0.0
        self.proc: subprocess.Popen | None = None
        self.cancelled = False

    def step(self, msg: str) -> None:
        if not self.steps or self.steps[-1][1] != msg:
            self.steps.append((time.time() - self.started, msg))

    def feed(self, ev: dict[str, Any]) -> None:
        kind = ev.get("type")
        if kind == "system":
            if ev.get("subtype") == "init":
                self.session = str(ev.get("session_id") or self.session)
                self.model = str(ev.get("model") or "")
                self.status = "thinking"
                self.step("Claude is on it")
            elif ev.get("subtype") == "api_retry":
                self.step(f"Waiting to retry ({ev.get('error') or 'busy'})")
            return
        if kind == "stream_event":
            e = ev.get("event") or {}
            if ev.get("parent_tool_use_id"):
                return
            if e.get("type") == "content_block_start":
                block = e.get("content_block") or {}
                if block.get("type") == "thinking":
                    self.status = "thinking"
                    self.step("Thinking")
                elif block.get("type") == "text":
                    if self.text and not self.text.endswith("\n"):
                        self.text += "\n\n"
            elif e.get("type") == "content_block_delta":
                d = e.get("delta") or {}
                if d.get("type") == "text_delta":
                    self.status = "writing"
                    self.text += str(d.get("text") or "")
            return
        if kind == "assistant":
            msg = ev.get("message") or {}
            for block in msg.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    self.status = "working"
                    self.step(describe_tool(str(block.get("name") or ""), block.get("input") or {}))
            return
        if kind == "result":
            self.session = str(ev.get("session_id") or self.session)
            self.cost = float(ev.get("total_cost_usd") or 0.0)
            res = str(ev.get("result") or "").strip()
            if ev.get("is_error") or str(ev.get("subtype") or "success") != "success":
                self.status = "failed"
                self.error = res or str(ev.get("subtype") or "Claude stopped with an error")
            else:
                self.status = "done"
                self.result = res or self.text.strip()
                self.text = self.result
            self.ended = time.time()

    @property
    def finished(self) -> bool:
        return self.status in ("done", "failed", "cancelled")

    def board(self) -> dict[str, Any]:
        end = self.ended or time.time()
        return {
            "title": "CLAUDE" + (f" · {self.model}" if self.model else ""),
            "run": f"claude-{self.started:.3f}",
            "status": self.status, "finished": self.finished, "seconds": round(end - self.started),
            "brief": self.brief, "camera": self.camera,
            "text": (self.error if self.status == "failed" else self.text)[-6000:],
            "steps": [{"t": round(t, 1), "msg": m} for t, m in self.steps[-MAX_STEPS:]][::-1],
        }


def _emit(player, run: Run) -> None:
    bus = getattr(player, "bus", None)
    if bus is not None:
        bus.emit("hud.board", {"kind": "claude", "claude": run.board()})


def _say(player, speak: Callable[[str], None] | None, text: str) -> None:
    fn = speak or getattr(player, "request_say", None)
    if callable(fn):
        try:
            fn(text)
        except Exception as e:  # noqa: BLE001
            print(f"[Claude] could not hand the answer back: {e}")


def _report(player, speak, run: Run) -> None:
    if run.status == "done":
        _say(player, speak,
             "[CLAUDE FINISHED] The deep-thinking job you gave Claude is done: "
             f"'{_short(run.brief, 200)}'. Tell the user what Claude concluded in two to four spoken "
             "sentences, headline first, in the user's language, and say the full answer is on the "
             "screen. Do not read lists or links out. Do not call any tool for this.\n"
             + outcome.untrusted("claude-answer", run.result[:SPOKEN_CHARS]))
    elif run.status == "failed":
        _say(player, speak,
             f"[CLAUDE FAILED] Claude could not finish '{_short(run.brief, 120)}': {_short(run.error, 200)}. "
             "Tell the user in one short sentence, in their language. Do not call any tool for this.")


def save_frame(img, dest: Path) -> Path | None:
    import cv2

    h, w = img.shape[:2]
    if w > 1600:
        img = cv2.resize(img, (1600, int(h * 1600 / w)), interpolation=cv2.INTER_AREA)
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest if cv2.imwrite(str(dest), img, [cv2.IMWRITE_JPEG_QUALITY, 90]) else None


def _camera_frame(player):
    from core import camera_feed

    if not getattr(player, "camera_open", False) and hasattr(player, "start_camera_stream"):
        player.start_camera_stream()
    return camera_feed.grab(timeout=8.0, full=True)


def _drive(run: Run, cmd: list[str], cwd: Path, player, speak) -> None:
    """Run the CLI, follow its stream, keep the board current, hand the answer back."""
    global _last_session
    try:
        run.proc = subprocess.Popen(cmd, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, bufsize=1, start_new_session=True)
    except OSError as e:
        run.status, run.error, run.ended = "failed", f"could not start Claude Code: {e}", time.time()
        _emit(player, run)
        _report(player, speak, run)
        return
    timer = threading.Timer(TIMEOUT_S, lambda: _stop(run, "took longer than 15 minutes"))
    timer.daemon = True
    timer.start()
    last = 0.0
    try:
        assert run.proc.stdout is not None
        for line in run.proc.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            before = (run.status, len(run.steps))
            run.feed(ev)
            now = time.monotonic()
            if (run.status, len(run.steps)) != before or now - last >= EMIT_EVERY_S or run.finished:
                last = now
                _emit(player, run)
        run.proc.wait(timeout=30)
    except Exception as e:  # noqa: BLE001
        if not run.finished:
            run.status, run.error = "failed", str(e)
    finally:
        timer.cancel()
    if not run.finished:
        err = ""
        if run.proc.stderr is not None:
            try:
                err = run.proc.stderr.read()[-400:]
            except Exception:  # noqa: BLE001
                err = ""
        if run.cancelled:
            run.status = "cancelled"
        else:
            run.status = "failed"
            run.error = run.error or _short(err, 300) or f"Claude Code exited with code {run.proc.returncode}"
        run.ended = time.time()
    if run.session and run.status == "done":
        _last_session = run.session
    _emit(player, run)
    if not run.cancelled:
        _report(player, speak, run)


def _stop(run: Run, why: str = "") -> None:
    if run.finished or run.proc is None:
        return
    if why:
        run.error = why
    else:
        run.cancelled = True
    try:
        os.killpg(run.proc.pid, signal.SIGINT)
        run.proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        try:
            run.proc.kill()
        except Exception:  # noqa: BLE001
            pass


def cancel() -> bool:
    """Stop the run in progress (the board's STOP, or "stop Claude"). True if one was running."""
    with _lock:
        run = _current
    if run is None or run.finished:
        return False
    _stop(run)
    return True


def ask_claude(parameters: dict, player=None, speak=None) -> str:
    global _current
    p = parameters or {}
    action = str(p.get("action") or "ask").lower().strip()

    if action in ("cancel", "stop"):
        return (outcome.done(NAME, note="Claude stopped") if cancel()
                else outcome.done(NAME, note="Claude was not working on anything"))
    if action == "status":
        with _lock:
            run = _current
        if run is None:
            return outcome.done(NAME, note="Claude has not been asked anything yet")
        return outcome.done(NAME, status=run.status, brief=_short(run.brief, 120),
                            seconds=round((run.ended or time.time()) - run.started),
                            latest=run.steps[-1][1] if run.steps else "")

    brief = str(p.get("brief") or p.get("task") or p.get("question") or "").strip()
    if not brief:
        return outcome.failed(NAME, "needs the whole job in a brief, in the user's words plus any context")
    with _lock:
        if _current is not None and not _current.finished:
            return outcome.failed(NAME, "Claude is still working on the last job",
                                  working_on=_short(_current.brief, 120),
                                  note="say so; the user can ask to stop it")
    exe = find_claude()
    if not exe:
        return outcome.failed(NAME, "Claude Code is not installed on this computer (no 'claude' command found)",
                              fix="install it from claude.com/claude-code and sign in once in a terminal")

    camera = bool(p.get("camera"))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    cwd = WORK_DIR / stamp
    cwd.mkdir(parents=True, exist_ok=True)
    image = None
    if camera:
        img = _camera_frame(player)
        if img is None:
            return outcome.failed(NAME, "the camera gave no picture")
        image = save_frame(img, cwd / f"camera-{stamp}.jpg")
        if image is None:
            return outcome.failed(NAME, "could not save the camera picture")

    resume = _last_session if p.get("follow_up") else ""
    cmd = build_command(exe, brief, image=image, resume=resume, model=os.environ.get("JARVIS_CLAUDE_MODEL", ""))
    run = Run(brief, camera=camera)
    if camera:
        run.step("Camera picture taken")
    with _lock:
        _current = run
    _emit(player, run)
    threading.Thread(target=_drive, args=(run, cmd, cwd, player, speak), name="ask-claude", daemon=True).start()
    return outcome.started(NAME, camera=camera, follow_up=bool(resume),
                           note="Claude is thinking it through; its progress is on the screen and the answer "
                                "will come back to you to say. Tell the user in one short sentence that Claude "
                                "is on it, then carry on the conversation. Do not guess the answer meanwhile.")


TOOL = {
    "name": NAME,
    "description": (
        "Hands a job that needs deep thinking to Claude, which works on it in the background while you keep "
        "talking. Use for planning ('plan my week / a trip / this project'), proper research ('research X "
        "properly', 'compare these options in depth'), analysis, hard reasoning, or anything that needs a long, "
        "careful answer; also when the user says 'ask Claude' or 'think about this properly'. NOT for quick chat, "
        "facts you know, simple searches (use web_search) or actions on the computer. Claude's progress shows on "
        "screen and its answer comes back to you to summarise aloud. camera=true also gives Claude the current "
        "desk camera picture, for 'look at this and think about it' / 'what do you make of this'. "
        "follow_up=true continues Claude's last job ('ask Claude to go deeper on point 2'). "
        "action 'cancel' stops it, 'status' says how it is going."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "brief": {"type": "STRING",
                      "description": "the whole job for Claude: what the user wants, in their words, plus any "
                                     "context from the conversation that Claude needs (Claude cannot hear it)"},
            "camera": {"type": "BOOLEAN", "description": "also show Claude the current camera picture"},
            "follow_up": {"type": "BOOLEAN", "description": "continue Claude's previous job"},
            "action": {"type": "STRING", "description": "'ask' (default), 'cancel' or 'status'"},
        },
    },
    "handler": ask_claude,
}
