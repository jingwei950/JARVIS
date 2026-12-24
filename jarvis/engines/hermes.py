"""Hermes Agent (Nous Research): an agent with its own tools, for long jobs done on this computer.

JARVIS installs it into a Python environment of its own under ~/.jarvis/hermes, points it at the
Magnitude model, and talks to its API server: start a run, follow its events, approve or stop it.
Hermes keeps its memory and skills in ~/.jarvis/hermes/home, apart from any Hermes the user has.

It may use the terminal and write files. Commands Hermes itself rates as dangerous (deleting folders,
changing disks...) wait for the user's ALLOW on the HUD. Its messaging, scheduling and speech stay
off, since JARVIS does those.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import yaml

from . import magnitude
from .process import HOME, WINDOWS, EngineError, Helper, run

VERSION = "0.19.0"
PACKAGES = (f"hermes-agent=={VERSION}", "aiohttp==3.14.1", "ddgs>=9,<10")  # aiohttp serves the API; ddgs: web search
PORT = 8642
URL = f"http://127.0.0.1:{PORT}"
MIN_CONTEXT = 64_000                 # Hermes refuses to work with less
APPROVAL_SECONDS = 300
TOOLSETS = ["web", "terminal", "file", "code_execution", "skills", "memory", "todo", "session_search"]

ROOT = HOME / "hermes"
VENV = ROOT / "venv"
DATA = ROOT / "home"
WORK = ROOT / "work"

helper = Helper("Hermes", f"{URL}/health")

# Cloud keys and bot tokens in JARVIS's environment are not for Hermes: it would switch those
# services on by itself.
_PRIVATE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIALS)", re.I)


def _bin(name: str) -> Path:
    return VENV / "Scripts" / f"{name}.exe" if WINDOWS else VENV / "bin" / name


def installed() -> bool:
    return (ROOT / f"installed-{VERSION}").is_file() and _bin("hermes").is_file()


def install() -> None:
    """A private environment, so Hermes's hundred-odd packages never touch JARVIS's own."""
    if installed():
        return
    shutil.rmtree(VENV, ignore_errors=True)
    ROOT.mkdir(parents=True, exist_ok=True)
    if (3, 11) <= sys.version_info[:2] < (3, 14):
        run([sys.executable, "-m", "venv", str(VENV)], 300)
        run([str(_bin("python")), "-m", "pip", "install", "--disable-pip-version-check", *PACKAGES], 30 * 60)
    else:
        uv = shutil.which("uv")
        if not uv:
            raise EngineError(f"Hermes needs Python 3.11 to 3.13 and JARVIS runs on {sys.version_info[0]}."
                              f"{sys.version_info[1]}. Install uv (pip install uv) and try again.")
        run([uv, "venv", "--python", "3.12", str(VENV)], 600)
        run([uv, "pip", "install", "--python", str(_bin("python")), *PACKAGES], 30 * 60)
    (ROOT / f"installed-{VERSION}").write_text("", "utf-8")


# --- its settings --------------------------------------------------------------------------------


def key() -> str:
    """The password for Hermes's API, made once and kept only on this computer."""
    path = ROOT / "api-key"
    try:
        found = path.read_text("utf-8").strip()
        if found:
            return found
    except OSError:
        pass
    ROOT.mkdir(parents=True, exist_ok=True)
    made = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(made)
    return made


