"""Global push-to-talk (Ctrl+Space) while the HUD isn't focused. Windows only, as before.

On macOS a global key hook needs Accessibility permission, so there the keys work only while
the HUD window is focused (the HUD sends ptt.down/ptt.up itself). Needs ``pip install pynput``.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable
from typing import Any

log = logging.getLogger("jarvis.hotkeys")


class GlobalPTT:
    def __init__(self, loop: asyncio.AbstractEventLoop, send: Callable[[dict[str, Any]], Any]) -> None:
        self.loop, self.send = loop, send
        self._ctrl = False
        self._held = False
        self._listener: Any = None

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            from pynput import keyboard  # type: ignore[import-not-found]
        except ImportError:
            log.info("pynput isn't installed; Ctrl+Space works only while the HUD is focused")
            return False
        self._kb = keyboard
        self._listener = keyboard.Listener(on_press=self._press, on_release=self._release)
        self._listener.daemon = True
        self._listener.start()
        return True

    def _emit(self, kind: str) -> None:
        self.loop.call_soon_threadsafe(lambda: self.loop.create_task(self._call({"type": kind})))

    async def _call(self, m: dict[str, Any]) -> None:
        out = self.send(m)
        if asyncio.iscoroutine(out):
            await out

    def key_event(self, key: str, down: bool) -> None:
        """Feed a key ("ctrl" or "space"); emits ptt.down when both are held, ptt.up on release."""
        if key == "ctrl":
            self._ctrl = down
        if key == "space" and down and self._ctrl and not self._held:
            self._held = True
            self._emit("ptt.down")
        elif self._held and not down and key in ("ctrl", "space"):
            self._held = False
            self._emit("ptt.up")

    def _name(self, key: Any) -> str:
        k = self._kb.Key
        if key in (k.ctrl, k.ctrl_l, k.ctrl_r):
            return "ctrl"
        return "space" if key == k.space else ""

    def _press(self, key: Any) -> None:
        self.key_event(self._name(key), True)

    def _release(self, key: Any) -> None:
        self.key_event(self._name(key), False)

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
