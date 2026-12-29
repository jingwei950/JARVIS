"""The assistant runtime: state, plugins, the engine, and the commands the HUD sends.

One ``Assistant`` exists per process. The engine (Gemini Live, the pipeline, or the demo)
drives speech; the assistant owns everything around it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import uuid
from collections.abc import Awaitable
from typing import Any, Literal

from jarvis.engines.local import LocalEngines
from jarvis.sdk import Ctx

from . import deps, system
from .bus import Bus
from .config import PLUGINS_DIR, Settings
from .plugins import Registry, load_all

log = logging.getLogger("jarvis")

STOP_VOICE_S = 19       # its summary of the conversation (12 s), and its routines and tasks

State = Literal["initialising", "standby", "listening", "thinking", "speaking", "working",
                "report", "camera", "muted", "sleeping", "error"]
STATES: tuple[str, ...] = ("initialising", "standby", "listening", "thinking", "speaking", "working",
                           "report", "camera", "muted", "sleeping", "error")


class Assistant:
    def __init__(self, settings: Settings | None = None, bus: Bus | None = None) -> None:
        self.settings = settings or Settings()
        self.bus = bus or Bus()
        self.registry: Registry = load_all(PLUGINS_DIR, self.settings.get("plugins_enabled", {}))
        self.state: str = "initialising"
        self.muted = False
        self.asleep = False
        self.engine: Any = None
        self._confirms: dict[str, asyncio.Future[bool]] = {}
        self._tasks: list[asyncio.Task[Any]] = []
        self.stopped = threading.Event()    # everything JARVIS started has been stopped
        # Cards about missing packages, shown to every HUD that connects (see core/deps.py).
        self.startup_notice: list[dict[str, Any]] = []
        # Magnitude and Hermes, set up and kept running by JARVIS (see jarvis/engines).
        self.engines = LocalEngines(self)
        self._wire_commands()

    # --- state -----------------------------------------------------------------------

    def set_state(self, state: str, reason: str = "") -> None:
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        self.state = state
        shown = "muted" if self.muted and state in ("standby", "listening") else state
        self.bus.emit("state", {"state": shown, "reason": reason, "muted": self.muted, "asleep": self.asleep})

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        self.bus.emit("mic", {"muted": muted})
        self.set_state(self.state)

    # --- plugins ---------------------------------------------------------------------

    def ctx_for(self, plugin_id: str) -> Ctx:
        conf = self.settings.get("plugin_config", {}).get(plugin_id, {})
        plugin = self.registry.plugins.get(plugin_id)
        values = {s.key: conf.get(s.key, s.default) for s in (plugin.settings if plugin else [])}
        return Ctx(plugin_id=plugin_id, bus=self.bus, settings=values, say_fn=self.say,
                   confirm_fn=self.confirm, run_tool_fn=self.run_tool_text)

    async def run_tool(self, name: str, args: dict[str, Any]) -> str:
        spec = self.registry.tools.get(name)
        pid = spec.plugin_id if spec else ""
        self.bus.emit("tool.start", {"name": name, "args": _summary(args)})
        result = await self.registry.run(name, args, self.ctx_for(pid))
        self.bus.emit("tool.end", {"name": name, "status": result.status, "line": result.status_line()})
        return result.render()

    run_tool_text = run_tool

    def publish_plugins(self) -> None:
        self.bus.emit("plugins", {"plugins": self.registry.summary(),
                                  "errors": [{"source": e.source, "message": e.message} for e in self.registry.errors]})

    # --- speech and confirmation -----------------------------------------------------

    def say(self, text: str) -> None:
        if self.engine and hasattr(self.engine, "say"):
            self.engine.say(text)
        else:
            self.bus.emit("transcript", {"role": "jarvis", "text": text, "final": True})

    async def confirm(self, question: str, timeout: float = 90.0) -> bool:
        cid = uuid.uuid4().hex[:12]
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._confirms[cid] = fut
        self.bus.emit("confirm.request", {"id": cid, "question": question, "timeout": timeout})
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            return False
        finally:
            self._confirms.pop(cid, None)
            self.bus.emit("confirm.closed", {"id": cid})

    # --- HUD commands ----------------------------------------------------------------

    def _wire_commands(self) -> None:
        on = self.bus.on
        on("mic.mute", lambda m: self.set_muted(True))
        on("mic.unmute", lambda m: self.set_muted(False))
        on("mic.toggle", lambda m: self.set_muted(not self.muted))
        on("confirm.answer", self._on_confirm)
        on("settings.update", self._on_settings)
        on("plugin.enable", self._on_plugin_enable)
        on("input.text", self._to_engine)
        on("interrupt", self._to_engine)
        on("wake", self._to_engine)
        on("sleep", self._to_engine)
        on("ptt.down", self._to_engine)
        on("ptt.up", self._to_engine)
        on("camera.toggle", self._to_engine)
        on("camera.select", self._to_engine)
        on("hud.hold", self._to_engine)
        on("media.state", self._to_engine)
        on("media.closed", self._to_engine)
        on("file.pick", self._to_engine)
        on("quiz.answer", self._to_engine)
        on("quiz.next", self._to_engine)
        on("quiz.close", self._to_engine)
        on("claude.cancel", self._to_engine)
        on("hermes.cancel", self._to_engine)
        on("hermes.approve", self._to_engine)
        on("file.clear", self._to_engine)
        on("home.change", self._to_engine)
        on("hud.shown", self._to_engine)
        on("hud.open", self._to_engine)
        on("hud.collapse", self._to_engine)
        on("board.closed", self._to_engine)
        on("window.maximise", self._on_maximise)
        for cmd in ("engines.refresh", "engines.setup", "engines.use", "engines.clear", "engines.keep",
                    "engines.context", "engines.reset", "engines.effort", "engines.cancel", "engines.off"):
            on(cmd, self.engines.handle)
        # The ROUTINES and PLUGINS panels: the engine that owns them answers.
        for cmd in ("tasks.refresh", "task.open", "task.cancel", "memory.refresh", "memory.forget",
                    "prefs.refresh", "pref.set", "voice.refresh", "voice.set", "voice.test", "voice.volume",
                    "phone.pair", "engine.refresh", "engine.save", "engine.test", "engine.install",
                    "clipboard.action",
                    "routines.refresh", "routine.toggle", "routine.run", "routine.remove", "routines.quiet",
                    "plugins.refresh", "plugin.config", "plugin.test"):
            on(cmd, self._to_engine)

    async def _on_maximise(self, m: dict[str, Any]) -> None:
        from jarvis.core import window

        state = await asyncio.to_thread(window.toggle_maximise)
        self.bus.emit("window", {"native": state is not None, "maximised": bool(state)})

    def _on_confirm(self, m: dict[str, Any]) -> None:
        fut = self._confirms.get(str(m.get("id")))
        if fut and not fut.done():
            fut.set_result(bool(m.get("yes")))

    # Settings the HUD may change. Secrets can be written (the HUD never reads them back).
    HUD_SETTINGS = ("hud", "user_name", "assistant_name", "voice_name", "wake_word_enabled",
                    "push_to_talk_enabled", "input_device", "output_device", "gemini_api_key",
                    "proactive_audio", "turn_tuning", "media_resolution", "thinking_enabled",
                    "conversation_language")

    async def _on_settings(self, m: dict[str, Any]) -> None:
        patch = m.get("patch")
        if isinstance(patch, dict):
            await self.apply_settings({k: v for k, v in patch.items() if k in self.HUD_SETTINGS})
        else:
            self.bus.emit("settings", {"settings": self.settings.public()})

    async def apply_settings(self, patch: dict[str, Any]) -> list[str]:
        """Save a settings patch and tell the engine which keys changed."""
        before = self.settings.all()
        self.settings.update(patch)
        after = self.settings.all()
        changed = [k for k in patch if before.get(k) != after.get(k)]
        self.bus.emit("settings", {"settings": self.settings.public()})
        if changed and self.engine is not None:
            await self.engine.handle({"type": "settings.changed", "keys": changed})
        return changed

    def memory_block(self) -> str:
        """What JARVIS remembers about the user, for the system prompt. Filled in by step 3."""
        return ""

    async def _on_plugin_enable(self, m: dict[str, Any]) -> None:
        if self.engine is not None and getattr(self.engine, "owns_plugins", False):
            await self.engine.handle(m)
            return
        pid, on = str(m.get("id", "")), bool(m.get("enabled", True))
        if pid in self.registry.plugins:
            self.registry.enabled[pid] = on
            self.settings.update({"plugins_enabled": {pid: on}})
            self.publish_plugins()

    async def _to_engine(self, m: dict[str, Any]) -> None:
        if self.engine is not None:
            await self.engine.handle(m)

    # --- lifecycle -------------------------------------------------------------------

    async def start(self) -> None:
        from jarvis.engine import make_engine

        self.set_state("initialising")
        try:
            self.startup_notice = await asyncio.to_thread(deps.check)
        except Exception:  # noqa: BLE001  - a broken check must never stop JARVIS starting
            log.exception("dependency check failed")
        self.bus.emit("settings", {"settings": self.settings.public()})
        self.publish_plugins()
        await self.registry.start_all(self.ctx_for)
        self._tasks.append(asyncio.create_task(system.run(self.bus), name="system-stats"))
        self.engine = make_engine(self.settings.get("engine", "demo"), self)
        self._tasks.append(asyncio.create_task(self.engine.run(), name="engine"))
        self.engines.autostart(asyncio.get_running_loop())

    async def stop(self) -> None:
        """Every step has a limit, and none that fails keeps the model servers from being stopped."""
        try:
            if self.engine is not None:
                await self._step("the voice", self.engine.stop(), STOP_VOICE_S)
            for t in self._tasks:
                t.cancel()
            await self._step("the background work", asyncio.gather(*self._tasks, return_exceptions=True), 3)
            await self._step("the tools", self.registry.stop_all(), 5)
        finally:
            # In a thread of its own: the thread pools may be closed already.
            done, loop = asyncio.Event(), asyncio.get_running_loop()

            def shutdown() -> None:
                try:
                    self.engines.shutdown()
                except Exception:  # noqa: BLE001
                    log.exception("stopping the local engines failed")
                finally:
                    with contextlib.suppress(RuntimeError):     # the loop is gone
                        loop.call_soon_threadsafe(done.set)

            threading.Thread(target=shutdown, name="engines-shutdown", daemon=True).start()
            await done.wait()
            self.stopped.set()

    @staticmethod
    async def _step(what: str, job: Awaitable[Any], limit: float) -> None:
        try:
            await asyncio.wait_for(job, limit)
        except Exception as e:  # noqa: BLE001
            log.warning("closing %s: %s", what, str(e) or type(e).__name__)


def _summary(args: dict[str, Any], limit: int = 120) -> str:
    text = ", ".join(f"{k}={v!r}" for k, v in (args or {}).items())
    return text if len(text) <= limit else text[: limit - 1] + "…"
