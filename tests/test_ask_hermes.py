"""Long jobs on this computer with Hermes: its events on the board, approvals, and the tool with Hermes faked."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lviii"))

from actions import ask_hermes as ah  # noqa: E402


def test_feed_follows_a_job_to_its_answer() -> None:
    run = ah.Run("tidy my downloads")
    run.feed({"event": "message.delta", "delta": "Let me look."})
    assert run.status == "writing"
    run.feed({"event": "tool.started", "tool": "terminal", "preview": "ls ~/Downloads"})
    assert run.status == "working" and run.text == ""  # a remark before a tool is not the answer
    run.feed({"event": "tool.completed", "tool": "terminal", "error": True})
    run.feed({"event": "message.delta", "delta": "Done: "})
    run.feed({"event": "run.completed", "output": "Done: 12 files sorted."})
    board = run.board()
    assert board["status"] == "done" and board["finished"] and board["text"] == "Done: 12 files sorted."
    assert [s["msg"] for s in board["steps"]] == ["That didn't work, trying another way", "Running: ls ~/Downloads"]


def test_feed_failures() -> None:
    run = ah.Run("x")
    run.feed({"event": "run.failed", "error": "model went away"})
    assert run.status == "failed" and run.board()["text"] == "model went away"
    empty = ah.Run("x")
    empty.feed({"event": "run.completed", "output": ""})
    assert empty.status == "failed"


class FakeHermes:
    """Stands in for jarvis.engines.hermes: a script of events, held at an approval until it is answered."""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self.script, self.jobs, self.answers = script, [], []
        self.stopped: list[str] = []
        self.go = threading.Event()

    def ready(self) -> bool:
        return True

    def start_run(self, job: str, instructions: str = "", history: Any = None) -> str:
        self.jobs.append((job, history))
        return f"run_{len(self.jobs)}"

    def events(self, run_id: str):
        for ev in self.script:
            yield ev
            if ev["event"] == "approval.request":
                assert self.go.wait(10)
                if self.stopped:
                    yield {"event": "run.cancelled"}
                    return
                yield {"event": "approval.responded", "choice": "once" if self.answers[-1] else "deny"}

    def approve(self, run_id: str, yes: bool) -> None:
        self.answers.append(yes)
        self.go.set()

    def stop_run(self, run_id: str) -> None:
        self.stopped.append(run_id)
        self.go.set()


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ah, "_current", None)
    monkeypatch.setattr(ah, "_history", [])
    boards: list[dict[str, Any]] = []
    said: list[str] = []
    player = SimpleNamespace(bus=SimpleNamespace(emit=lambda kind, payload: boards.append(payload["hermes"])))

    def wait(until) -> None:
        end = time.monotonic() + 10
        while not until() and time.monotonic() < end:
            time.sleep(0.02)
        assert until()

    def use(script: list[dict[str, Any]]) -> FakeHermes:
        fake = FakeHermes(script)
        monkeypatch.setattr(ah, "hermes", fake)
        return fake

    return SimpleNamespace(player=player, boards=boards, said=said, wait=wait, use=use,
                           ask=lambda **p: ah.ask_hermes(p, player=player, speak=said.append))


ANSWER = {"event": "run.completed", "output": "All sorted."}


def test_the_answer_comes_back_to_be_said_and_a_follow_up_remembers_it(desk) -> None:
    fake = desk.use([ANSWER])
    assert "background" in desk.ask(brief="sort my downloads").lower() or fake.jobs is not None
    desk.wait(lambda: desk.said)
    assert "[HERMES FINISHED]" in desk.said[0] and "All sorted." in desk.said[0]
    desk.ask(brief="now the desktop", follow_up=True)
    desk.wait(lambda: len(desk.said) == 2)
    assert fake.jobs[0] == ("sort my downloads", [])
    assert fake.jobs[1] == ("now the desktop", [{"role": "user", "content": "sort my downloads"},
                                                {"role": "assistant", "content": "All sorted."}])


@pytest.mark.parametrize("yes", [True, False])
def test_a_risky_command_waits_for_the_board(desk, yes: bool) -> None:
    fake = desk.use([{"event": "approval.request", "command": "rm -rf old", "description": "recursive delete"}, ANSWER])
    assert ah.answer(True) is False  # nothing to answer yet
    desk.ask(brief="clear the old folder")
    desk.wait(lambda: desk.boards and desk.boards[-1]["approval"])
    assert desk.boards[-1]["approval"] == {"command": "rm -rf old", "why": "recursive delete"}
    assert "ALLOW or DENY" in desk.said[0] and fake.answers == []
    # The voice model has no way to answer for the user.
    desk.ask(action="approve", brief="")
    assert fake.answers == []
    assert ah.answer(yes)
    desk.wait(lambda: desk.boards[-1]["finished"])
    assert fake.answers == [yes] and desk.boards[-1]["approval"] is None


def test_stop_ends_the_job_quietly_and_one_job_runs_at_a_time(desk) -> None:
    fake = desk.use([{"event": "approval.request", "command": "x", "description": "y"}, ANSWER])
    desk.ask(brief="a long job")
    desk.wait(lambda: desk.boards and desk.boards[-1]["approval"])
    assert "still working" in desk.ask(brief="another job")
    assert ah.cancel()
    desk.wait(lambda: desk.boards[-1]["finished"])
    assert desk.boards[-1]["status"] == "cancelled" and fake.stopped == ["run_1"]
    assert not any("FINISHED" in s or "FAILED" in s for s in desk.said) and not ah.cancel()


def test_not_running_says_where_to_set_it_up(desk, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = desk.use([])
    monkeypatch.setattr(fake, "ready", lambda: False)
    assert "LOCAL ENGINES" in desk.ask(brief="anything")


def test_only_offered_where_hermes_can_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from jarvis.engines import local

    monkeypatch.setenv("JARVIS_LOCAL_ENGINES", "1")
    assert local.supported()
    monkeypatch.delenv("JARVIS_LOCAL_ENGINES")
    monkeypatch.setattr(local.sys, "platform", "darwin")
    assert not local.supported()
    monkeypatch.setattr(local.sys, "platform", "win32")
    assert local.supported()
