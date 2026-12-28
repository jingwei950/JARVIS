"""The LOCAL ENGINES card: set up Magnitude and Hermes with one button, choose the model, keep both running.

Everything slow happens on one worker thread; the HUD follows along through the `engines` event.
Every step first checks whether it is already done, so running the set-up again resumes it.

Two roles can have a model each: TALKING (the voice and small side work) and BRAIN (Hermes's long jobs).
Magnitude holds one model at a time, so with two different ones the talking model is in memory until
Hermes gets a job. `start_job` brings the brain in and `end_job` brings the talking model back.

A choice is saved when its button is pressed, whether or not the model then loads. Either role can be switched
off: without a brain the talking model does the jobs, without a talking model nothing is loaded.

A local voice shares the graphics card with the model. It loads first; then Magnitude sees what is left.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from typing import Any

from . import hermes, magnitude, memory, route
from .process import EngineError

log = logging.getLogger("jarvis.engines")

SETTING = "local_engines"
SERVICE = "openai_compat@magnitude"
OLLAMA = "openai_compat@ollama"
OLLAMA_URL = "http://127.0.0.1:11434"
# Services on this computer that Magnitude takes over from when a model is chosen.
REPLACES = {"", OLLAMA}
LOAD_GRACE_S = 3.0
LOAD_LOST_S = 5.0           # out of memory for this long after our call: nothing is loading
LOAD_STUCK_S = 3 * 60       # neither the stage nor the percent moved
VOICE_WAIT_S = 120.0        # a voice that isn't on the graphics card by then doesn't hold the model up
REPLY_WAIT_S = 60.0

# Magnitude's stages of a load, in plain words. It keeps the tuning, unless the context length changes.
TUNING = ("compiling", "optimizing")
STAGES = {"queued": "Waiting for memory", "preparing": "Preparing", "initializing": "Starting",
          **dict.fromkeys(TUNING, "Tuning for your graphics card (can take several minutes the first time)"),
          "loading_weights": "Reading the model from disk", "finalizing": "Almost ready"}
STEPS = (("magnitude", "MAGNITUDE", "Model server"), ("model", "MODEL", "What does the thinking"),
         ("hermes", "HERMES", "Long jobs on this computer"))

NOBODY_TALKS = "No TALKING model is chosen, so none is loaded."

current: LocalEngines | None = None     # this JARVIS's own, for the ask_hermes tool and the ENGINE tab


def supported() -> bool:
    """The Windows PC only, for now. JARVIS_LOCAL_ENGINES=1 allows it elsewhere, 0 hides it."""
    forced = os.environ.get("JARVIS_LOCAL_ENGINES", "").strip()
    return forced == "1" if forced else sys.platform == "win32"


def _title(model: dict[str, Any]) -> str:
    return f"{model['name']} {model['quant']}".strip()


def _effort_name(effort: str) -> str:
    return {"none": "OFF", "": "its own default"}.get(effort, effort.upper())


# GB of RAM to leave for the browser and the rest, as offered on the card.
KEEP_FREE = (4, 6, 8)
KEEP_FREE_DEFAULT = 6
# How long Windows gets to make its page file bigger, and how often to look.
COMMIT_WAIT_S = 45.0
COMMIT_LOOK_S = 3.0
CARD_WAIT_S = 10.0
CARD_LOOK_S = 0.5
GIB = magnitude.GIB
SPARE_RAM_GIB = 2           # beside what a model must have there
SPILLED = 500 * 10**6       # more shared graphics memory than before the load, in bytes
# The memory is shown when a model has loaded and once more after this long; from then on it is only watched.
MEMORY_AGAIN_S = 60.0
MEMORY_LOOK_S = 30.0


class NoRoom(EngineError):
    """Not enough memory for a model; `lack` has the numbers when Magnitude gave them."""

    def __init__(self, message: str, lack: dict[str, Any] | None) -> None:
        super().__init__(message)
        self.lack = lack


def _which(lack: dict[str, Any]) -> str:
    """The memory that was short, as the user knows it."""
    return next((words for key, words in (("page_file", "page file space"), ("card", "graphics memory"),
                                          ("ram", "RAM"), ("disk", "disk space")) if lack.get(key)), "memory")


class _Swap:
    """A lock that shows when somebody wants it, so that loading ahead of a question can give way."""

    def __init__(self) -> None:
        self._lock, self._count = threading.Lock(), threading.Lock()
        self.wanted = 0
        self.release, self.locked = self._lock.release, self._lock.locked

    def acquire(self, timeout: float = -1) -> bool:
        with self._count:
            self.wanted += 1
        try:
            return self._lock.acquire(timeout=timeout)
        finally:
            with self._count:
                self.wanted -= 1

    def __enter__(self) -> None:
        self.acquire()

    def __exit__(self, *_: Any) -> None:
        self.release()


class _Smaller:
    """Less context, step by step, for a model that is just short of graphics memory. Never less than the user
    chose in Magnitude, nor less than Hermes needs from the model that does its jobs."""

    def __init__(self, engines: LocalEngines, model_id: str, title: str) -> None:
        self.e, self.model_id, self.title = engines, model_id, title
        self.steps: list[int] | None = None
        self.size = 0
        self.kept: dict[str, Any] = {}      # why the context stays as it is, for the card
        self.was: dict[str, Any] = engines.lowered(model_id)

    def next(self, lack: dict[str, Any] | None) -> bool:
        if not lack or not lack["card"]:
            return False
        try:
            if self.steps is None:
                steps, chosen = magnitude.smaller_contexts(self.model_id, lack)
                # `before`: a version of JARVIS that did lower the user's own choice saved it there.
                own = self.was.get("before") or (chosen if chosen != self.was.get("size") else 0)
                least = self.e.least_context(self.model_id)
                self.steps = [] if own else [t for t in steps if t >= least]
                if own:
                    self.kept = {"pinned": own, "could": bool(steps)}
                elif len(self.steps) < len(steps):
                    self.kept = {"for_hermes": True}
                if self.kept:
                    print(f"[Engines] {self.title}: its context is not made smaller, " + (
                        f"because {own // 1024}K was chosen in Magnitude" if own else
                        f"or not below {magnitude.SMALLER_CONTEXTS[0] // 1024}K, because Hermes needs that much"),
                        flush=True)
            if not self.steps:
                return False
            size = self.steps.pop(0)
            magnitude.set_context(self.model_id, size)
        except (EngineError, KeyError, TypeError, ValueError) as e:
            print(f"[Engines] {self.title}: no smaller context, {e}", flush=True)
            return False
        self.size = size
        self._keep({"size": size, "before": 0, "failed": True})
        self.e._refit = True
        print(f"[Engines] {self.title}: {lack['needs'] - lack['free']:.1f} GB of graphics memory short, trying a "
              f"{size // 1024}K context", flush=True)
        self.e._report(self.model_id, self.title, f"Trying a smaller context, {size // 1024}K")
        return True

    def undo(self, lack: dict[str, Any] | None) -> None:
        """It didn't help, so the model keeps what it had."""
        if lack:
            lack.update(self.kept)
        if not self.size:
            return
        if lack:
            lack["context"] = self.size
        with suppress(EngineError):
            magnitude.set_context(self.model_id, self.was.get("size", 0))
            self._keep(self.was)
            self.e._refit = False

    def _keep(self, context: dict[str, Any]) -> None:
        self.e._save(contexts={**(self.e.conf.get("contexts") or {}), self.model_id: context})


