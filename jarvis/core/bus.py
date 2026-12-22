"""The event bus between the Python side and every connected HUD.

Anything (the voice engine, a tool, a routine) calls ``bus.emit(type, payload)`` from any
thread. The server forwards each event to every WebSocket client. The bus also keeps the
latest value of the "sticky" events so a HUD that connects late gets a full snapshot.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

Listener = Callable[[dict[str, Any]], None]
Handler = Callable[[dict[str, Any]], Awaitable[None] | None]

# Events whose latest value is part of the snapshot a new client receives.
STICKY = {"file", "state", "system", "hud.task", "settings", "plugins", "routines", "tasks", "mic", "engines"}
# Events kept as a short history for the snapshot.
HISTORY = {"transcript": 50, "log": 100}


class Bus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: list[Listener] = []
        self._handlers: dict[str, list[Handler]] = {}
        self._sticky: dict[str, dict[str, Any]] = {}
        self._history: dict[str, deque[dict[str, Any]]] = {k: deque(maxlen=n) for k, n in HISTORY.items()}
        self._loop: asyncio.AbstractEventLoop | None = None

    # --- outgoing events (Python -> HUD) ---------------------------------------------

    def emit(self, type_: str, payload: dict[str, Any] | None = None) -> None:
        event = {"type": type_, "at": time.time(), **(payload or {})}
        with self._lock:
            if type_ in STICKY:
                self._sticky[type_] = event
            if type_ in self._history:
                self._history[type_].append(event)
            listeners = list(self._listeners)
        for fn in listeners:
            fn(event)

    def subscribe(self, fn: Listener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(fn)

        def unsubscribe() -> None:
            with self._lock:
                if fn in self._listeners:
                    self._listeners.remove(fn)

        return unsubscribe

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "type": "snapshot",
                "sticky": dict(self._sticky),
                "history": {k: list(v) for k, v in self._history.items()},
            }

    def latest(self, type_: str) -> dict[str, Any] | None:
        with self._lock:
            return self._sticky.get(type_)

    # --- incoming commands (HUD -> Python) -------------------------------------------

    def on(self, command: str, handler: Handler) -> None:
        self._handlers.setdefault(command, []).append(handler)

    async def dispatch(self, message: dict[str, Any]) -> bool:
        """Run every handler for a command. Returns False if nobody handles it."""
        handlers = self._handlers.get(str(message.get("type", "")), [])
        for h in handlers:
            out = h(message)
            if asyncio.iscoroutine(out):
                await out
        return bool(handlers)
