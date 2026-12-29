"""Which local model answers a request right now, and how hard it thinks.

Magnitude holds one model at a time. While Hermes works on a different one (the BRAIN), voice and side
requests go to that model too: asking for the TALKING model would throw the brain out mid-job. The
provider (lviii/providers/llm_openai.py) asks here on every request, so a swap needs no new voice
session and the conversation is kept. LocalEngines (local.py) is the only one that changes this.
"""

from __future__ import annotations

import asyncio
import re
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
efforts: dict[str, str] = {}             # model -> how hard it thinks when the user talks with it, as chosen
known: dict[str, dict[str, Any]] = {}   # what Magnitude says each model can do (magnitude.abilities)
on_ignored: Callable[[str, str], None] | None = None    # told (model, effort) when a model refuses one

facts: dict[str, dict[str, int]] = {}   # model -> {"context": tokens it is served with, "params": its size}
moved: dict[str, str] = {}              # a talking model the user left -> the one chosen instead
voice: dict[str, str] = {}              # parts of the voice on the graphics card -> "loading", "ready", "failed"
voice_holds: dict[str, int] = {}        # bytes a part holds on the card while idle
voice_needs: dict[str, int] = {}        # bytes a part takes on the card while it speaks, beyond what it holds idle

blocked = ""                            # why no model is loaded, when asking again would only fail again
_logged = False                         # the reason is in the log already
_said = False                           # and it was said out loud

_lock = threading.Lock()
_loading = 0                            # above 0, requests wait
_running = 0                            # requests Magnitude is answering


# Tools are read again by every new conversation, so a small model gets fewer. A bigger one gets all that its
# context has room for beside the instructions, notes from plugins, the conversation and a reply.
SMALL_PARAMS = 20 * 10**9
SMALL_TOOLS, SMALL_TOOL_CHARS = 20, 16_000
CONTEXT_FOR_THE_REST = 17_000           # tokens
LEAST_TOOL_CHARS = 8_000
HISTORY_CHARS = 24_000
CONTEXT_WITHOUT_HISTORY = 12_500        # tokens: the instructions, the fewest tools, notes and a reply
CHARS_PER_TOKEN = 3                     # tool descriptions are JSON, which takes more tokens than prose
USUAL_CONTEXT = 32_768                  # until Magnitude has said what the model gets


class NotLoaded(RuntimeError):
    """The talking model could not be loaded. The message is a sentence for the user."""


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


def held() -> bool:
    return _loading > 0


@contextmanager
def using(base: str) -> Iterator[None]:
    """Around one request, so that nothing which stops the model happens during a reply."""
    global _running
    ours = base == BASE_URL
    with _lock:
        _running += ours
    try:
        yield
    finally:
        with _lock:
            _running -= ours


def working() -> bool:
    """JARVIS itself keeps the graphics card busy: a load, a reply, or the voice being loaded."""
    return _running > 0 or _loading > 0 or bool(stand_in) or "loading" in voice.values()


def quiet(timeout: float, stop: Callable[[], Any]) -> bool:
    """Wait for the replies still running. False when they don't end in time."""
    end = time.monotonic() + timeout
    while _running > 0:
        if time.monotonic() > end or stop():
            return False
        time.sleep(0.1)
    return True


def chosen(old: str, new: str) -> None:
    """The talking model changed. A voice session from before still asks for the old one, which would make
    Magnitude swap back."""
    moved.pop(new, None)
    for k in moved:
        moved[k] = new
    if old and old != new:
        moved[old] = new


def talking_effort(model: str) -> str:
    """The effort chosen for this model, otherwise no thinking, otherwise the model's own default."""
    can, effort = known.get(model), efforts.get(model, "")
    if can is None:                     # not read yet: ask, and the provider copes with a refusal
        return effort or "none"
    if effort in can["efforts"]:
        return effort
    return "none" if "none" in can["efforts"] else ""


def side_effort(model: str) -> str:
    """For summaries and other side work: as chosen, otherwise the least this model can do. At its own level
    a thinking model takes longer over a summary than JARVIS waits for one when it closes."""
    can = known.get(model)
    least = talking_effort(model)
    if least or can is None:
        return least
    return next((e for e in ("minimal", "low") if e in can["efforts"]), "")


