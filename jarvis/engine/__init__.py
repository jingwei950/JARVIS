"""Voice engines: Gemini Live (the real voice loop) and the demo (design loop, no key needed)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from .base import Engine

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.core.assistant import Assistant

ENGINES = ("auto", "gemini", "demo")


def resolve(name: str, settings: Any) -> str:
    """auto picks Gemini Live when an API key is configured, else the demo."""
    if name == "auto":
        has_key = bool(settings.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY"))
        return "gemini" if has_key else "demo"
    return name


def make_engine(name: str, assistant: Assistant) -> Engine:
    name = resolve(name, assistant.settings)
    if name == "demo":
        from .demo import DemoEngine

        return DemoEngine(assistant)
    if name == "gemini":
        from .gemini_live import GeminiLiveEngine

        return GeminiLiveEngine(assistant)
    raise ValueError(f"unknown engine {name!r} (available: {', '.join(ENGINES)})")


__all__: list[Any] = ["ENGINES", "Engine", "make_engine", "resolve"]
