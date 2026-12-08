"""What every voice engine provides."""

from __future__ import annotations

import abc
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.core.assistant import Assistant


class Engine(abc.ABC):
    def __init__(self, assistant: Assistant) -> None:
        self.a = assistant
        self.bus = assistant.bus

    @abc.abstractmethod
    async def run(self) -> None:
        """Run until cancelled."""

    async def stop(self) -> None:
        """Release audio devices and connections."""

    async def handle(self, message: dict[str, Any]) -> None:
        """A command from the HUD: input.text, interrupt, wake, sleep, ptt.down/up, camera.toggle."""

    def say(self, text: str) -> None:
        self.bus.emit("transcript", {"role": "jarvis", "text": text, "final": True})

    # Helpers every engine uses.

    def level(self, mic: float, out: float = 0.0, db: float | None = None) -> None:
        if db is None:
            db = -48.0 + 36.0 * max(mic, out)
        self.bus.emit("audio.level", {"in": round(mic, 3), "out": round(out, 3), "db": round(db)})

    def heard(self, text: str, final: bool = False) -> None:
        self.bus.emit("transcript", {"role": "user", "text": text, "final": final})
