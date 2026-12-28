"""What a tool can reach while it runs.

A ``Ctx`` is handed to every tool call. It is the only way a plugin talks to the rest of
JARVIS, and every method on it is safe to call from any thread.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.core.bus import Bus


_numbers = itertools.count(1)


def named(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every card needs an id: the HUD says by id which are still up, and one is closed by id."""
    return [c if c.get("id") else {**c, "id": f"card-{next(_numbers)}"} for c in cards]


@dataclass
class HudApi:
    """Things a tool can show on the HUD. Each call becomes one WebSocket event."""

    bus: Bus

    def card(self, **card: Any) -> None:
        """Show one report card. See ``jarvis.core.cards`` for the card kinds."""
        self.bus.emit("hud.report", {"cards": named([card]), "append": True})

    def report(self, cards: list[dict[str, Any]], say: str | None = None) -> None:
        """Show a full report: the preview blink, then each card in turn."""
        self.bus.emit("hud.report", {"cards": named(cards), "append": False, "say": say})

    def task(self, title: str, step: str, progress: float, sources: int = 1, source: str = "") -> None:
        """Show or update the WORKING card at the left of the screen."""
        self.bus.emit("hud.task", {"title": title, "step": step, "progress": max(0.0, min(1.0, progress)),
                                   "sources": sources, "source": source})

    def media(self, kind: str, **payload: Any) -> None:
        """Show a video, image, camera view, code job, quiz or review."""
        self.bus.emit("hud.media", {"kind": kind, **payload})

    def clear(self) -> None:
        self.bus.emit("hud.clear", {})


@dataclass
class Ctx:
    plugin_id: str
    bus: Bus
    settings: dict[str, Any] = field(default_factory=dict)
    memory: Any = None
    say_fn: Callable[[str], None] | None = None
    confirm_fn: Callable[[str, float], Awaitable[bool]] | None = None
    run_tool_fn: Callable[[str, dict[str, Any]], Awaitable[str]] | None = None

    def __post_init__(self) -> None:
        self.hud = HudApi(self.bus)
        self.logger = logging.getLogger(f"jarvis.plugin.{self.plugin_id}")

    def say(self, text: str) -> None:
        """Have JARVIS say something out loud, now or as soon as it's free."""
        if self.say_fn:
            self.say_fn(text)
        else:
            self.bus.emit("transcript", {"role": "jarvis", "text": text, "final": True})

    async def confirm(self, question: str, timeout: float = 90.0) -> bool:
        """Show the CONFIRM banner and wait for the user. False on timeout or no."""
        if not self.confirm_fn:
            return False
        return await self.confirm_fn(question, timeout)

    async def run_tool(self, name: str, args: dict[str, Any] | None = None) -> str:
        """Call another tool by name and get its rendered result."""
        if not self.run_tool_fn:
            raise RuntimeError("run_tool is not available here")
        return await self.run_tool_fn(name, args or {})

    def log(self, text: str, level: str = "info") -> None:
        getattr(self.logger, level, self.logger.info)(text)
        self.bus.emit("log", {"source": self.plugin_id, "level": level, "text": text})