class _Clock:
    """How long each stage of one load took."""

    def __init__(self, model_id: str, title: str) -> None:
        self.model_id, self.title, self.stage = model_id, title, ""
        self.began = self.last = time.monotonic()
        self.spent: dict[str, float] = {}

    def saw(self, stage: str) -> None:
        now = time.monotonic()
        self.spent[self.stage] = self.spent.get(self.stage, 0) + now - self.last
        if stage != self.stage and stage:
            print(f"[Engines] {self.title}: {stage} at {now - self.began:.0f} s", flush=True)
        self.stage, self.last = stage, now

    def line(self) -> str:
        self.saw("")
        total = round(self.last - self.began)
        tuning = round(sum(self.spent.get(s, 0) for s in TUNING))
        reading = round(self.spent.get("loading_weights", 0))
        return (f"[Engines] {self.title} loaded in {total} s (tuning {tuning}, reading {reading}, "
                f"other {max(0, total - tuning - reading)})")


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
        self.loading: dict[str, Any] | None = None      # the load going on, for the card and the main screen
        self._clock: _Clock | None = None
        self._ahead: threading.Thread | None = None     # loads the talking model before the first question
        self._using: tuple[str, str] | None = None      # the (model, role) button being worked on
        self._next: tuple[str, str] | None = None       # pressed meanwhile: it wins
        self._left = ""         # was in memory when a switch began that the next press then replaced
        self._instead = ""      # answers for the talking model, which could not be loaded this time
        self._instead_why = ""
        self._brain_until = ""  # goes on doing the jobs until Hermes has been told about the new choice
        self._picked = ""       # the model last seen in the voice service's own form
        self._downloading = False
        self._on_card: set[str] = set()                 # parts of the voice that use the graphics card
        self._voice_model = ""                          # which Qwen3 model speaks
        self._gave_up_on_voice = False
        self._own_ram = ""                              # a RAM limit the user gave Magnitude
        self._tight = ("", "")                          # (model, warning) when it leaves other apps too little
        self._blocked_why = ""                          # why no model is loaded, with what to do about it
        self._refit = False                             # a model got less context: the voice's tools must follow
        self._own_limits = False                        # there are limits in Magnitude that only the user can have set
        self._loaded: dict[str, str] | None = None      # the model that Magnitude really has in memory, and where
        self._shared_before = 0                         # shared graphics memory in use before the load
        self._card_limit = 0                            # bytes Magnitude keeps free on the graphics card
        self._limits_read = False
        self._ram_limit = 0                             # what Magnitude may hold, 0 for no limit
        self._spill = ""                                # said while graphics memory overflows into normal memory
        self._low = ""                                  # said while less RAM is free than other apps were to have
        self._watch = threading.Event()                 # set: stop watching the memory
        self._swap = _Swap()                # held by whoever changes which model is in memory
        self._count = threading.Lock()
        self._jobs = 0                      # Hermes jobs that want the brain
        self._away = False                  # the brain was brought in, so the talking model must come back
        self._wiring = False
        self._closing = False
        self._ignored: set[tuple[str, str]] = set()     # (model, effort) the model paid no heed to
        if "efforts" not in self.conf:       # one for each role before, whichever model had it
            self._save(efforts={role: {model: str(self.conf.get(f"{role}_effort") or "")}
                                for role, model in (("talking", self.talking), ("brain", self.brain))})
        route.stand_in, route.efforts = "", dict(self.conf["efforts"].get("talking") or {})
        route.blocked = ""
        route.facts.update(self.conf.get("facts") or {})
        route.on_ignored = self._effort_ignored
        current = self

    # --- settings ----------------------------------------------------------------------------

    @property
    def conf(self) -> dict[str, Any]:
        return dict(self.a.settings.get(SETTING) or {})

    def _save(self, **patch: Any) -> None:
        if self.conf.get("contexts") and "contexts" in patch:
            # The settings merge what they get, so what is gone from it would stay.
            self.a.settings.update({SETTING: {"contexts": None}})
        self.a.settings.update({SETTING: patch})

    @property
    def talking(self) -> str:
        return str(self.conf.get("model") or "")

    @property
    def answering(self) -> str:
        """The model that answers now: the chosen one, unless another stands in for it until the next start."""
        return self._instead or self.talking

    @property
    def brain(self) -> str:
        """The talking model does the jobs when no brain is chosen."""
        return str(self.conf.get("brain") or "") or self.answering

    def _chosen_brain(self) -> str:
        """The model whose BRAIN button is on. Settings from before there were two roles have no `brain` at all:
        there the one model has both. An empty one was switched off."""
        saved = self.conf.get("brain")
        return self.talking if saved is None else str(saved)

    def _saved_effort(self, role: str, model: str) -> str:
        return str(((self.conf.get("efforts") or {}).get(role) or {}).get(model) or "")

    def _brain_effort(self) -> str:
        """What Hermes is told; "" leaves the thinking to the model."""
        saved = self._saved_effort("brain", self.brain)
        return saved if saved in (route.known.get(self.brain) or {}).get("efforts", ()) else ""

    def _thinking(self, role: str) -> dict[str, Any]:
        """One THINKING picker: only what this role's model offers, and why the saved choice isn't used."""
        model = self.talking if role == "talking" else self.brain
        can = route.known.get(model) or {"efforts": [], "default": ""}
        saved = self._saved_effort(role, model)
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
        if (model, effort) in self._ignored:
            return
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
            "blocked": bool(route.blocked), "loading": self.loading,
            "switching": self._using is not None and not self._downloading,
            "model": self.talking, "brain": self.brain, "brain_chosen": bool(self._chosen_brain()),
            "retry": bool(self.talking and (route.blocked or self._instead)), "models": self._models,
            "note": self.note,
            "keep_free": {"options": KEEP_FREE, "using": self.keep_free, "own": self._own_ram},
            "contexts": self._own_contexts(), "own": self._set_by_hand(), "unreserved": self._unreserved(),
            "loaded": self._loaded,
            "tight": " ".join(filter(None, (self._spill, self._low or self._tight_now()))),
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
            if model and not self._press_during_a_switch(model, role):
                await asyncio.to_thread(self._begin, lambda: self._use(model, role))
        elif kind == "engines.clear":
            role = str(m.get("role") or "")
            if role in ("talking", "brain"):
                await asyncio.to_thread(self._begin, lambda: self._clear(role))
        elif kind == "engines.effort":
            await asyncio.to_thread(self._set_effort, str(m.get("role") or ""), str(m.get("effort") or ""))
        elif kind == "engines.keep":
            await asyncio.to_thread(self._keep_free, m.get("size"))
        elif kind == "engines.context":
            await asyncio.to_thread(self._begin, lambda: self._normal_context(str(m.get("id") or "")))
        elif kind == "engines.reset":
            await asyncio.to_thread(self._begin, self._reset)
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
            self._forget_old_tool_limits()
            self._begin(self._resume)

    def _press_during_a_switch(self, model: str, role: str) -> bool:
        """The last press wins: the switch going on is dropped for this one. A download is never dropped."""
        with self._lock:
            if self._worker is None or self._using is None or self._downloading:
                return False
            if (model, role) != self._using or self._next:
                self._next = (model, role)
                self._cancel.set()
            return True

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
        while True:
            self.note = ""
            try:
                job()
            except EngineError as e:
                if not self._next:
                    self._fail(str(e))
            except Exception as e:  # noqa: BLE001  - shown on the card instead of dying silently
                log.exception("local engines")
                self._fail(f"{type(e).__name__}: {e}"[:300])
            with self._lock:
                pressed, self._next, self._using = self._next, None, None
                self._looking = False
                if pressed is None or self._closing:
                    self._worker = None
                    break
                self._cancel.clear()
                self._using = pressed

            def job(wanted: tuple[str, str] = pressed) -> None:
                self._use(*wanted)
        self.publish()

    def _fail(self, why: str) -> None:
        log.warning("local engines: %s", why)
        for i, s in self._steps.items():
            if s["state"] == "doing" and not (i == "model" and self.loading):   # that one is loading ahead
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
        self._look_at_limits()
        end = time.monotonic() + 10 * 60
        while True:
            self._models = self._all_models()
            self._learn_abilities()
            self._show_model()
            settled = self._models and not any(m["checking"] or (m["fits"] and m["tps"] is None) for m in self._models)
            if settled or time.monotonic() > end or self._cancel.wait(4):
                return

    def _show_model(self) -> None:
        if self.loading:
            return          # its progress is on the card
        now = next((m for m in self._models if m["id"] == self.talking), None)
        if not self.talking and self.conf.get("model") is not None:
            self._step("model", "todo", f"{NOBODY_TALKS} Press TALKING on one below.")
        elif self._instead:
            self._step("model", "failed", self._instead_why)
        elif now is None or not now["installed"]:
            self._step("model", "todo", "Choose one below")
        elif route.blocked and not now["loaded"]:
            self._step("model", "failed", (self._blocked_why or route.blocked) + self._retry())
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
        if magnitude.limits()[0] == 0:
            with self._quiet("magnitude"):
                self._set_limits(magnitude.marked(self._reserve_for_voice()))
            self._step("magnitude", "done", self._running())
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
        self._load_ahead()
        self._list_models()

    def _resume(self) -> None:
        # A question asked meanwhile waits, instead of failing on a server that isn't up yet.
        with route.hold() if self._talks_with_magnitude() else nullcontext():
            self._start_magnitude()
            chosen = magnitude.find_model(self.talking) if self.talking else None
            if chosen and chosen["installed"]:
                self._tell_the_voice()
                self._learn_abilities()
                self._step("model", "done", _title(chosen) + ("" if chosen["loaded"] else ", loads when needed"))
                self._load_ahead()
            elif not self.talking and self.conf.get("model") is not None:
                self._picked = self._in_the_form()
                self._load_ahead()          # only says that nobody talks
                self._show_model()
                if magnitude.helper.ours:
                    self._stop_others("")
            else:
                self._step("model", "todo", "Choose one below")
                return
        brain = magnitude.find_model(self.brain)
        if not brain or not brain["installed"]:
            self._step("hermes", "todo", "Choose a BRAIN model below")
        elif hermes.installed():
            self._start_hermes(brain)

    def _use(self, model_id: str, role: str = "") -> None:
        """Give a model the role "talking" or "brain". Without a role, or before there is a talking model, both."""
        self._using = (model_id, role)
        self._start_magnitude()
        self._step("model", "doing", "Preparing")
        model = magnitude.find_model(model_id)
        if model is None or not model["installed"]:
            listed = self._models or self._all_models()
            wanted = next((m for m in listed if m["id"] == model_id), None)
            if wanted and not wanted["room"]:
                raise EngineError(f"{wanted['name']} needs {wanted['size'] / 1e9:.0f} GB and "
                                  f"{magnitude.models_drive()} has {magnitude.free_disk() / 1e9:.0f} GB free. "
                                  "Some of it must stay free.")
            self._downloading = True
            try:
                self._download(model_id)
            finally:
                self._downloading = False
        old, talks = self.answering, role != "brain" or self.conf.get("model") is None
        with self._deciding():
            # Saved before the load, so that the next start goes straight to it.
            if talks:
                self._picked = self._in_the_form()
                brain = self._chosen_brain() if role == "talking" and self.conf.get("model") is not None else model_id
                self._instead = ""
                self._save(enabled=True, model=model_id, brain=brain)
                route.chosen(old, model_id)
            else:
                self._save(enabled=True, brain=model_id)
            self.publish()
            with self._quiet("model"):
                failed = ""
                if talks:
                    self._step("model", "doing", "Loading")
                    was = magnitude.find_model(old) if old else None
                    before = old if was and was["loaded"] else self._left
                    self._left = ""
                    self._learn_abilities()     # before the voice reconnects: it asks whether the model can see
                    with route.hold():
                        ollama = self._unload_ollama()
                        try:
                            self._load(model_id, self._cancel.is_set, f"chosen for {role.upper() or 'both roles'}")
                        except EngineError as e:
                            failed = self._go_back(before, model_id, e, ollama)
                    if failed:
                        self._tell_the_voice()
                    else:
                        self._wire(model_id)
                        self._picked = model_id
                self._models = self._all_models()
                self._learn_abilities()
                if failed:
                    log.warning("local engines: %s", failed)
                    self._step("model", "failed", failed)
                else:
                    self._show_model()
                self._tell_hermes()

    def _clear(self, role: str) -> None:
        """Switch a role off: no model has it."""
        old = self.answering
        with self._deciding():
            if role == "brain":
                self._save(brain="")
                self.publish()
                if magnitude.helper.healthy():
                    with self._quiet("hermes"):
                        self._tell_hermes()
                return
            self._picked = self._in_the_form()
            self._save(model="", brain=self._chosen_brain())
            self._instead = ""
            self._nobody_talks()
            self._show_model()
            if magnitude.helper.healthy():
                with self._quiet("model"):
                    route.quiet(REPLY_WAIT_S, self._cancel.is_set)
                    if old:
                        self._unload(old)
                    self._nobody_talks()        # a load that was going on may have finished
                    self._models = self._all_models()
                    self._show_model()
                    self._tell_hermes()

    @contextmanager
    def _deciding(self) -> Iterator[None]:
        """Around a new choice: the job going on keeps the brain that Hermes was started with."""
        self._brain_until = self.brain
        try:
            yield
        finally:
            self._brain_until = ""

    def _tell_hermes(self) -> None:
        thinker = magnitude.find_model(self.brain) if self.brain else None
        if hermes.installed() and thinker and thinker["installed"]:
            self._start_hermes(thinker)
        elif not self.brain:
            self._step("hermes", "todo", "Choose a BRAIN model below")

    def _nobody_talks(self) -> None:
        """Magnitude would load whatever model a question names."""
        route.block(f"{NOBODY_TALKS} Choose one in the ENGINE tab.")

    def _in_the_form(self) -> str:
        return str(self._config().get_provider_config(SERVICE).get("model") or "")

    def _tell_the_voice(self) -> None:
        """The voice service's form names the chosen model, also when that one isn't loaded. No reconnect: a
        session that still asks for the old name is led on by `route`."""
        form = self._in_the_form()
        if form and form != self.talking:
            if not self._instead:
                route.chosen(form, self.talking)
            self._config().save_providers(creds={SERVICE: {"model": self.talking}})
        self._picked = self.talking if form else ""

    def _go_back(self, before: str, wanted: str, why: EngineError, ollama: bool) -> str:
        """A switch failed or was stopped: what was in memory right before it (`before`, or Ollama's model)
        comes back for this session, and nothing else is loaded. Returns what the card says."""
        if self._next or self._closing:
            self._left = before
            raise why                       # another model is on its way already
        back = ""
        if ollama and self._home() == "ollama":
            print(f"[Engines] going back to Ollama's model because {why}", flush=True)
            self._load_ollama()
            back = " Back to Ollama."
        elif before and before != wanted:
            back = self._bring_back(before, wanted, why)
        else:
            self._block(wanted, why)
        said = self._explain(wanted, why) + (back or self._retry())
        if self._instead:
            self._instead_why = said
        return said

    def _bring_back(self, before: str, wanted: str, why: EngineError) -> str:
        """What to tell the user about it; "" when it is left out."""
        m = magnitude.find_model(before)
        name = m["name"] if m else before
        lack = why.lack if isinstance(why, NoRoom) else None
        if m and not m["loaded"] and lack and lack["ram"] and m["ram"] > lack["needs"] * 1e9:
            print(f"[Engines] not going back to {name}: it needs {m['ram'] / 1e9:.1f} GB of system memory, more than "
                  "the model that just failed", flush=True)
            self._block(wanted, why)
            return f" {name} needs even more memory, so it was not loaded again.{self._retry()}"
        print(f"[Engines] going back to {name} because {why}", flush=True)
        try:
            self._load(before, lambda: self._closing or self._next, "it was in memory before the switch")
            self._instead = before
            route.chosen(wanted, before)
            return f" {name} is only standing in: {self._name(wanted)} is tried again at the next start."
        except EngineError as e:
            if self._next or self._closing:
                raise
            self._block(before, e)
            return f" {name} did not come back either: {e}{self._retry()}"

    def _block(self, model_id: str, why: EngineError) -> None:
        """No model is in memory and loading failed: questions get the reason instead of the same load again."""
        if not isinstance(why, NoRoom):
            return                          # stopped by the user, or a passing trouble
        lack, self._blocked_why = why.lack, self._explain(model_id, why)
        route.block(str(why) if not lack or lack.get("page_file") else (
            f"{self._name(model_id)} couldn't load: {lack['needs']:g} GB of {_which(lack)} needed, "
            f"{lack['free']:g} GB free."), logged=True)
        self.publish()

    @staticmethod
    def _retry() -> str:
        return " No model is loaded. Press TALKING to try again." if route.blocked else ""

    def _name(self, model_id: str) -> str:
        m = magnitude.find_model(model_id)
        return m["name"] if m else model_id

    def _explain(self, model_id: str, why: EngineError) -> str:
        lack = why.lack if isinstance(why, NoRoom) else None
        if not lack or lack.get("page_file"):
            return str(why) if str(why).endswith((".", "!", "?")) else f"{why}."
        if lack["card"]:
            return self._explain_card(model_id, lack)
        return (f"{self._name(model_id)} doesn't fit (needs {lack['needs']:g} GB of {_which(lack)}, "
                f"{lack['free']:g} GB free).")

    def _explain_card(self, model_id: str, lack: dict[str, Any]) -> str:
        """Which memory, how much, where the rest went, and the one thing to do about it."""
        voice, holds = "qwen3_tts" in self._voice_on_card(), route.voice_holds.get("qwen3_tts", 0)
        beside = " next to the voice" if self._voice_on_card() else ""
        said = (f"{self._name(model_id)} doesn't fit{beside}: it needs {lack['needs']:g} GB of graphics memory and "
                f"{lack['free']:g} GB is free.")
        if self._card_limit:
            said += f" {self._card_limit / 1e9:.1f} GB more is kept free" + (" for speaking" if voice else "") + (
                "" if self._reserve_is_ours(self._card_limit) else ", as you set in Magnitude") + "."
        if voice and holds:
            said += f" The voice uses {holds / 1e9:.1f} GB."
        if lack.get("context"):
            said += f" A smaller context, down to {lack['context'] // 1024}K, was not enough."
        more = ""
        if own := lack.get("pinned"):
            said += f" Its context was left alone, because {own // 1024}K was chosen in Magnitude."
            more = " Or choose a smaller context for it there." if lack["could"] else ""
        elif lack.get("for_hermes"):
            said += " It can't fit with a 64K context, and Hermes's jobs need that much."
            more = " Or press BRAIN on another model: then this one can have a smaller context."
        if self._card_limit and not self._reserve_is_ours(self._card_limit):
            return f"{said} Press RESET TO AUTOMATIC below.{more}"
        if voice and "1.7B" in self._speaks_with():
            return f"{said} Choose the lighter 0.6B voice in the ENGINE tab.{more}"
        if voice:
            return f"{said} Choose the Piper voice in the ENGINE tab: it doesn't use the graphics card.{more}"
        return f"{said} Close programs that use the graphics card, or choose another model.{more}"

    def _set_effort(self, role: str, effort: str) -> None:
        if role not in ("talking", "brain") or effort not in self._thinking(role)["options"]:
            self.publish()
            return
        model, saved = self.talking if role == "talking" else self.brain, self.conf["efforts"]
        self._save(efforts={**saved, role: {**(saved.get(role) or {}), model: effort}})
        if role == "talking":
            route.efforts[model] = effort       # from the next request on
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
            free = self._swap.acquire(timeout=0.5)
            if free and not self._jobs:
                break
            if free:
                self._swap.release()
            if self._jobs and not self._steps[step]["detail"].startswith("Waiting for Hermes"):
                self._step(step, "doing", "Waiting for Hermes to finish its job")
            if self._cancel.is_set():
                self._steps[step] = before
                self._check_cancel()
            if free:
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

    def _load(self, model_id: str, stop: Callable[[], Any], why: str) -> None:
        """Bring a model into memory; Magnitude puts the one that is there out. Requests wait meanwhile.
        A load already going on is followed, never asked for twice."""
        try:
            with route.hold():
                m = magnitude.find_model(model_id)
                title = _title(m) if m else model_id
                if self._clock and self._clock.model_id != model_id:
                    self._clock = None
                if not (m and (m["loaded"] or m["stage"])):
                    self._stop_watching()
                    self._report(model_id, title, STAGES["queued"])
                    self._make_room(m, lambda words: self._report(model_id, title, words), stop)
                    self._say_card()
                    self._shared_before = memory.graphics().get("shared", 0)
                    print(f"{memory.before_line()}\n[Engines] loading {title}: {why}", flush=True)
                    self._clock = _Clock(model_id, title)
                    magnitude.load(model_id)
                elif m["stage"] and not self._clock:
                    self._clock = _Clock(model_id, title)
                waited, freed, steps = False, False, None
                while True:
                    try:
                        self._follow(model_id, title, stop)
                        break
                    except NoRoom as e:
                        if e.lack and e.lack.get("page_file"):
                            if waited or not self._await_commit(model_id, title, e.lack, stop):
                                raise
                            waited = True
                        elif not freed and self._limit_in_the_way(e.lack):
                            freed = True
                            print(f"[Engines] {title}: JARVIS's RAM limit was too low for it, so it is taken off",
                                  flush=True)
                            magnitude.set_limits(ram="auto")
                            self._save(ram_max="")
                            self._ram_limit = 0
                        else:
                            steps = steps or _Smaller(self, model_id, title)
                            if not steps.next(e.lack):
                                steps.undo(e.lack)
                                raise
                    self._clock = _Clock(model_id, title)
                    magnitude.load(model_id)
                self._learn_facts([magnitude.find_model(model_id)])     # a RAM limit can change its context
                self._watch_memory(title)
        finally:
            self.loading = None
            self.publish()

    def _limit_in_the_way(self, lack: dict[str, Any] | None) -> bool:
        return bool(lack and lack["ram"] and 0 < self._ram_limit < min(lack["needs"], lack["free"] + 1) * 1e9 + GIB
                    and self._set_by_jarvis(self._ram_limit)
                    and memory.available() > lack["needs"] * 1e9)

    def _await_commit(self, model_id: str, title: str, lack: dict[str, Any], stop: Callable[[], Any]) -> bool:
        """After a page file shortage: Windows makes the page file bigger by itself, a little after it was short."""
        began = time.monotonic()
        self._report(model_id, title, "Waiting for Windows to free memory")
        while time.monotonic() - began < COMMIT_WAIT_S:
            if stop():
                raise EngineError("Stopped.")
            if (free := memory.room()) >= lack["needs"] * 1e9:
                print(f"[Engines] {free / 1e9:.1f} GB can be used after {time.monotonic() - began:.0f} s, "
                      f"loading {title} once more", flush=True)
                return True
            time.sleep(COMMIT_LOOK_S)
        print(f"[Engines] still only {memory.room() / 1e9:.1f} GB can be used after {COMMIT_WAIT_S:.0f} s", flush=True)
        return False

    def _follow(self, model_id: str, title: str, stop: Callable[[], Any]) -> None:
        """Until the model is in memory. Slow is fine as long as something moves."""
        began = moved = time.monotonic()
        seen: Any = None
        last, asked_again = "nothing yet", False

        def give_up(why: str, lack: dict[str, Any] | None = None) -> EngineError:
            took = time.monotonic() - (self._clock.began if self._clock else began)
            if lack and lack["ram"] and memory.page_file_short():
                lack = {**lack, "page_file": True}
                why = (f"{self._name(model_id)} couldn't load: Windows has run out of page file space "
                       f"({lack['needs']:g} GB needed, {lack['free']:g} GB left). "
                       f"{memory.page_file_advice()}")
            short = f"; short of {_which(lack)}" if lack else ""
            print(f"[Engines] {title} gave up after {took:.0f} s: {why} (last state: {last}{short})", flush=True)
            if lack and lack["ram"]:
                print(memory.shortage_line(), flush=True)
            self._clock = None
            return NoRoom(why, lack)

        while True:
            rows = magnitude.on_disk()
            m = next((r for r in rows if r["id"] == model_id), {})
            now = time.monotonic()
            pct = f" {m['fraction'] * 100:.0f}%" if m.get("fraction") is not None else ""
            last = f"{m.get('state') or 'not listed'}{' ' + m['stage'] if m.get('stage') else ''}{pct}"
            if m.get("loaded"):
                if self._clock:
                    print(self._clock.line(), flush=True)
                self._clock = self.loading = None
                route.blocked = ""
                self._step("model", "done", title)
                return
            # A moment's grace: the failure of an earlier try can still be showing.
            if m.get("load_error") and now - began > LOAD_GRACE_S:
                raise give_up(f"{title} could not be loaded: {m['load_error']}", m["lack"])
            if stop():
                raise EngineError("Stopped.")
            if m.get("stage"):
                if self._clock:
                    self._clock.saw(m["stage"])
                if (m["stage"], m["fraction"]) != seen:
                    seen, moved = (m["stage"], m["fraction"]), now
                words = STAGES.get(m["stage"], "Loading")
                self._report(model_id, title, words, m["fraction"])
                if now - moved > LOAD_STUCK_S:
                    raise give_up(f"{title} is stuck: {words}{pct}, no progress for {LOAD_STUCK_S / 60:.0f} minutes "
                                  f"(Magnitude's stage: {m['stage']}).")
            elif any(r["state"].startswith("Stopping") for r in rows):     # the model before it, after its reply
                if now - moved > LOAD_STUCK_S:
                    raise give_up(f"{title} is stuck: Magnitude does not finish stopping the model before it.")
            elif now - moved > LOAD_LOST_S:
                if asked_again:
                    raise give_up(f"{title} was stopped twice while it was loading ({last}). Another program may be "
                                  "using Magnitude.")
                print(f"[Engines] {title} is not loading any more ({last}), asking for it again", flush=True)
                asked_again = True
                magnitude.load(model_id)
                moved = time.monotonic()
            time.sleep(0.5)

    def _report(self, model_id: str, title: str, words: str, fraction: float | None = None) -> None:
        now = {"id": model_id, "name": title, "stage": words,
               "pct": None if fraction is None else max(0, min(100, int(fraction * 100)))}
        if now != self.loading:
            self.loading = now
            self._step("model", "doing", f"Loading {title}: {words}", now["pct"])

    # --- the graphics card, shared with a local voice --------------------------------------------

    def _voice_on_card(self) -> set[str]:
        """The parts of the voice in use that run on this computer's graphics card."""
        cm = self._config()
        if cm.get_provider_mode() != "pipeline":
            return set()
        pipe, parts = cm.get_pipeline(), set()
        if str(pipe.get("tts") or "").split("@")[0] == "qwen3_tts":
            parts.add("qwen3_tts")
        ears = str(pipe.get("stt") or "")
        if ears in ("whisper", "whisper@local") and str(
                cm.get_provider_config(ears).get("device") or "").strip().lower().startswith("cuda"):
            parts.add("whisper")
        return parts

    def _speaks_with(self) -> str:
        if "qwen3_tts" not in self._voice_on_card():
            return ""
        cm = self._config()
        from providers.tts_qwen3 import wanted_model

        return wanted_model(cm.get_provider_config(str(cm.get_pipeline().get("tts"))))

    def _missing_voice(self) -> set[str]:
        return {p for p in self._voice_on_card() if route.voice.get(p) != "ready"}

    def _reserve_for_voice(self) -> int:
        """Its whole size until it has loaded, then what it takes on top while it speaks."""
        if self._missing_voice():
            return magnitude.VRAM_FOR_VOICE
        if "qwen3_tts" not in self._voice_on_card():
            return magnitude.VRAM_MARGIN
        return route.voice_needs.get("qwen3_tts", magnitude.VOICE_SPEAKS) + magnitude.VOICE_MARGIN

    def _await_voice(self, say: Callable[[str], None], stop: Callable[[], Any]) -> None:
        end = time.monotonic() + (0 if self._gave_up_on_voice else VOICE_WAIT_S)
        while missing := self._missing_voice():
            if time.monotonic() > end or any(route.voice.get(p) == "failed" for p in missing):
                self._gave_up_on_voice = True       # its room is kept free instead
                return
            if stop():
                raise EngineError("Stopped.")
            say("Waiting for the voice, which loads first")
            time.sleep(0.2)

    def _make_room(self, model: dict[str, Any] | None, say: Callable[[str], None], stop: Callable[[], Any]) -> None:
        """Before a load: the voice first, then have Magnitude keep free only what the voice still needs on the
        graphics card, and the RAM that other apps are to have."""
        self._await_voice(say, stop)
        card, ram = magnitude.limits()
        self._own_ram = "" if not ram or self._set_by_jarvis(ram) else f"{ram / 1024**3:.0f} GB"
        self._ram_limit = ram
        self._tight = ("", "")
        self._card_limit, self._own_limits, self._limits_read = card or 0, card is None, True
        size = int(magnitude.marked(self._reserve_for_voice()))
        # The user's own limit stays, and so does one that is hardly more than needed.
        near = card is not None and -magnitude.STEP < card - size <= 2 * magnitude.STEP
        want = "" if near or not self._reserve_is_ours(card) else str(size)
        # A model that is on the graphics card alone leaves the RAM as it is.
        needs = (model["ram"] if model["fits"] else model["ram_only"]) if model else 0
        unknown = bool(model and ram and not model["fits"] and not needs)     # JARVIS's limit may be in its way
        shares = card is not None and not self._own_ram and (needs or unknown or (model and model["where"] == "ssd"))
        if self._jobs and not self._away:
            return                  # Hermes is thinking with the model in memory
        self._set_limits(want, (model, None if unknown else needs) if shares else None, stop)
        if model:
            self.lowered(model["id"])       # forgets one that the user has changed since
        if model and model["where"] in ("gpu", "ram"):
            self._choose_context(model, say)
        if needs:
            self._warn_if_tight(model["id"], model["name"], needs)

    def _reserve_is_ours(self, card: int | None) -> bool:
        """Versions before the mark saved it as "3G", and the first of them always set 5G."""
        old = str(self.conf.get("reserve") or "5G")
        return magnitude.set_by_jarvis(card) or (old.endswith("G") and magnitude.is_size(card, old))

    def _say_card(self) -> None:
        by = "JARVIS" if self._reserve_is_ours(self._card_limit) else "you"
        holds = route.voice_holds.get("qwen3_tts", 0) if self._speaks_with() else 0
        if line := memory.card_line(holds, self._card_limit, by):
            print(line, flush=True)

    def _unreserved(self) -> str:
        """Only said: a reserve could keep out a model that loads without one."""
        if not self._limits_read or self._card_limit or self._own_limits or not self._voice_on_card():
            return ""
        return ("Nothing is reserved on the graphics card for the voice: Magnitude's VRAM reserve is on automatic, and "
                "JARVIS leaves it there.")

    def least_context(self, model_id: str) -> int:
        """JARVIS never gives a model less than this by itself."""
        return hermes.MIN_CONTEXT if model_id in (self.brain, self._brain_until) and hermes.installed() else 0

    def lowered(self, model_id: str) -> dict[str, Any]:
        """What JARVIS remembers of the smaller context it gave a model. Forgotten once Magnitude has another one,
        because then the user chose that."""
        saved = self.conf.get("contexts") or {}
        ours = saved.get(model_id) or {}
        if ours.get("size"):
            with suppress(EngineError, TypeError, ValueError):
                if magnitude.pinned_context(model_id) != ours["size"]:
                    self._save(contexts={**saved, model_id: None})
                    return {}
        return ours

    def _own_contexts(self) -> list[dict[str, Any]]:
        """Models that got a smaller context on the card, so that it can be undone there."""
        names = {m["id"]: m["name"] for m in self._models}
        return [{"id": i, "name": names.get(i, i), "size": c["size"]}
                for i, c in (self.conf.get("contexts") or {}).items() if c and c.get("size")]

    def _choose_context(self, model: dict[str, Any], say: Callable[[str], None]) -> None:
        """Less context when that keeps a model on the graphics card, and the usual one when it isn't needed."""
        saved = self.conf.get("contexts") or {}
        ours, free = saved.get(model["id"]) or {}, memory.card().get("free")
        if free is None or ours.get("normal") or ours.get("failed") or ours.get("before"):
            return
        try:
            least = self.least_context(model["id"])
            found = magnitude.context_for(model["id"], free - self._card_limit, bool(ours), least)
            if not found or found[0] == ours.get("size", found[1]):
                return
            size, usual = found
            say(f"Setting a {size // 1024}K context")
            magnitude.set_context(model["id"], size if size != usual else 0)
        except (EngineError, KeyError, TypeError, ValueError) as e:
            print(f"[Engines] {model['name']} keeps its context: {e}", flush=True)
            return
        self._save(contexts={**saved, model["id"]: {"size": size, "before": 0} if size != usual else None})
        self._refit = True
        print(f"[Engines] {model['name']}: {size // 1024}K context instead of "
              f"{(usual if size != usual else ours['size']) // 1024}K, " + (
                  "to keep more of it on the graphics card" if size != usual else
                  "because Hermes needs 64K" if ours["size"] < least else "there is room again"), flush=True)

    def _normal_context(self, model_id: str) -> None:
        """What the model had before JARVIS gave it less."""
        ours = self.lowered(model_id)
        if not ours.get("size"):
            self.publish()
            return
        with self._quiet("model"), route.hold():
            if route.quiet(REPLY_WAIT_S, self._cancel.is_set):
                magnitude.set_context(model_id, ours["before"])
                self._save(contexts={**self.conf["contexts"], model_id: {"normal": True}})
        if model_id == self.talking:
            self._use(model_id, "talking")

    def _look_at_limits(self) -> None:
        with suppress(EngineError):
            card, self._ram_limit = magnitude.limits()
            self._card_limit, self._own_limits, self._limits_read = card or 0, card is None, True

    def _tool_limits(self) -> dict[str, str]:
        saved = self._config().get_provider_config(SERVICE)
        if saved.get("base_url") != magnitude.BASE_URL:
            return {}
        return {k: str(saved[k]) for k in ("max_tools", "max_tool_chars") if saved.get(k)}

    def _set_by_hand(self) -> list[str]:
        """Limits that JARVIS didn't set, or can't tell that it did. It keeps to them until RESET TO AUTOMATIC."""
        own = []
        if self._card_limit and not self._reserve_is_ours(self._card_limit):
            own.append(f"{self._card_limit / 1e9:.1f} GB of graphics memory kept free")
        if self._ram_limit and not self._set_by_jarvis(self._ram_limit):
            own.append(f"at most {self._ram_limit / 1e9:.1f} GB of RAM")
        if self._own_limits:
            own.append("other memory limits in Magnitude")
        tools = self._tool_limits() if self.conf.get("enabled") else {}
        if tools:
            own.append(" and ".join(f"{v} {what}" for k, what in (
                ("max_tools", "tools"), ("max_tool_chars", "characters of tools")) if (v := tools.get(k))))
        return own

    def _reset(self) -> None:
        """RESET TO AUTOMATIC: every limit goes, whoever set it, and the talking model loads afresh. A context the
        user chose is not one of them: it stays, or comes back when JARVIS had lowered it."""
        self._start_magnitude()
        with self._quiet("model"):
            self._step("model", "doing", "Resetting the limits")
            with route.hold():
                if not route.quiet(REPLY_WAIT_S, self._cancel.is_set):
                    raise EngineError("The reply did not end, so nothing was reset.")
                self._unload()
                magnitude.reset_limits()
                card = magnitude.marked(self._reserve_for_voice())
                magnitude.set_limits(card)
                for model_id in self.conf.get("contexts") or {}:
                    if (ours := self.lowered(model_id)).get("size"):
                        magnitude.set_context(model_id, ours.get("before") or 0)
                self._save(reserve=card, ram_max="", contexts={})
                self._config().save_providers(creds={SERVICE: {"max_tools": "", "max_tool_chars": ""}})
        self._look_at_limits()
        print("[Engines] limits reset to automatic: graphics memory, RAM, context and tools", flush=True)
        if self.talking:
            self._use(self.talking, "talking")
        else:
            self._show_model()

    def _follow_the_context(self) -> None:
        """The voice connects again when its model got less context than its tools were chosen for."""
        if self._refit and self.answering and self._talks_with_magnitude():
            self._wire(self.answering)
        self._refit = False

    def _set_by_jarvis(self, ram: int) -> bool:
        """A version before the mark saved its limit as "9G"; that one is known by its size until it is replaced."""
        old = str(self.conf.get("ram_max") or "")
        return magnitude.set_by_jarvis(ram) or (old.endswith("G") and magnitude.is_size(ram, old))

    def _set_limits(self, card: str = "", share: tuple[dict[str, Any], int | None] | None = None,
                    stop: Callable[[], Any] = lambda: False) -> None:
        """Magnitude stops its model to change these, so it happens between replies and with none in memory. Only
        then can be seen how much RAM there is."""
        with route.hold():
            if not route.quiet(REPLY_WAIT_S, stop):
                return
            self._unload()
            ram, most = "", 0
            if share and share[1] is None:
                ram = "auto"
            elif share:
                free, needs = memory.available(), share[1]
                spare = (free - self.keep_free * 10**9) // GIB
                if (on_card := memory.card().get("free")) and share[0]["fits"] and share[0]["where"] == "ram":
                    # No more than it has a use for: what the voice keeps off the card, and some to work with.
                    off = max(0, share[0]["card"] - (on_card - int(card or self._card_limit)))
                    spare = min(spare, math.ceil((needs + off) / GIB) + SPARE_RAM_GIB)
                most = max(1, spare, math.ceil(needs / GIB))
                print(f"[Engines] {free / 1e9:.1f} GB RAM free, {self.keep_free} GB to stay free for other apps: "
                      f"{share[0]['name']} may use up to {most * magnitude.GIB / 1e9:.1f} GB and needs "
                      f"{needs / 1e9:.1f} GB", flush=True)
                ram = magnitude.marked(most * magnitude.GIB)
                if self._ram_limit == int(ram):
                    ram = ""
            if card or ram:
                magnitude.set_limits(card, ram)
                self._save(**{k: v for k, v in (("reserve", card), ("ram_max", ram)) if v})
                if ram == "auto":
                    self._save(ram_max="")
                if card:
                    self._card_limit = int(card)
                if ram:
                    self._ram_limit = 0 if ram == "auto" else int(ram)

    def _tight_now(self) -> str:
        return "" if route.blocked or self._tight[0] != (route.stand_in or self.answering) else self._tight[1]

    def _watch_memory(self, title: str) -> None:
        """After a load: the memory in the console, twice, and a word on the card while other apps have less than
        they were to have. Nothing is reloaded or limited for it: that would cut the user off."""
        self._stop_watching()
        self._watch = threading.Event()
        limit = "none" if not self._ram_limit else (
            f"{self._ram_limit / 1e9:.1f} GB, set by {'JARVIS' if self._set_by_jarvis(self._ram_limit) else 'you'}")
        threading.Thread(target=self._see_memory, args=(title, limit, self._watch), name="memory-watch",
                         daemon=True).start()

    def _stop_watching(self) -> None:
        self._watch.set()
        self._low = self._spill = ""

    def _unload(self, *model_ids: str) -> None:
        self._stop_watching()
        magnitude.unload(*model_ids)
        self._card_settles()

    def _card_settles(self) -> None:
        """The driver gives memory back a little after a model has gone: until no more of it comes free."""
        end = time.monotonic() + CARD_WAIT_S
        free = memory.card().get("free")
        while free is not None and time.monotonic() < end:
            time.sleep(CARD_LOOK_S)
            now = memory.card().get("free", free)
            if now - free < 100 * 10**6:
                return
            free = now

    def _spilled(self) -> str:
        """Said while part of what belongs on the graphics card is in normal memory."""
        more = memory.graphics().get("shared", 0) - self._shared_before
        if more < SPILLED * (0.6 if self._spill else 1):
            return ""
        return (f"{more / 1e9:.1f} GB that belongs on the graphics card is in normal memory, which makes replies slow. "
                "Close programs that use the graphics card, or choose a smaller model or the 0.6B voice.")

    def _see_memory(self, title: str, limit: str, stop: threading.Event) -> None:
        def line(later: str = "") -> None:
            """Names what Magnitude has now, which another program may have changed."""
            with suppress(EngineError):
                models = magnitude.on_disk()
                if stop.is_set():       # another model is loading by now, and has its own lines
                    return
                now = self._see_loaded(models)
                what = f"with {_title(now)} loaded" if now else "with no model loaded"
                print(memory.after_line(later + what, limit, self.keep_free, now and now["holds"]), flush=True)

        line()
        self.publish()
        if words := memory.graphics_words():
            print(f"[Engines] graphics memory with {title} loaded: {words}", flush=True)
        if stop.wait(MEMORY_AGAIN_S):
            return
        line(f"{MEMORY_AGAIN_S:.0f} s later ")
        self.publish()
        looks = 0
        while True:
            looks += 1
            if looks % 10 == 0:         # a change made in Magnitude's own app shows within minutes
                was = self._loaded
                with suppress(EngineError):
                    models = magnitude.on_disk()
                    if stop.is_set():
                        return
                    self._see_loaded(models)
                if self._loaded != was:
                    self.publish()
            free, want = memory.available() / 1e9, self.keep_free
            # Half a GB more before it is taken back, so that it doesn't come and go.
            low = free < want + (0.5 if self._low else 0)
            said = (f"{free:.1f} GB of RAM is free now, less than the {want} GB meant for other apps. Close some, or "
                    "switch the model off and on again to fit it to what is free.") if low else ""
            spill = self._spilled()
            if (said, spill) != (self._low, self._spill) and not stop.is_set():
                for now, was in ((said, self._low), (spill, self._spill)):
                    if now and not was:
                        print(f"[Engines] {now}", flush=True)
                self._low, self._spill = said, spill
                self.publish()
            if stop.wait(MEMORY_LOOK_S):
                return

    def _warn_if_tight(self, model_id: str, name: str, needs: int) -> None:
        left = memory.available() - needs
        if left < self.keep_free * 1e9:
            leaves = f"only {left / 1e9:.1f} GB" if left >= 5e8 else "nothing"
            self._tight = (model_id, f"{name} uses about {needs / 1e9:.0f} GB of RAM and left {leaves} "
                                     "for other apps when it loaded.")
            print(f"[Engines] {self._tight[1]}", flush=True)

    @property
    def keep_free(self) -> int:
        """GB of RAM for the other apps."""
        saved = self.conf.get("keep_free")
        return saved if saved in KEEP_FREE else KEEP_FREE_DEFAULT

    def _keep_free(self, size: Any) -> None:
        if size in KEEP_FREE and size != self.keep_free:
            self._save(keep_free=size)
            self.publish("Used from the next time a model loads.")
        else:
            self.publish()

    def _all_models(self) -> list[dict[str, Any]]:
        """The list on the card. RAM that the loaded model holds is there for the next one."""
        held = sum(m["ram"] for m in self._models if m["loaded"])
        limited = bool(self.conf.get("ram_max")) and not self._own_ram
        free = memory.card().get("free")
        room = None if free is None else (
            free + sum(m["card"] for m in self._models if m["loaded"]) - self._reserve_for_voice())
        found = magnitude.models(room=room, spare=memory.available() + held - self.keep_free * 10**9,
                                 most=memory.total() if limited else 0)
        self._learn_facts(found)
        self._see_loaded(found)
        return found

    def _see_loaded(self, models: list[dict[str, Any]]) -> dict[str, Any] | None:
        """What is in memory, from Magnitude and not from the choice that JARVIS saved."""
        now = next((m for m in models if m["loaded"]), None)
        self._loaded = None
        if now:
            other = ""
            if now["id"] != self.talking:
                other = ("Hermes is thinking with it. The TALKING model comes back after its job."
                         if now["id"] == route.stand_in else
                         f"This is not the TALKING model{f', {self._name(self.talking)}' if self.talking else ''}. "
                         "Press TALKING on the one you want.")
            self._loaded = {"name": _title(now), "where": memory.split(now["holds"]) if now["holds"] else "",
                            "other": other}
        return now

    def _learn_facts(self, models: Iterable[dict[str, Any] | None]) -> None:
        """How big each model is and how much context it gets: the voice's tools are fitted to that. Saved,
        because the voice connects before Magnitude has answered."""
        new = {m["id"]: {"context": m["context"], "params": m["params"]} for m in models if m and m["context"]}
        if any(route.facts.get(k) != v for k, v in new.items()):
            route.facts.update(new)
            self._save(facts=dict(route.facts))

    # --- ahead of the first question ---------------------------------------------------------------

    def _config(self) -> Any:
        from jarvis import compat

        compat.activate()
        from memory import config_manager as cm

        return cm

    def _talks_with_magnitude(self) -> bool:
        cm = self._config()
        return cm.get_provider_mode() == "pipeline" and str(cm.get_pipeline().get("llm") or "") == SERVICE

    def _stop_others(self, keep: str) -> None:
        """A model that Magnitude brought back by itself would have to be swapped out again."""
        others = [m["id"] for m in magnitude.on_disk() if m["in_memory"] and m["id"] != keep]
        if others:
            print(f"[Engines] stopping {', '.join(self._name(i) for i in others)}: not the TALKING model", flush=True)
            magnitude.unload(*others)

    def _load_ahead(self) -> None:
        """Load the talking model in the background, when it is the voice's. Questions wait from now on."""
        self._on_card, self._voice_model = self._voice_on_card(), self._speaks_with()
        if not self.talking and self.conf.get("model") is not None:
            self._nobody_talks()
        if not self.talking or not self._talks_with_magnitude() or (self._ahead and self._ahead.is_alive()):
            return
        route.blocked = ""
        hold = route.hold()
        hold.__enter__()
        self._ahead = threading.Thread(target=self._go_ahead, args=(hold,), name="local-engines-ahead", daemon=True)
        self._ahead.start()

    def _go_ahead(self, hold: Any) -> None:
        def unwanted() -> bool:
            return self._closing or not self.conf.get("enabled") or not self._talks_with_magnitude()

        cleared = False
        try:
            while True:
                with self._swap:
                    model = self.answering
                    if not model or unwanted() or self._away or route.blocked:
                        break               # the end of the job brings the talking model back
                    if self._clock and self._clock.model_id == model:
                        m = magnitude.find_model(model)
                        if not m or not (m["loaded"] or m["stage"]):
                            break           # whoever came between left it out
                    if not cleared:
                        cleared = True
                        self._unload_ollama()
                        self._stop_others(model)
                    try:
                        self._load(model, lambda: self._swap.wanted or unwanted(),
                                   "ahead of the first question")
                        break
                    except EngineError as e:
                        if unwanted():
                            break
                        if not self._swap.wanted:
                            log.warning("local engines: %s", e)
                            self._block(model, e)
                            self._step("model", "failed", self._explain(model, e) + self._retry())
                            return
                time.sleep(0.3)             # a job or a button goes first; the load itself carries on
            if model and self._steps["model"]["state"] == "doing" and not self._using:
                self._step("model", "done", f"{self._name(model)}, loads when needed")
        except Exception as e:  # noqa: BLE001  - it loads with the first question instead
            log.warning("local engines: loading ahead: %s", e)
        finally:
            hold.__exit__(None, None, None)
        self._follow_the_context()

    # --- Hermes's jobs (their own threads) -----------------------------------------------------

    def _service(self) -> str:
        """The service the user talks with; with Gemini as the voice, the one that does the side work."""
        cm = self._config()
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
        if not self.conf.get("enabled"):
            return
        if not self.brain:
            raise EngineError("No model is chosen for Hermes. Press BRAIN or TALKING on one in the ENGINE tab.")

        def stop() -> bool:
            return cancelled() or self._closing

        # A question that waits for the load ahead goes on waiting until the brain can answer it.
        with route.hold() if self._ahead and self._ahead.is_alive() else nullcontext():
            while not self._swap.acquire(timeout=0.5):
                if stop():
                    raise EngineError("Stopped.")
            self._bring_brain(self._brain_until or self.brain, stop, loading)

    def _bring_brain(self, brain: str, stop: Callable[[], bool], loading: Callable[[str], None]) -> None:
        """With the swap lock held; lets go of it."""
        try:
            home = self._home()
            if route.stand_in == brain or (home == "magnitude" and brain == self.answering):
                return
            row = magnitude.find_model(brain)
            loading(_title(row) if row else brain)
            self._away = True
            with route.hold():
                self._unload_ollama()
                self._load(brain, stop, "the brain, for a Hermes job")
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
                    self._block(self.answering, e)
                    self._step("model", "failed", self._explain(self.answering, e) + self._retry())
        self._follow_the_context()

    def _come_back(self, home: str) -> None:
        with route.hold():
            route.stand_in = ""
            if self.conf.get("enabled") and magnitude.helper.healthy():
                if home == "ollama":
                    self._unload(self.answering, self.brain, self._brain_until)
                elif self.answering:
                    self._load(self.answering, lambda: self._jobs or self._closing or self._home() != home,
                               "the talking model, after the Hermes job")
                    if self._instead:
                        self._step("model", "failed", self._instead_why)
                else:
                    self._nobody_talks()
                    self._unload()
                    self._show_model()
        self._away = False
        if self._steps["model"]["state"] == "doing":        # the brain's own load was stopped
            self._step("model", "done", "Loads when needed")
        if home == "ollama":
            self._load_ollama()

    def voice_moved(self) -> None:
        """The ENGINE tab saved. Ollama and Magnitude don't share memory, so the one the user left is emptied
        before the voice reconnects."""
        if self._wiring or not supported() or not self.conf.get("enabled"):
            return
        from memory import config_manager as cm

        picked = str(cm.get_provider_config(SERVICE).get("model") or "")
        if picked and picked not in (self.talking, self._picked):       # typed or chosen in the service's own form
            brain = self._chosen_brain()
            route.chosen(self.answering, picked)
            self._instead = ""
            self._save(model=picked, brain=brain)
        self._picked = picked
        speaks = self._speaks_with()
        left = bool(self._voice_model) and not speaks       # for a voice that isn't on the graphics card
        if self._voice_model and speaks != self._voice_model:
            route.voice.pop("qwen3_tts", None)      # another size: it loads like a new voice
            route.voice_needs.pop("qwen3_tts", None)
            route.voice_holds.pop("qwen3_tts", None)
            self._save(contexts={k: {**c, "failed": False} if c and c.get("failed") else c
                                 for k, c in (self.conf.get("contexts") or {}).items()})
        if self._voice_model and speaks and speaks != self._voice_model:
            added = {"qwen3_tts"}
        else:
            added = (self._voice_on_card() - self._on_card) & self._missing_voice()
        self._voice_model = speaks
        self._on_card, self._gave_up_on_voice, route.blocked = self._voice_on_card(), False, ""
        with self._swap:
            if self._jobs or self._away:            # the end of the job sees to it
                if added:
                    self.publish("Hermes is using the graphics card, so the new voice may be slow until its job ends.")
                return
            try:
                service = self._service()
                if left:
                    from providers import tts_qwen3

                    tts_qwen3.release()
                if (added or left) and magnitude.helper.healthy():
                    # The voice loads into the free card as it reconnects, and the model after it.
                    self._clock = None
                    self._unload(self.answering, self.brain)
                if service == SERVICE:
                    self._unload_ollama()
                elif service == OLLAMA and magnitude.helper.healthy():
                    self._unload(self.answering, self.brain)
            except EngineError as e:
                self.publish(f"Magnitude's model could not be put out of memory: {e}")
        if magnitude.helper.healthy():
            self._load_ahead()
        self.publish()

    def _turn_off(self) -> None:
        self._save(enabled=False)
        route.stand_in = route.blocked = ""
        self._instead = ""
        if self._ahead:
            self._ahead.join(10)
        hermes.helper.stop()
        magnitude.helper.stop()
        self._look()
        self.note = "Off. Choose Ollama or Gemini below if JARVIS was using Magnitude."

    # --- the rest of JARVIS ------------------------------------------------------------------

    def _wire(self, model_id: str) -> None:
        self._refit = False
        self._wiring = True         # its save comes back through voice_moved
        try:
            self._save_providers(model_id)
        finally:
            self._wiring = False

    def _forget_old_tool_limits(self) -> None:
        """20 tools and 16000 characters were JARVIS's own old limits: written as if the user had chosen them, and
        later given as the figures to type by hand for a small model. Both are worked out from the model now. Once:
        whoever types that pair after this means it."""
        if self.conf.get("own_tool_limits") == 2:
            return
        from jarvis import compat

        compat.activate()
        from memory import config_manager as cm

        saved = cm.get_provider_config(SERVICE)
        if (saved.get("base_url") == magnitude.BASE_URL
                and (str(saved.get("max_tools")), str(saved.get("max_tool_chars"))) == ("20", "16000")):
            cm.save_providers(creds={SERVICE: {"max_tools": "", "max_tool_chars": ""}})
            print("[Magnitude] The tool limits 20 and 16000 were an old default, so they are automatic from now on: "
                  "JARVIS works them out from the model. Type other figures in the ENGINE tab to set your own.")
        self._save(own_tool_limits=2)

    def _save_providers(self, model_id: str) -> None:
        """Make Magnitude the local model wherever Ollama was. Ollama stays in the list to go back to."""
        from jarvis import compat

        compat.activate()
        from memory import config_manager as cm

        self._forget_old_tool_limits()
        creds = {"base_url": magnitude.BASE_URL, "model": model_id, "catalog": "magnitude"}
        pipe = dict(cm.get_pipeline())
        if str(pipe.get("llm") or "") in REPLACES:
            pipe["llm"] = SERVICE
        side, coding = cm.get_sidecar_provider(), cm.get_coding_provider()
        # An empty side or coding slot means Gemini, which is the user's choice to keep.
        change = {"pipeline": pipe, "sidecar": SERVICE if side and side in REPLACES else side,
                  "coding": SERVICE if coding and coding in REPLACES else coding,
                  "creds": {SERVICE: creds}}
        engine = getattr(self.a, "engine", None)
        if getattr(engine, "live", None) is not None and self._loop is not None:
            # The ENGINE tab's own save: it also reconnects the voice with the new model.
            asyncio.run_coroutine_threadsafe(
                engine.handle({"type": "engine.save", "mode": cm.get_provider_mode(), **change}), self._loop).result(60)
        else:
            cm.save_providers(**change)

    def _unload_ollama(self) -> bool:
        """Two model servers don't fit on one graphics card. Ollama itself keeps running. True if it held one."""
        import httpx

        held = False
        try:
            with httpx.Client(trust_env=False, timeout=10) as c:
                for m in c.get(f"{OLLAMA_URL}/api/ps").json().get("models") or []:
                    held = True
                    c.post(f"{OLLAMA_URL}/api/generate", json={"model": m["name"], "keep_alive": 0})
                end = time.monotonic() + 15
                while c.get(f"{OLLAMA_URL}/api/ps").json().get("models") and time.monotonic() < end:
                    time.sleep(0.3)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            pass  # not installed or not running
        return held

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
        self._stop_watching()
        for thread in (self._worker, self._ahead):
            if thread is not None:
                thread.join(5)
        hermes.helper.stop()
        magnitude.helper.stop()
