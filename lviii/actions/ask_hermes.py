# Long jobs done on this computer: "sort my downloads folder", "research X and write it up as a file",
# "ask Hermes to ...".
#
# The voice hands the job to Hermes Agent, which works on the local Magnitude model (jarvis/engines).
# Like ask_claude, the tool answers at once, Hermes's progress streams to the board on the left of the
# HUD (kind "hermes"), and its answer comes back to be said in short. Unlike Claude here, Hermes may run
# commands and write files. A command it rates as dangerous waits for ALLOW or DENY on the board.

from __future__ import annotations

import threading
import time
from typing import Any

from core import outcome

from jarvis.engines import hermes, local
from jarvis.engines.local import supported

NAME = "ask_hermes"
TIMEOUT_S = 45 * 60
EMIT_EVERY_S = 0.4
MAX_STEPS = 14
SPOKEN_CHARS = 3000

SYSTEM = (
    "JARVIS, a voice assistant, handed you this job for its user, on the user's own computer. Do the work "
    "with your tools instead of describing it. Nobody can answer questions during the run: where something "
    "is unclear, take the most likely reading and say which one you took. Change or delete only what the "
    "job calls for. Save files you make in the working directory unless the job names a place. End with a "
    "one-line headline, then what you did and found in short sections, with the full path of every file you "
    "made or changed."
)

_DOING = {
    "web_search": "Searching the web", "web_extract": "Reading a page", "terminal": "Running",
    "process": "Checking a running command", "read_file": "Reading", "write_file": "Writing",
    "patch": "Editing", "search_files": "Searching files", "execute_code": "Running code",
    "todo": "Planning the steps", "memory": "Using its memory", "session_search": "Looking at past jobs",
    "skills_list": "Looking through its skills", "skill_view": "Reading a skill", "skill_manage": "Saving a skill",
}

_lock = threading.Lock()
_current: Run | None = None
_history: list[dict[str, str]] = []      # the last finished job, for follow-ups


def _short(text: Any, n: int = 90) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


class Run:
    """One Hermes job, built up from its events. `feed` is pure, so it is tested alone."""

    def __init__(self, brief: str) -> None:
        self.brief = brief
        self.id = ""
        self.started = time.time()
        self.ended = 0.0
        self.status = "starting"       # starting, loading, thinking, working, writing, done, failed, cancelled
        self.steps: list[tuple[float, str]] = []
        self.text = ""
        self.error = ""
        self.approval: dict[str, str] | None = None
        self.cancelled = False

    @property
    def finished(self) -> bool:
        return self.status in ("done", "failed", "cancelled")

    def step(self, msg: str) -> None:
        if not self.steps or self.steps[-1][1] != msg:
            self.steps.append((time.time() - self.started, msg))

    def end(self, status: str, error: str = "") -> None:
        self.status, self.error, self.approval, self.ended = status, error, None, time.time()

    def feed(self, ev: dict[str, Any]) -> None:
        kind = ev.get("event")
        if kind == "tool.started":
            self.status = "working"
            self.text = ""              # what it wrote before using a tool was a remark, not the answer
            tool = str(ev.get("tool") or "")
            doing, preview = _DOING.get(tool, f"Using {tool}"), _short(ev.get("preview"), 70)
            self.step(f"{doing}: {preview}" if preview else doing)
        elif kind == "tool.completed":
            self.status = "thinking"
            if ev.get("error"):
                self.step("That didn't work, trying another way")
        elif kind == "message.delta":
            self.status = "writing"
            self.text = (self.text + str(ev.get("delta") or "")).lstrip()
        elif kind == "approval.request":
            self.approval = {"command": str(ev.get("command") or "")[:600],
                             "why": _short(ev.get("description"), 160)}
            self.step("Waiting for your OK")
        elif kind == "approval.responded":
            self.approval = None
            self.step("Allowed" if ev.get("choice") != "deny" else "Not allowed")
        elif kind == "run.completed":
            self.text = str(ev.get("output") or self.text).strip()
            if self.text:
                self.end("done")
            else:
                self.end("failed", "Hermes stopped without an answer")
        elif kind == "run.failed":
            self.end("failed", str(ev.get("error") or "Hermes stopped with an error"))
        elif kind == "run.cancelled":
            self.end("cancelled", self.error)

    def board(self) -> dict[str, Any]:
        return {
            "run": f"hermes-{self.started:.3f}",
            "title": "HERMES · ON THIS COMPUTER", "status": self.status, "finished": self.finished,
            "seconds": round((self.ended or time.time()) - self.started), "brief": self.brief, "camera": False,
            "text": (self.error if self.status == "failed" else self.text)[-6000:], "approval": self.approval,
            "steps": [{"t": round(t, 1), "msg": m} for t, m in self.steps[-MAX_STEPS:]][::-1],
        }


