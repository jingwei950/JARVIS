"""One helper program that JARVIS owns: start it hidden, wait until it answers, stop it with JARVIS.

A small record in ~/.jarvis/engines remembers which process JARVIS started, so a helper left behind
by a crash is recognised (and later stopped) instead of being mistaken for the user's own.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import psutil

log = logging.getLogger("jarvis.engines")

HOME = Path(os.environ.get("JARVIS_ENGINES_HOME") or Path.home() / ".jarvis")
WINDOWS = sys.platform == "win32"
MAX_LOG_BYTES = 5_000_000

# Straight to this computer: a machine-wide HTTP proxy must not be asked for 127.0.0.1.
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class EngineError(RuntimeError):
    """Something the user can act on; the message is shown on the HUD as it is."""

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.output = output    # all that a failed command printed


def hidden() -> dict[str, int]:
    """subprocess options that keep a console window from flashing up on Windows."""
    return {"creationflags": 0x08000000} if WINDOWS else {}  # CREATE_NO_WINDOW


def answers(url: str, timeout: float = 2.0) -> bool:
    try:
        with _direct.open(url, timeout=timeout) as r:
            return 200 <= r.status < 300
    except (OSError, ValueError, urllib.error.URLError):
        return False


def run(cmd: Sequence[str], timeout: float, env: Mapping[str, str] | None = None) -> str:
    """Run a command to its end and return what it printed; EngineError when it fails."""
    name = Path(cmd[0]).stem
    try:
        r = subprocess.run(list(cmd), capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           env=dict(env) if env is not None else None, **hidden())
    except subprocess.TimeoutExpired as e:
        raise EngineError(f"{name} took longer than {round(timeout / 60) or 1} minutes") from e
    except OSError as e:
        raise EngineError(f"could not run {name}: {e}") from e
    out = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0:
        output = r.stderr.decode("utf-8", "replace").strip() or out.strip()
        last = output.splitlines()[-1][:300] if output else f"exit code {r.returncode}"
        raise EngineError(f"{name} failed: {last}", output)
    return out


def memory_line() -> str:
    """What the computer's memory went to: names and sizes only."""
    held: dict[str, int] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        used = p.info["memory_info"]        # None for programs JARVIS may not look at
        if used:
            name = p.info["name"] or "?"
            held[name] = held.get(name, 0) + used.rss
    top = sorted(held.items(), key=lambda x: -x[1])[:5]
    mem = psutil.virtual_memory()
    return (f"[Engines] memory: {mem.available / 1e9:.1f} of {mem.total / 1e9:.1f} GB available. Most held by "
            + ", ".join(f"{name} {size / 1e9:.1f} GB" for name, size in top))


class Helper:
    """A long-running program, identified by the health address it serves."""

    def __init__(self, name: str, health_url: str) -> None:
        self.name = name
        self.health_url = health_url
        self.record = HOME / "engines" / f"{name}.json"
        self.log_file = HOME / "engines" / f"{name}.log"

    def healthy(self) -> bool:
        return answers(self.health_url)

    def _owned(self) -> psutil.Process | None:
        """The process JARVIS started, if it is still that same process (pids are reused)."""
        try:
            rec = json.loads(self.record.read_text("utf-8"))
            proc = psutil.Process(int(rec["pid"]))
            if abs(proc.create_time() - float(rec["created"])) < 2 and proc.status() != psutil.STATUS_ZOMBIE:
                return proc
        except (OSError, ValueError, KeyError, TypeError, psutil.Error):
            pass
        return None

    @property
    def ours(self) -> bool:
        return self._owned() is not None

    def start(self, cmd: Sequence[str], env: Mapping[str, str] | None = None, cwd: Path | None = None,
              timeout: float = 60.0, cancelled: Callable[[], bool] = lambda: False) -> None:
        """Start it unless it already answers, and return once it does."""
        if self.healthy():
            return
        proc = self._owned()
        if proc is None:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            mode = "ab" if self.log_file.exists() and self.log_file.stat().st_size < MAX_LOG_BYTES else "wb"
            with open(self.log_file, mode) as out:
                try:
                    child = subprocess.Popen(list(cmd), stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                             cwd=str(cwd) if cwd else None,
                                             env=dict(env) if env is not None else None,
                                             start_new_session=not WINDOWS, **hidden())
                except OSError as e:
                    raise EngineError(f"could not start {self.name}: {e}") from e
            try:
                proc = psutil.Process(child.pid)
                self.record.write_text(json.dumps({"pid": child.pid, "created": proc.create_time()}), "utf-8")
            except psutil.Error as e:
                raise EngineError(f"{self.name} stopped as soon as it started. {self.last_words()}") from e
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.healthy():
                return
            if cancelled():
                self.stop()
                raise EngineError("Stopped.")
            if self._owned() is None:
                raise EngineError(f"{self.name} stopped while starting. {self.last_words()}")
            time.sleep(0.4)
        self.stop()
        raise EngineError(f"{self.name} did not answer within {round(timeout)} seconds. {self.last_words()}")

    def stop(self) -> bool:
        """Stop it and everything it started, only if JARVIS started it."""
        proc = self._owned()
        self.record.unlink(missing_ok=True)
        if proc is None:
            return False
        try:
            family = [*proc.children(recursive=True), proc]
        except psutil.Error:
            family = [proc]
        for p in reversed(family):
            try:
                p.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs(family, timeout=8)
        for p in alive:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(alive, timeout=3)
        return True

    def last_words(self) -> str:
        try:
            lines = self.log_file.read_text("utf-8", "replace").strip().splitlines()
        except OSError:
            return ""
        return f"Its last line: {lines[-1].strip()[:200]}" if lines else f"Its log is {self.log_file}"