def _size_in_name(model: str) -> int:
    """"Qwen4-35B-A3B" -> 35 billion: the whole model, not the part that is active."""
    m = re.search(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)b(?![a-z0-9])", model.lower())
    return int(float(m[1]) * 10**9) if m else 0


def _context(model: str) -> int:
    return (facts.get(moved.get(model, model)) or {}).get("context") or USUAL_CONTEXT


def history_chars(model: str) -> int:
    """How much of the conversation goes along: less where the context is under 20K."""
    return min(HISTORY_CHARS, max(6_000, (_context(model) - CONTEXT_WITHOUT_HISTORY) * CHARS_PER_TOKEN))


def tool_limits(model: str, tools: int | None = None, chars: int | None = None) -> tuple[int | None, int]:
    """(most tools, most characters of them) for a model of Magnitude's. None means any number. `tools` and
    `chars` are the user's own limits. They win, but never past what the context has room for."""
    model = moved.get(model, model)
    fact = facts.get(model) or {}
    room = max((_context(model) - CONTEXT_FOR_THE_REST) * CHARS_PER_TOKEN, LEAST_TOOL_CHARS)
    if tools or chars:
        return tools, min(room, chars or room)
    if (fact.get("params") or _size_in_name(model)) < SMALL_PARAMS:     # also when the size isn't known
        return SMALL_TOOLS, min(room, SMALL_TOOL_CHARS)
    return None, room


def _is_ollama_here(base: str) -> bool:
    return base.startswith(("http://127.0.0.1:11434", "http://localhost:11434"))


def target(base: str, model: str, spoken: bool) -> Target:
    """Where this request goes. Services other than Magnitude and this computer's Ollama are never touched."""
    brain = stand_in
    if brain and (base == BASE_URL or _is_ollama_here(base)):
        return Target(BASE_URL, brain, talking_effort(brain), True, bool((known.get(brain) or {}).get("sees")))
    if base != BASE_URL:
        return Target(base, model, "")
    model = moved.get(model, model)
    return Target(base, model, talking_effort(model) if spoken else side_effort(model))


def block(reason: str, logged: bool = False) -> None:
    """A load failed, and another try would fail the same way. `logged`: the console has the reason already."""
    global blocked, _logged, _said
    blocked, _logged, _said = reason, logged, False


def first_refusal() -> bool:
    """Whether the reason still has to be logged: once for each failed load, not for each sentence heard."""
    global _logged
    first, _logged = not _logged, True
    return first


def worth_saying(typed: bool) -> bool:
    """Whether to give the reason now. Someone who typed always gets it; speech gets it once for each failed
    load, and after that it is on the card."""
    global _said
    first, _said = not _said, True
    return typed or first


def deaf(base: str) -> bool:
    """Speech would only be told again that no model is loaded."""
    return bool(blocked) and _said and not stand_in and not held() and base == BASE_URL


def _refuse(base: str) -> None:
    """A request now would make Magnitude try the same load again."""
    if blocked and not stand_in and base == BASE_URL:
        raise NotLoaded(blocked)


def _must_wait(base: str) -> bool:
    return _loading > 0 and (base == BASE_URL or _is_ollama_here(base))


async def ready(base: str) -> None:
    end = time.monotonic() + LONGEST_WAIT_S
    while _must_wait(base):
        if time.monotonic() > end:
            raise RuntimeError(STILL_LOADING)
        await asyncio.sleep(0.2)
    _refuse(base)


def ready_sync(base: str, timeout: float) -> None:
    end = time.monotonic() + timeout
    while _must_wait(base):
        if time.monotonic() > end:
            raise RuntimeError(STILL_LOADING)
        time.sleep(0.2)
    _refuse(base)


def patient(base: str) -> bool:
    """A reply from here can be silent for long: a model loading, a big one reading, or one thinking."""
    return base == BASE_URL or (_is_ollama_here(base) and (stand_in != "" or _loading > 0))