def configure(model_id: str, context: int = 0, effort: str = "") -> bool:
    """Point Hermes at the model. An empty effort leaves the thinking to the model's own default.
    Keeps settings JARVIS doesn't manage. True when something changed."""
    path = DATA / "config.yaml"
    try:
        old = yaml.safe_load(path.read_text("utf-8")) or {}
    except (OSError, yaml.YAMLError):
        old = {}
    old = old if isinstance(old, dict) else {}
    conf = json.loads(json.dumps(old, default=str))
    conf.setdefault("providers", {})["magnitude"] = {
        "name": "Magnitude", "base_url": magnitude.BASE_URL, "api_key": "local", "transport": "chat_completions"}
    conf["model"] = {"provider": "custom:magnitude", "default": model_id,
                     "context_length": max(context, MIN_CONTEXT)}
    conf.get("agent", {}).pop("reasoning_effort", None)
    if effort:
        conf.setdefault("agent", {})["reasoning_effort"] = effort
    conf.setdefault("platform_toolsets", {})["api_server"] = list(TOOLSETS)
    conf.setdefault("approvals", {}).update({"mode": "manual", "timeout": APPROVAL_SECONDS})
    conf.setdefault("terminal", {})["cwd"] = str(WORK)
    conf.setdefault("web", {})["backend"] = "ddgs"
    WORK.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    if conf == old:
        return False
    path.write_text(yaml.safe_dump(conf, sort_keys=False, allow_unicode=True), "utf-8")
    return True


def environment() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not _PRIVATE.search(k) and not k.startswith(("HERMES_", "API_SERVER_"))}
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.pop("VIRTUAL_ENV", None)
    return {**env, "HERMES_HOME": str(DATA), "API_SERVER_ENABLED": "true", "API_SERVER_HOST": "127.0.0.1",
            "API_SERVER_PORT": str(PORT), "API_SERVER_KEY": key(), "PYTHONUTF8": "1", "NO_PROXY": _no_proxy()}


def _no_proxy() -> str:
    have = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    return ",".join(x for x in (have, "127.0.0.1", "localhost") if x)


def start(cancelled=lambda: False) -> None:
    if not installed():
        raise EngineError("Hermes is not installed yet.")
    if helper.healthy() and not helper.ours:
        raise EngineError(f"Another program is using port {PORT} (a Hermes of your own?). Close it and try again.")
    helper.start([str(_bin("hermes")), "gateway", "run", "--external-supervisor"], env=environment(), cwd=WORK,
                 timeout=120, cancelled=cancelled)


def lacks_shell() -> bool:
    """On Windows, Hermes runs its commands in Git's bash. The PC that cloned JARVIS has it."""
    return WINDOWS and not shutil.which("git") and not os.environ.get("HERMES_GIT_BASH_PATH")


def ready() -> bool:
    return helper.ours and helper.healthy()


# --- running a job -------------------------------------------------------------------------------


def _client(read: float | None = 30.0) -> httpx.Client:
    # trust_env off: a machine-wide proxy must not be asked for 127.0.0.1.
    return httpx.Client(base_url=URL, headers={"Authorization": f"Bearer {key()}"}, trust_env=False,
                        timeout=httpx.Timeout(30.0, read=read))


def _checked(r: httpx.Response) -> dict[str, Any]:
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400:
        err = body.get("error") if isinstance(body, dict) else None
        why = err.get("message") if isinstance(err, dict) else err
        raise EngineError(str(why or f"Hermes said {r.status_code}"))
    return body


def start_run(job: str, instructions: str = "", history: list[dict[str, str]] | None = None) -> str:
    body: dict[str, Any] = {"input": job}
    if instructions:
        body["instructions"] = instructions
    if history:
        body["conversation_history"] = history
    with _client() as c:
        return str(_checked(c.post("/v1/runs", json=body))["run_id"])


def events(run_id: str) -> Iterator[dict[str, Any]]:
    """What happens in a run, as it happens, until it ends. Hermes sends a keepalive while it is quiet."""
    with _client(read=120.0) as c, c.stream("GET", f"/v1/runs/{run_id}/events") as r:
        if r.status_code >= 400:
            r.read()
            _checked(r)
        for line in r.iter_lines():
            if line.startswith("data:"):
                try:
                    ev = json.loads(line[5:])
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    yield ev


def approve(run_id: str, yes: bool) -> None:
    with _client() as c:
        _checked(c.post(f"/v1/runs/{run_id}/approval", json={"choice": "once" if yes else "deny"}))


def stop_run(run_id: str) -> None:
    with _client() as c:
        _checked(c.post(f"/v1/runs/{run_id}/stop"))