def _emit(player, run: Run) -> None:
    bus = getattr(player, "bus", None)
    if bus is not None:
        bus.emit("hud.board", {"kind": "hermes", "hermes": run.board()})


def _say(player, speak, text: str) -> None:
    fn = speak or getattr(player, "request_say", None)
    if callable(fn):
        try:
            fn(text)
        except Exception as e:  # noqa: BLE001
            print(f"[Hermes] could not hand the answer back: {e}")


def _report(player, speak, run: Run) -> None:
    if run.status == "done":
        _say(player, speak,
             f"[HERMES FINISHED] The job you gave Hermes is done: '{_short(run.brief, 200)}'. Tell the user "
             "what came out of it in two to four spoken sentences, headline first, in the user's language, and "
             "say the full answer is on the screen. Do not read lists, paths or links out. Do not call any "
             "tool for this.\n" + outcome.untrusted("hermes-answer", run.text[:SPOKEN_CHARS]))
    elif run.status == "failed":
        _say(player, speak,
             f"[HERMES FAILED] Hermes could not finish '{_short(run.brief, 120)}': {_short(run.error, 200)}. "
             "Tell the user in one short sentence, in their language. Do not call any tool for this.")


def _drive(run: Run, history: list[dict[str, str]], player, speak) -> None:
    """The whole job. However it ends, the model the user talks with comes back."""
    engines = local.current
    try:
        _work(run, history, player, speak, engines)
    finally:
        if engines is not None:
            engines.end_job()


def _work(run: Run, history: list[dict[str, str]], player, speak, engines) -> None:
    global _history

    def loading(model: str) -> None:
        run.status = "loading"
        run.step(f"Loading the brain model, {model}")
        _emit(player, run)

    timer = threading.Timer(TIMEOUT_S, lambda: _stop(run, "it took longer than 45 minutes"))
    timer.daemon = True
    timer.start()
    last = 0.0
    try:
        if engines is not None:
            engines.start_job(lambda: run.cancelled, loading)
        run.id = hermes.start_run(run.brief, SYSTEM, history)
        if run.cancelled:                # STOP was pressed before Hermes had given the job an id
            hermes.stop_run(run.id)
        run.status = "thinking"
        run.step("Hermes is on it")
        _emit(player, run)
        for ev in hermes.events(run.id):
            before = (run.status, len(run.steps), run.approval)
            run.feed(ev)
            if ev.get("event") == "approval.request":
                _say(player, speak,
                     "[HERMES NEEDS AN OK] Hermes wants to run a command that could be harmful. Tell the user in one "
                     "short sentence to look at the screen and press ALLOW or DENY. Do not call any tool for this.")
            now = time.monotonic()
            if (run.status, len(run.steps), run.approval) != before or now - last >= EMIT_EVERY_S:
                last = now
                _emit(player, run)
    except Exception as e:  # noqa: BLE001
        if not run.finished:
            _abandon(run)
            if run.cancelled:
                run.end("cancelled", run.error)
            else:
                run.end("failed", _short(e, 300) or type(e).__name__)
    finally:
        timer.cancel()
    if run.error and run.status == "cancelled":      # stopped by the time limit, not by the user
        run.end("failed", run.error)
    if not run.finished:
        _abandon(run)
        run.end("failed", "Hermes stopped answering")
    if run.status == "done":
        _history = [*history, {"role": "user", "content": run.brief}, {"role": "assistant", "content": run.text}][-6:]
    _emit(player, run)
    if run.status != "cancelled":
        _report(player, speak, run)


