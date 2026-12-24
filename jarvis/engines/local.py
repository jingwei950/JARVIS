"""The LOCAL ENGINES card: set up Magnitude and Hermes with one button, choose the model, keep both running.

Everything slow happens on one worker thread; the HUD follows along through the `engines` event.
Every step first checks whether it is already done, so running the set-up again resumes it.

Two roles can have a model each: TALKING (the voice and small side work) and BRAIN (Hermes's long jobs).
Magnitude holds one model at a time, so with two different ones the talking model is in memory until
Hermes gets a job. `start_job` brings the brain in and `end_job` brings the talking model back.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from . import hermes, magnitude, route
from .process import EngineError

log = logging.getLogger("jarvis.engines")

SETTING = "local_engines"
SERVICE = "openai_compat@magnitude"
OLLAMA = "openai_compat@ollama"
OLLAMA_URL = "http://127.0.0.1:11434"
# Services on this computer that Magnitude takes over from when a model is chosen.
REPLACES = {"", OLLAMA}
LOAD_GRACE_S = 3.0
STEPS = (("magnitude", "MAGNITUDE", "Model server"), ("model", "MODEL", "What does the thinking"),
         ("hermes", "HERMES", "Long jobs on this computer"))

current: LocalEngines | None = None     # this JARVIS's own, for the ask_hermes tool and the ENGINE tab


def supported() -> bool:
    """The Windows PC only, for now. JARVIS_LOCAL_ENGINES=1 allows it elsewhere, 0 hides it."""
    forced = os.environ.get("JARVIS_LOCAL_ENGINES", "").strip()
    return forced == "1" if forced else sys.platform == "win32"


def _title(model: dict[str, Any]) -> str:
    return f"{model['name']} {model['quant']}".strip()


def _effort_name(effort: str) -> str:
    return {"none": "OFF", "": "its own default"}.get(effort, effort.upper())


class LocalEngines:
    def __init__(self, assistant: Any) -> None:
        global current
        self.a = assistant
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._looking = False       # only reading, so any button may interrupt it
        self._loop: asyncio.AbstractEventLoop | None = None
        self._models: list[dict[str, Any]] = []
        self._steps = {i: {"state": "todo", "detail": "", "pct": None} for i, _, _ in STEPS}
        self.note = ""
        self._swap = threading.Lock()       # held by whoever changes which model is in memory
        self._count = threading.Lock()
        self._jobs = 0                      # Hermes jobs that want the brain
        self._away = False                  # the brain was brought in, so the talking model must come back
        self._wiring = False
        self._closing = False
        self._ignored: set[tuple[str, str]] = set()     # (model, effort) the model paid no heed to
        route.stand_in, route.effort = "", str(self.conf.get("talking_effort") or "")
        route.on_ignored = self._effort_ignored
        current = self

    # --- settings ----------------------------------------------------------------------------

    @property
    def conf(self) -> dict[str, Any]:
        return dict(self.a.settings.get(SETTING) or {})

    def _save(self, **patch: Any) -> None:
        self.a.settings.update({SETTING: patch})

    @property
    def talking(self) -> str:
        return str(self.conf.get("model") or "")

    @property
    def brain(self) -> str:
        """The same model until the user picks another for it."""
        return str(self.conf.get("brain") or "") or self.talking

    def _brain_effort(self) -> str:
        """What Hermes is told; "" leaves the thinking to the model."""
        saved = str(self.conf.get("brain_effort") or "")
        return saved if saved in (route.known.get(self.brain) or {}).get("efforts", ()) else ""

    def _thinking(self, role: str) -> dict[str, Any]:
        """One THINKING picker: only what this role's model offers, and why the saved choice isn't used."""
        model = self.talking if role == "talking" else self.brain
        can = route.known.get(model) or {"efforts": [], "default": ""}
        saved = str(self.conf.get(f"{role}_effort") or "")
        using = (route.talking_effort(model) if role == "talking" else self._brain_effort()) or can["default"]
        note = ""
        if saved and model in route.known and saved not in can["efforts"]:
            note = (f"This model has no {saved.upper()}, so it uses {_effort_name(using)}." if can["efforts"]
                    else "This model has no thinking setting.")
        elif (model, using) in self._ignored:
            note = f"The model ignored {_effort_name(using)} and thinks its own way."
        return {"options": can["efforts"], "default": can["default"], "using": using if can["efforts"] else "",
                "note": note}

    def _effort_ignored(self, model: str, effort: str) -> None:
        self._ignored.add((model, effort))
        self.publish(None if model == self.talking else f"The brain model ignored THINKING {_effort_name(effort)}.")

    def _learn_abilities(self) -> None:
        try:
            route.known.update(magnitude.abilities())
        except EngineError as e:
            log.warning("local engines: %s", e)     # the pickers stay as they were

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
            "model": self.talking, "brain": self.brain, "models": self._models, "note": self.note,
            "thinking": {role: self._thinking(role) for role in ("talking", "brain")},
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
            model, role = str(m.get("id") or ""), str(m.get("role") or "")
            if model:
                await asyncio.to_thread(self._begin, lambda: self._use(model, role))
        elif kind == "engines.effort":
            await asyncio.to_thread(self._set_effort, str(m.get("role") or ""), str(m.get("effort") or ""))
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
            self._learn_abilities()
            self._show_model()
            settled = self._models and not any(m["checking"] or (m["fits"] and m["tps"] is None) for m in self._models)
            if settled or time.monotonic() > end or self._cancel.wait(4):
                return

    def _show_model(self) -> None:
        now = next((m for m in self._models if m["id"] == self.talking), None)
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
        self._learn_abilities()
        if hermes.configure(model["id"], model["context"], self._brain_effort()):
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
        brain = magnitude.find_model(self.brain)
        if brain and brain["installed"]:
            with self._quiet("hermes"):
                self._start_hermes(brain)
        self._list_models()

    def _resume(self) -> None:
        self._start_magnitude()
        chosen = magnitude.find_model(self.talking)
        if not chosen or not chosen["installed"]:
            self._step("model", "todo", "Choose one below")
            return
        self._learn_abilities()
        self._step("model", "done", _title(chosen))
        brain = magnitude.find_model(self.brain)
        if not brain or not brain["installed"]:
            self._step("hermes", "todo", "Choose a BRAIN model below")
        elif hermes.installed():
            self._start_hermes(brain)

    def _use(self, model_id: str, role: str = "") -> None:
        """Give a model the role "talking" or "brain". Without a role, or before there is a talking model, both."""
        self._start_magnitude()
        self._step("model", "doing", "Preparing")
        model = magnitude.find_model(model_id)
        if model is None or not model["installed"]:
            wanted = next((m for m in self._models or magnitude.models() if m["id"] == model_id), None)
            if wanted and not wanted["room"]:
                raise EngineError(f"{wanted['name']} needs {wanted['size'] / 1e9:.0f} GB and the disk has "
                                  f"{magnitude.free_disk() / 1e9:.0f} GB free. Some must stay free for Windows.")
            self._download(model_id)
        with self._quiet("model"):
            talking = self.talking if role == "brain" and self.talking else model_id
            brain = self.brain if role == "talking" and self.brain else model_id
            if role != "brain" or talking == model_id:
                self._step("model", "doing", "Loading")
                with route.hold():
                    self._unload_ollama()
                    self._load(talking, self._cancel.is_set)
            self._save(enabled=True, model=talking, brain=brain)
            if role != "brain" or talking == model_id:
                self._wire(talking)
            self._models = magnitude.models()
            self._learn_abilities()
            self._show_model()
            thinker = magnitude.find_model(brain)
            if hermes.installed() and thinker and thinker["installed"]:
                self._start_hermes(thinker)

    def _set_effort(self, role: str, effort: str) -> None:
        if role not in ("talking", "brain") or effort not in self._thinking(role)["options"]:
            self.publish()
            return
        self._save(**{f"{role}_effort": effort})
        if role == "talking":
            route.effort = effort       # from the next request on
            self.publish()
        elif hermes.installed():
            self._begin(self._restart_hermes)

    def _restart_hermes(self) -> None:
        brain = magnitude.find_model(self.brain)
        if brain and brain["installed"]:
            with self._quiet("hermes"):
                self._start_hermes(brain)

    @contextmanager
    def _quiet(self, step: str) -> Iterator[None]:
        """Between Hermes's jobs: changing the model or restarting Hermes would end the one it is doing."""
        before = self._steps[step]
        while True:
            if self._swap.acquire(timeout=0.2):
                if not self._jobs:
                    break
                self._swap.release()
            if not self._steps[step]["detail"].startswith("Waiting"):
                self._step(step, "doing", "Waiting for Hermes to finish its job")
            if self._cancel.is_set():
                self._steps[step] = before
                self._check_cancel()
            self._cancel.wait(0.5)
        try:
            yield
        finally:
            self._swap.release()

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

    def _load(self, model_id: str, stop: Callable[[], Any]) -> None:
        """Bring a model into memory; Magnitude puts the one that is there out. Requests wait meanwhile."""
        with route.hold():
            magnitude.load(model_id)
            began = time.monotonic()
            while time.monotonic() - began < 10 * 60:
                m = magnitude.find_model(model_id)
                if m and m["loaded"]:
                    return
                # A moment's grace: the failure of an earlier try can still be showing.
                if m and m["load_error"] and time.monotonic() - began > LOAD_GRACE_S:
                    raise EngineError(f"{_title(m)} could not be loaded: {m['load_error']}")
                if stop():
                    raise EngineError("Stopped.")
                time.sleep(0.5)
        raise EngineError("The model did not load within 10 minutes.")

    # --- Hermes's jobs (their own threads) -----------------------------------------------------

    def _service(self) -> str:
        """The service the user talks with; with Gemini as the voice, the one that does the side work."""
        from jarvis import compat

        compat.activate()
        from memory import config_manager as cm

        return str((cm.get_pipeline().get("llm") if cm.get_provider_mode() == "pipeline"
                    else cm.get_sidecar_provider()) or "")

    def _home(self) -> str:
        """Whose model belongs in memory while Hermes is idle."""
        return "ollama" if self._service() == OLLAMA else "magnitude"

    def start_job(self, cancelled: Callable[[], bool], loading: Callable[[str], None]) -> None:
        """Before a Hermes job: get the brain in memory. Raises EngineError when it can't be. Every call is
        followed by one `end_job`, whatever happened."""
        with self._count:
            self._jobs += 1
        brain = self.brain
        if not brain or not self.conf.get("enabled"):
            return

        def stop() -> bool:
            return cancelled() or self._closing

        while not self._swap.acquire(timeout=0.5):
            if stop():
                raise EngineError("Stopped.")
        try:
            home = self._home()
            if route.stand_in == brain or (home == "magnitude" and brain == self.talking):
                return
            row = magnitude.find_model(brain)
            loading(_title(row) if row else brain)
            self._away = True
            with route.hold():
                self._unload_ollama()
                self._load(brain, stop)
                route.stand_in = brain
        finally:
            self._swap.release()

    def end_job(self) -> None:
        """After a Hermes job, however it ended: the model the user talks with comes back."""
        with self._count:
            self._jobs -= 1
        with self._swap:
            while self._away and not self._jobs and not self._closing:
                home = self._home()
                try:
                    self._come_back(home)
                except EngineError as e:
                    if self._jobs or self._closing or self._home() != home:
                        continue        # a new job, or another voice: look again
                    log.warning("local engines: %s", e)
                    self._away = False
                    self.publish(str(e))

    def _come_back(self, home: str) -> None:
        with route.hold():
            route.stand_in = ""
            if self.conf.get("enabled") and magnitude.helper.healthy():
                if home == "ollama":
                    magnitude.unload(self.talking, self.brain)
                elif self.talking:
                    self._load(self.talking, lambda: self._jobs or self._closing or self._home() != home)
        self._away = False
        if home == "ollama":
            self._load_ollama()

    def voice_moved(self) -> None:
        """The ENGINE tab saved. Ollama and Magnitude don't share memory, so the one the user left is emptied
        before the voice reconnects."""
        if self._wiring or not supported() or not self.conf.get("enabled"):
            return
        from memory import config_manager as cm

        picked = str(cm.get_provider_config(SERVICE).get("model") or "")
        if picked and picked != self.talking:       # typed or chosen in the service's own form
            self._save(model=picked, brain=self.brain)
        with self._swap:
            if self._jobs or self._away:
                return                              # the end of the job sees to it
            try:
                service = self._service()
                if service == SERVICE:
                    self._unload_ollama()
                elif service == OLLAMA and magnitude.helper.healthy():
                    magnitude.unload(self.talking, self.brain)
            except EngineError as e:
                self.publish(f"Magnitude's model could not be put out of memory: {e}")
        self.publish()

    def _turn_off(self) -> None:
        self._save(enabled=False)
        route.stand_in = ""
        hermes.helper.stop()
        magnitude.helper.stop()
        self._look()
        self.note = "Off. Choose Ollama or Gemini below if JARVIS was using Magnitude."

    # --- the rest of JARVIS ------------------------------------------------------------------

    def _wire(self, model_id: str) -> None:
        self._wiring = True         # its save comes back through voice_moved
        try:
            self._save_providers(model_id)
        finally:
            self._wiring = False

    def _save_providers(self, model_id: str) -> None:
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

        try:
            with httpx.Client(trust_env=False, timeout=10) as c:
                for m in c.get(f"{OLLAMA_URL}/api/ps").json().get("models") or []:
                    c.post(f"{OLLAMA_URL}/api/generate", json={"model": m["name"], "keep_alive": 0})
                end = time.monotonic() + 15
                while c.get(f"{OLLAMA_URL}/api/ps").json().get("models") and time.monotonic() < end:
                    time.sleep(0.3)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            pass  # not installed or not running

    def _load_ollama(self) -> None:
        """Have the voice's Ollama model ready again before the next question."""
        import httpx
        from memory import config_manager as cm

        model = str(cm.get_provider_config(OLLAMA).get("model") or "")
        try:
            with httpx.Client(trust_env=False, timeout=60) as c:
                c.post(f"{OLLAMA_URL}/api/generate", json={"model": model, "keep_alive": "60m"})
        except httpx.HTTPError:
            pass  # it loads by itself on the next question

    def shutdown(self) -> None:
        """JARVIS is closing: stop what it started, and leave the user's own Magnitude alone."""
        self._closing = True        # a job that ends now must not load anything
        self._cancel.set()
        worker = self._worker
        if worker is not None:
            worker.join(5)
        hermes.helper.stop()
        magnitude.helper.stop()
