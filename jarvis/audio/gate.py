"""Which microphone audio reaches the model.

Every mic block passes these checks in order, the same order as the old app:

1. input lock held (lock screen up)      -> dropped
2. asleep                                -> wake-word detector only
3. JARVIS is speaking                    -> dropped (no voice barge-in; Esc interrupts)
4. echo tail just after speech           -> passed only if the echo guard calls it real speech
5. push-to-talk on and the key not held  -> dropped
6. muted, or the phone is the mic        -> dropped

Anything left goes to the model.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Route(StrEnum):
    DROP = "drop"
    WAKE = "wake"
    MODEL = "model"


@dataclass
class GateState:
    locked: bool = False
    asleep: bool = False
    speaking: bool = False
    in_echo_tail: bool = False
    push_to_talk: bool = False
    ptt_held: bool = False
    muted: bool = False
    phone_audio: bool = False


def route(g: GateState, echo_says_speech: bool = False) -> tuple[Route, str]:
    """Return where a block goes and the gate that decided it (for logs and tests)."""
    if g.locked:
        return Route.DROP, "locked"
    if g.asleep:
        return Route.WAKE, "asleep"
    if g.speaking:
        return Route.DROP, "speaking"
    if g.in_echo_tail and not echo_says_speech:
        return Route.DROP, "echo"
    if g.push_to_talk and not g.ptt_held:
        return Route.DROP, "ptt"
    if g.muted or g.phone_audio:
        return Route.DROP, "muted" if g.muted else "phone"
    return Route.MODEL, "open"