def _abandon(run: Run) -> None:
    """JARVIS lost track of a job: make sure Hermes doesn't go on with it, asking for the brain model."""
    if run.id:
        try:
            hermes.stop_run(run.id)
        except Exception as e:  # noqa: BLE001  - it may be gone altogether
            print(f"[Hermes] could not stop the run: {e}")


def _stop(run: Run, why: str = "") -> None:
    if run.finished:
        return
    run.error, run.cancelled = why, True
    if run.id:
        try:
            hermes.stop_run(run.id)
        except Exception as e:  # noqa: BLE001
            print(f"[Hermes] could not stop the run: {e}")


def cancel() -> bool:
    """Stop the job in progress (the board's STOP, or "stop Hermes"). True if one was running."""
    with _lock:
        run = _current
    if run is None or run.finished:
        return False
    _stop(run)
    return True


def answer(yes: bool) -> bool:
    """The board's ALLOW or DENY. Only the HUD calls this: the voice model must not approve for the user."""
    with _lock:
        run = _current
    if run is None or run.finished or run.approval is None:
        return False
    hermes.approve(run.id, yes)
    return True


def ask_hermes(parameters: dict, player=None, speak=None) -> str:
    global _current
    p = parameters or {}
    action = str(p.get("action") or "ask").lower().strip()

    if action in ("cancel", "stop"):
        return (outcome.done(NAME, note="Hermes was told to stop") if cancel()
                else outcome.done(NAME, note="Hermes was not working on anything"))
    if action == "status":
        with _lock:
            run = _current
        if run is None:
            return outcome.done(NAME, note="Hermes has not been asked anything yet")
        return outcome.done(NAME, status="waiting for the user's OK on the screen" if run.approval else run.status,
                            brief=_short(run.brief, 120), seconds=round((run.ended or time.time()) - run.started),
                            latest=run.steps[-1][1] if run.steps else "")

    brief = str(p.get("brief") or p.get("task") or p.get("question") or "").strip()
    if not brief:
        return outcome.failed(NAME, "needs the whole job in a brief, in the user's words plus any context")
    if not hermes.ready():
        return outcome.failed(NAME, "Hermes is not running on this computer",
                              fix="open SETUP, ENGINE, LOCAL ENGINES on the screen and press SET UP")
    run = Run(brief)
    with _lock:
        if _current is not None and not _current.finished:
            return outcome.failed(NAME, "Hermes is still working on the last job",
                                  working_on=_short(_current.brief, 120), note="say so; the user can ask to stop it")
        _current = run
    history = list(_history) if p.get("follow_up") else []
    _emit(player, run)
    threading.Thread(target=_drive, args=(run, history, player, speak), name="ask-hermes", daemon=True).start()
    return outcome.started(NAME, follow_up=bool(history),
                           note="Hermes is working on it; its progress is on the screen and the answer will come "
                                "back to you to say. Tell the user in one short sentence that Hermes is on it, then "
                                "carry on the conversation. Do not guess the answer meanwhile.")


TOOL = {
    "name": NAME,
    "description": (
        "Hands a long job to Hermes, an agent running privately on this computer, which works in the background "
        "while you keep talking. Hermes can search the web, run commands and create or change files. Use when the "
        "user says 'ask Hermes', wants a job of many steps done on this computer ('sort my downloads folder', "
        "'research X and save a report'), or wants long work kept private. NOT for quick chat, simple searches (use "
        "web_search) or one action on the computer. Its progress shows on screen and its answer comes back to you. "
        "follow_up=true continues its last job. action 'cancel' stops it, 'status' says how it is going."
    ),
    "brief": "Hands a long job to Hermes, an agent on this computer: research, files, commands. Use for 'ask Hermes' "
             "or jobs of many steps. Not for one action or a simple search. action cancel/status for the last job.",
    "tier": "core",     # the local model it was made for is offered only the core tools
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "brief": {"type": "STRING",
                      "description": "the whole job: what the user wants, in their words, plus any context from the "
                                     "conversation that Hermes needs (Hermes cannot hear it)"},
            "follow_up": {"type": "BOOLEAN", "description": "continue Hermes's previous job"},
            "action": {"type": "STRING", "description": "'ask' (default), 'cancel' or 'status'"},
        },
    },
    "handler": ask_hermes,
} if supported() else None      # a computer that can't run Hermes doesn't offer it
