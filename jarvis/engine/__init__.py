"""Voice engines. Step 1 ships the demo engine; Gemini Live and the pipeline come next."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .base import Engine

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.core.assistant import Assistant


def make_engine(name: str, assistant: Assistant) -> Engine:
    if name == "demo":
        from .demo import DemoEngine

        return DemoEngine(assistant)
    raise ValueError(f"unknown engine {name!r} (available: demo)")


__all__: list[Any] = ["Engine", "make_engine"]
