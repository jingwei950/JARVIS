"""Which local model answers a request right now, and how hard it thinks.

Magnitude holds one model at a time. While Hermes works on a different one (the BRAIN), voice and side
requests go to that model too: asking for the TALKING model would throw the brain out mid-job. The
provider (lviii/providers/llm_openai.py) asks here on every request, so a swap needs no new voice
session and the conversation is kept. LocalEngines (local.py) is the only one that changes this.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from .magnitude import BASE_URL

# A load may take 10 minutes; a request gives up a little after that.
LONGEST_WAIT_S = 11 * 60
STILL_LOADING = "the model is still loading"

stand_in = ""                           # the brain, while it answers for the talking model too
effort = ""                             # THINKING chosen for TALKING; "" means the default
known: dict[str, dict[str, Any]] = {}   # what Magnitude says each model can do (magnitude.abilities)
on_ignored: Callable[[str, str], None] | None = None    # told (model, effort) when a model refuses one

_lock = threading.Lock()
_loading = 0                            # above 0, requests wait


@dataclass(frozen=True)
class Target:
    base: str
    model: str
    effort: str         # reasoning_effort to send, "" to leave it out
    stand_in: bool = False
    sees: bool = True   # only known, and only asked, for a stand-in


@contextmanager
def hold() -> Iterator[None]:
    """Requests wait while a model loads: one sent now would make Magnitude swap back. May be nested."""
    global _loading
    with _lock:
        _loading += 1
    try:
        yield
    finally:
        with _lock:
            _loading -= 1


def talking_effort(model: str) -> str:
    """The chosen effort where the model has it, otherwise no thinking, otherwise the model's own default."""
    can = known.get(model)
    if can is None:                     # not read yet: ask, and the provider copes with a refusal
        return effort or "none"
    if effort in can["efforts"]:
        return effort
    return "none" if "none" in can["efforts"] else ""


def _is_ollama_here(base: str) -> bool:
    return base.startswith(("http://127.0.0.1:11434", "http://localhost:11434"))


def target(base: str, model: str, spoken: bool) -> Target:
    """Where this request goes. Services other than Magnitude and this computer's Ollama are never touched."""
    brain = stand_in
    if brain and (base == BASE_URL or _is_ollama_here(base)):
        return Target(BASE_URL, brain, talking_effort(brain), True, bool((known.get(brain) or {}).get("sees")))
    if base != BASE_URL:
        return Target(base, model, "")
    # Side work thinks as the model likes, unless the user chose an effort.
    return Target(base, model, talking_effort(model) if spoken or effort else "")


def _must_wait(base: str) -> bool:
    return _loading > 0 and (base == BASE_URL or _is_ollama_here(base))


async def ready(base: str) -> None:
    end = time.monotonic() + LONGEST_WAIT_S
    while _must_wait(base):
        if time.monotonic() > end:
            raise RuntimeError(STILL_LOADING)
        await asyncio.sleep(0.2)


def ready_sync(base: str, timeout: float) -> None:
    end = time.monotonic() + timeout
    while _must_wait(base):
        if time.monotonic() > end:
            raise RuntimeError(STILL_LOADING)
        time.sleep(0.2)


def patient(base: str) -> bool:
    """A reply from here can be silent for long: a model loading, a big one reading, or one thinking."""
    return base == BASE_URL or (_is_ollama_here(base) and (stand_in != "" or _loading > 0))
