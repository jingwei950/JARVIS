"""The LOCAL ENGINES card: set up Magnitude and Hermes with one button, choose the model, keep both running.

Everything slow happens on one worker thread; the HUD follows along through the `engines` event.
Every step first checks whether it is already done, so running the set-up again resumes it.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from . import hermes, magnitude
from .process import EngineError

log = logging.getLogger("jarvis.engines")

SETTING = "local_engines"
SERVICE = "openai_compat@magnitude"
# Services on this computer that Magnitude takes over from when a model is chosen.
REPLACES = {"", "openai_compat@ollama"}
STEPS = (("magnitude", "MAGNITUDE", "Model server"), ("model", "MODEL", "What does the thinking"),
         ("hermes", "HERMES", "Long jobs on this computer"))


def supported() -> bool:
    """The Windows PC only, for now. JARVIS_LOCAL_ENGINES=1 allows it elsewhere, 0 hides it."""
    forced = os.environ.get("JARVIS_LOCAL_ENGINES", "").strip()
    return forced == "1" if forced else sys.platform == "win32"


def _title(model: dict[str, Any]) -> str:
    return f"{model['name']} {model['quant']}".strip()


class LocalEngines:
    def __init__(self, assistant: Any) -> None:
        self.a = assistant
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._looking = False       # only reading, so any button may interrupt it
        self._loop: asyncio.AbstractEventLoop | None = None
        self._models: list[dict[str, Any]] = []
        self._steps = {i: {"state": "todo", "detail": "", "pct": None} for i, _, _ in STEPS}
        self.note = ""

    # --- settings ----------------------------------------------------------------------------

    @property
    def conf(self) -> dict[str, Any]:
        return dict(self.a.settings.get(SETTING) or {})

    def _save(self, **patch: Any) -> None:
        self.a.settings.update({SETTING: patch})

    # --- what the HUD shows ------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        worker = self._worker
        return worker is not None and worker.is_alive() and not self._looking

    def publish(self, note: str | None = None) -> None:
        if note is not None:
            self.note = note
        self.a.bus.emit("engines", {
            "supported": supported(), "enabled": bool(self.conf.get("enabled")), "busy": self.busy,
            "model": str(self.conf.get("model") or ""), "models": self._models, "note": self.note,
            "steps": [{"id": i, "name": n, "what": w, **self._steps[i]} for i, n, w in STEPS]})

    def _step(self, step: str, state: str, detail: str = "", pct: int | None = None) -> None:
        self._steps[step] = {"state": state, "detail": detail, "pct": pct}
        self.publish()

    # --- commands ----------------------------------------------------------------------------

    async def handle(self, m: dict[str, Any]) -> None:
        self._loop = asyncio.get_running_loop()
        kind = m.get("type")
        if not supported():
            self.publish("Local engines run on the Windows PC only for now.")
        elif kind == "engines.setup":
            await asyncio.to_thread(self._begin, self._set_up)
        elif kind == "engines.use":
            model = str(m.get("id") or "")
            if model:
                await asyncio.to_thread(self._begin, lambda: self._use(model))
        elif kind == "engines.cancel":
            self._cancel.set()
        elif kind == "engines.off":
            await asyncio.to_thread(self._begin, self._turn_off)
        elif self._worker is None:
            self._begin(self._look)
        else:
            self.publish()

    def autostart(self, loop: asyncio.AbstractEventLoop) -> None:
        """With JARVIS, once the user has set it up. Never blocks JARVIS's own start."""
        self._loop = loop
        if supported() and self.conf.get("enabled"):
            self._begin(self._resume)

    def _begin(self, job: Callable[[], None]) -> None:
        with self._lock:
            worker = self._worker
            if worker is not None and self._looking:
                self._cancel.set()
                worker.join(70)         # one question to the CLI, at most
            if self._worker is not None:
                self.publish()
                return
            self._cancel.clear()
            self._worker = threading.Thread(target=self._work, args=(job,), name="local-engines", daemon=True)
            self._worker.start()

    def _work(self, job: Callable[[], None]) -> None:
        self.note = ""
        try:
            job()
        except EngineError as e:
            self._fail(str(e))
        except Exception as e:  # noqa: BLE001  - shown on the card instead of dying silently
            log.exception("local engines")
            self._fail(f"{type(e).__name__}: {e}"[:300])
        self._looking = False
        self._worker = None
        self.publish()

    def _fail(self, why: str) -> None:
        log.warning("local engines: %s", why)
        for i, s in self._steps.items():
            if s["state"] == "doing":
                self._steps[i] = {"state": "failed", "detail": why, "pct": None}
                return
        self.note = why

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise EngineError("Stopped.")

    # --- jobs (worker thread) ----------------------------------------------------------------

    def _look(self) -> None:
        """What is there right now, without installing or starting anything."""
        self._looking = True
        if not magnitude.find():
            self._step("magnitude", "todo", "Not installed")
        elif not magnitude.helper.healthy():
            self._step("magnitude", "todo", "Installed, not running")
        else:
            self._step("magnitude", "done", self._running())
        if hermes.ready():
            self._step("hermes", "done", "Running")
        else:
            self._step("hermes", "todo", "Installed, not running" if hermes.installed() else "Not installed")
        if self._steps["magnitude"]["state"] == "done":
            self._list_models()

    def _running(self) -> str:
        whose = "" if magnitude.helper.ours else ", started outside JARVIS"
        return f"Running {magnitude.version()}{whose}"

    def _list_models(self) -> None:
        """The last thing a job does: Magnitude measures the computer the first time, so the list can take
        a few minutes to fill, and the user may choose a model from it meanwhile."""
        self._looking = True
        end = time.monotonic() + 10 * 60
        while True:
            self._models = magnitude.models()
            self._show_model()
            settled = self._models and not any(m["checking"] or (m["fits"] and m["tps"] is None) for m in self._models)
            if settled or time.monotonic() > end or self._cancel.wait(4):
                return

    def _show_model(self) -> None:
        chosen = str(self.conf.get("model") or "")
        now = next((m for m in self._models if m["id"] == chosen), None)
        if now is None or not now["installed"]:
            self._step("model", "todo", "Choose one below")
        else:
            self._step("model", "done", _title(now) + ("" if now["loaded"] else ", loads when needed"))

    def _start_magnitude(self) -> None:
        self._step("magnitude", "doing", "Starting")
        magnitude.start(self._cancel.is_set)
        self._step("magnitude", "done", self._running())

    def _start_hermes(self, model: dict[str, Any]) -> None:
        self._step("hermes", "doing", "Starting")
        if hermes.configure(model["id"], model["context"]):
            hermes.helper.stop()
        hermes.start(self._cancel.is_set)
        small = 0 < model["context"] < hermes.MIN_CONTEXT
        self._step("hermes", "done", "Running" + (
            f". This model only fits {model['context'] // 1000}K of context here and Hermes wants 64K, so long "
            "jobs may stop early" if small else "") + (
            ". Install Git for Windows so that it can run commands" if hermes.lacks_shell() else ""))

    def _set_up(self) -> None:
        if not magnitude.find():
            self._step("magnitude", "doing", "Installing (a few minutes)")
            magnitude.install()
            self._check_cancel()
        self._start_magnitude()
        magnitude.pin()
        magnitude.reserve_vram()
        self._save(enabled=True)
        if not hermes.installed():
            self._step("hermes", "doing", "Installing (a few minutes)")
            hermes.install()
            self._step("hermes", "todo", "Installed. Starts once a model is chosen")
            self._check_cancel()
        chosen = magnitude.find_model(str(self.conf.get("model") or ""))
        if chosen and chosen["installed"]:
            self._start_hermes(chosen)
        self._list_models()

    def _resume(self) -> None:
        self._start_magnitude()
        chosen = magnitude.find_model(str(self.conf.get("model") or ""))
        if not chosen or not chosen["installed"]:
            self._step("model", "todo", "Choose one below")
            return
        self._step("model", "done", _title(chosen))
        if hermes.installed():
            self._start_hermes(chosen)

    def _use(self, model_id: str) -> None:
        self._start_magnitude()
        self._step("model", "doing", "Preparing")
        model = magnitude.find_model(model_id)
        if model is None or not model["installed"]:
            wanted = next((m for m in self._models or magnitude.models() if m["id"] == model_id), None)
            if wanted and not wanted["room"]:
                raise EngineError(f"{wanted['name']} needs {wanted['size'] / 1e9:.0f} GB and the disk has "
                                  f"{magnitude.free_disk() / 1e9:.0f} GB free. Some must stay free for Windows.")
            model = self._download(model_id)
        self._unload_ollama()
        self._step("model", "doing", "Loading")
        magnitude.load(model_id)
        model = self._wait_loaded(model_id)
        self._save(enabled=True, model=model_id)
        self._wire(model_id)
        self._models = magnitude.models()
        self._show_model()
        if hermes.installed():
            self._start_hermes(model)

    def _download(self, model_id: str) -> dict[str, Any]:
        magnitude.pull(model_id)
        began = time.monotonic()
        while True:
            if self._cancel.is_set():
                magnitude.cancel_pull(model_id)
                raise EngineError("Download stopped.")
            m = magnitude.find_model(model_id)
            # A moment's grace: the failure of an earlier try can still be showing.
            if m and m["error"] and time.monotonic() - began > 3:
                raise EngineError(f"The download failed: {m['error']}.")
            if m and m["installed"] and not m["progress"]:
                return m
            p = m["progress"] if m else None
            if p and p["total"]:
                speed = f" · {p['speed'] / 1e6:.0f} MB/s" if p["speed"] else ""
                self._step("model", "doing", f"Downloading {p['done'] / 1e9:.1f} of {p['total'] / 1e9:.1f} GB{speed}",
                           int(p["done"] * 100 / p["total"]))
            self._cancel.wait(1.5)

    def _wait_loaded(self, model_id: str) -> dict[str, Any]:
        end = time.monotonic() + 10 * 60
        while time.monotonic() < end:
            m = magnitude.find_model(model_id)
            if m and m["loaded"]:
                return m
            if m and m["load_error"]:
                raise EngineError(f"The model could not be loaded: {m['load_error']}.")
            if self._cancel.wait(1.5):
                self._check_cancel()
        raise EngineError("The model did not load within 10 minutes.")

    def _turn_off(self) -> None:
        self._save(enabled=False)
        hermes.helper.stop()
        magnitude.helper.stop()
        self._look()
        self.note = "Off. Choose Ollama or Gemini below if JARVIS was using Magnitude."

    # --- the rest of JARVIS ------------------------------------------------------------------

    def _wire(self, model_id: str) -> None:
        """Make Magnitude the local model wherever Ollama was. Ollama stays in the list to go back to."""
        from jarvis import compat

        compat.activate()
        from memory import config_manager as cm

        pipe = dict(cm.get_pipeline())
        if str(pipe.get("llm") or "") in REPLACES:
            pipe["llm"] = SERVICE
        side, coding = cm.get_sidecar_provider(), cm.get_coding_provider()
        # An empty side or coding slot means Gemini, which is the user's choice to keep.
        change = {"pipeline": pipe, "sidecar": SERVICE if side and side in REPLACES else side,
                  "coding": SERVICE if coding and coding in REPLACES else coding,
                  "creds": {SERVICE: {"base_url": magnitude.BASE_URL, "model": model_id, "catalog": "magnitude",
                                      "max_tools": "20", "max_tool_chars": "16000"}}}
        engine = getattr(self.a, "engine", None)
        if getattr(engine, "live", None) is not None and self._loop is not None:
            # The ENGINE tab's own save: it also reconnects the voice with the new model.
            asyncio.run_coroutine_threadsafe(
                engine.handle({"type": "engine.save", "mode": cm.get_provider_mode(), **change}), self._loop).result(60)
        else:
            cm.save_providers(**change)

    def _unload_ollama(self) -> None:
        """Two model servers don't fit on one graphics card. Ollama itself keeps running."""
        import httpx

        root = "http://127.0.0.1:11434"
        try:
            with httpx.Client(trust_env=False, timeout=10) as c:
                for m in c.get(f"{root}/api/ps").json().get("models") or []:
                    c.post(f"{root}/api/generate", json={"model": m["name"], "keep_alive": 0})
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            pass  # not installed or not running

    def shutdown(self) -> None:
        """JARVIS is closing: stop what it started, and leave the user's own Magnitude alone."""
        self._cancel.set()
        worker = self._worker
        if worker is not None:
            worker.join(5)
        hermes.helper.stop()
        magnitude.helper.stop()
