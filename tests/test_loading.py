"""Loading models: ahead of the first question, beside a voice on the same graphics card, and when it goes wrong."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_ask_hermes import ANSWER
from test_local_engines import card, fake, providers, unused_port  # noqa: F401  - fixtures
from test_model_roles import hear, pc, pytestmark, until, voice  # noqa: F401  - fixtures

from jarvis.engines import local, magnitude, route

G = 10**9
TUNED = [["queued", 0], ["optimizing", 0.25], ["optimizing", 0.5], ["loading_weights", 0.8], ["finalizing", 0.99]]


@pytest.fixture
def boot(pc, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    """JARVIS as it starts: everything chosen, nothing in memory."""
    models = pc.fake.read()["models"]
    for m in models.values():
        m["residencyState"] = {"_tag": "Unloaded"}
    pc.fake.write(models=models, calls=[], killed=[], limits={"vram": {"reserveBytes": G}})
    pc.engines._save(reserve="")        # as the first versions left it: they always set 5G

    def start(wait: bool = True, **state: Any) -> None:
        pc.fake.write(**state)
        pc.engines.autostart(None)
        if wait:
            until(idle, 30)

    def idle() -> bool:
        return pc.engines._worker is None and not (pc.engines._ahead and pc.engines._ahead.is_alive())

    def press(model: str, role: str = "talking") -> None:
        asyncio.run(pc.engines.handle({"type": "engines.use", "id": model, "role": role}))

    def model_step() -> dict[str, Any]:
        return next(s for s in pc.card.seen[-1]["steps"] if s["id"] == "model")

    def reserves() -> list[str]:
        said = [int(s) for s in limits_set("--vram-reserve")]
        assert all(magnitude.set_by_jarvis(n) for n in said)
        return [f"{n / 1e9:.1f}" for n in said]

    def ram_limits() -> list[str]:
        said = [int(s) for s in limits_set("--ram-max")]
        assert all(magnitude.set_by_jarvis(n) for n in said)
        return [f"{n // 1024**3}G" for n in said]

    def limits_set(flag: str) -> list[str]:
        said = [c.split() for c in pc.fake.read()["calls"] if c.startswith("memory set")]
        return [c[c.index(flag) + 1] for c in said if flag in c]

    def gpu_voice(state: str = "") -> None:
        pc.providers.save_providers(pipeline={"llm": local.SERVICE, "tts": "qwen3_tts"})
        route.voice_needs["qwen3_tts"] = 0
        if state:
            route.voice["qwen3_tts"] = state

    pc.start, pc.idle, pc.push, pc.model_step = start, idle, press, model_step
    pc.reserves, pc.gpu_voice, pc.ram_limits = reserves, gpu_voice, ram_limits
    yield pc
    pc.fake.write(slow=0, stuck=0)


def asked(pc) -> list[str]:  # noqa: F811
    """The models requests reached the server for."""
    log = Path(str(pc.fake.dir / "state.json") + ".asked")
    return log.read_text().split() if log.exists() else []


# --- ahead of the first question ------------------------------------------------------------------


def test_the_talking_model_loads_with_jarvis_and_shows_how_far_it_is(boot, capsys) -> None:
    boot.start(slow=6, stages=TUNED)
    assert boot.loads() == ["quick"] and boot.in_memory() == ["quick"] and not route.held()
    shown = [e["loading"] for e in boot.card.seen if e["loading"]]
    assert {"id": "quick", "name": "QUICK Q4", "stage": local.STAGES["optimizing"], "pct": 25} in shown
    assert {"id": "quick", "name": "QUICK Q4", "stage": "Reading the model from disk", "pct": 80} in shown
    assert boot.card.seen[-1]["loading"] is None and boot.model_step()["detail"] == "QUICK Q4"
    out = capsys.readouterr().out
    lines = [x for x in out.splitlines() if "loaded in" in x]
    assert len(lines) == 1 and lines[0].startswith("[Engines] QUICK Q4 loaded in ")
    total, tuning, reading, other = (int(w.strip("(),")) for w in lines[0].split() if w.strip("(),").isdigit())
    assert tuning >= 1 and abs(total - tuning - reading - other) <= 1
    assert "[Engines] QUICK Q4: optimizing at " in out and "[Engines] QUICK Q4: loading_weights at " in out
    assert "[Engines] loading QUICK Q4: ahead of the first question" in out


@pytest.mark.parametrize("choice", [{"mode": "gemini"}, {"pipeline": {"llm": local.OLLAMA}}])
def test_nothing_loads_ahead_for_another_voice(boot, choice: dict[str, Any]) -> None:
    boot.providers.save_providers(**choice)
    boot.start()
    assert boot.loads() == [] and not route.held()


def test_a_question_meanwhile_waits_for_that_one_load(boot) -> None:
    boot.start(wait=False, slow=4)
    until(lambda: route.held())
    assert hear(voice(boot)) == "quick/none"
    until(boot.idle)
    assert boot.loads() == ["quick"] and asked(boot) == ["quick"]


def test_a_job_goes_before_the_load_ahead(boot) -> None:
    boot.start(wait=False, slow=1000)
    until(lambda: boot.loads() == ["quick"])
    boot.fake.write(slow=0)
    worker = boot.ask([ANSWER])
    until(lambda: boot.said and boot.settled() and boot.idle())
    assert worker.seen == [(["clever"], "clever")]
    assert boot.loads() == ["quick", "clever", "quick"] and boot.in_memory() == ["quick"] and not route.held()


def test_a_job_with_the_same_model_keeps_the_load_ahead(boot) -> None:
    boot.engines._save(brain="quick")
    boot.start(wait=False, slow=5)
    until(lambda: boot.loads() == ["quick"])
    boot.ask([ANSWER])
    until(lambda: boot.said and boot.settled() and boot.idle())
    assert boot.loads() == ["quick"] and boot.in_memory() == ["quick"]


def test_a_button_goes_before_the_load_ahead(boot) -> None:
    boot.start(wait=False, slow=1000)
    until(lambda: boot.loads() == ["quick"] and boot.engines._worker is None)
    boot.fake.write(slow=0)
    boot.push("huge")
    until(lambda: boot.engines.talking == "huge" and boot.idle())
    assert boot.loads() == ["quick", "huge"] and boot.in_memory() == ["huge"] and not route.held()


def test_seeing_is_read_from_the_server_and_never_saved_while_loading(boot) -> None:
    saved: list[Any] = []
    llm = voice(boot)
    with route.hold():
        route.known.clear()
        assert llm.ensure_vision_known(saved.append) is False and saved == []
    route.known.update(magnitude.abilities())
    assert llm.ensure_vision_known(saved.append) is True and saved[0]["vision"] == "1"
    assert asked(boot) == []


# --- the graphics card, shared with the voice -------------------------------------------------------


def test_the_voice_loads_first_and_then_only_a_margin_is_kept_free(boot) -> None:
    """The PC: 5G set by an earlier JARVIS, of a card on which the voice then takes 5 of the 16 GB."""
    boot.gpu_voice("loading")
    boot.start(wait=False, limits={"vram": {"reserveBytes": 5 * G}}, card={"total": 16, "voice": 0})
    until(lambda: any("Waiting for the voice" in (e["loading"] or {}).get("stage", "") for e in boot.card.seen))
    assert boot.loads() == [] and boot.reserves() == []
    boot.fake.write(card={"total": 16, "voice": 5})     # 8 GB would not fit beside another 5 kept free
    route.voice["qwen3_tts"] = "ready"
    until(boot.idle)
    assert boot.reserves() == ["0.5"] and boot.in_memory() == ["quick"] and boot.fake.read()["killed"] == []
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.reserves() == ["0.5"]        # it has the right value already


@pytest.mark.parametrize("state", ["failed", "loading"])
def test_a_voice_that_never_comes_keeps_its_room(boot, monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    monkeypatch.setattr(local, "VOICE_WAIT_S", 0.5)
    boot.gpu_voice(state)
    boot.start(limits={"vram": {"reserveBytes": 5 * 1024**3}})
    assert boot.reserves() == [] and boot.in_memory() == ["quick"]


@pytest.mark.parametrize("limits", [
    {"vram": {"reserveBytes": 4 * G}}, {"vram": {"reserveBytes": 5 * G, "maxBytes": 12 * G}},
    {"vram": {"reserveBytes": 5 * G}, "host": {"reserveBytes": G}}, {"devices": {"a": {"reserveBytes": 5 * G}}}])
def test_the_users_own_limits_are_left_alone(boot, limits: dict[str, Any]) -> None:
    boot.start(limits=limits)
    boot.press(type="engines.setup")
    assert boot.reserves() == [] and boot.fake.read()["limits"] == limits


def test_the_reserve_never_changes_during_a_reply(boot) -> None:
    models = boot.fake.read()["models"]
    models["quick"]["residencyState"] = {"_tag": "Ready"}
    boot.fake.write(models=models, limits={"vram": {"reserveBytes": 5 * G}})
    with route.using(route.BASE_URL):
        boot.push("huge")
        time.sleep(1.5)
        assert boot.reserves() == [] and boot.in_memory() == ["quick"]
    until(lambda: boot.engines.talking == "huge" and boot.idle())
    assert boot.reserves() == ["1.1"] and boot.fake.read()["killed"] == []


def test_a_voice_switched_on_later_loads_before_the_model_comes_back(boot) -> None:
    boot.start(card={"total": 16, "voice": 0})
    boot.gpu_voice()
    boot.engines.voice_moved()
    assert boot.in_memory() == []           # free before the voice reconnects
    time.sleep(0.6)
    assert boot.loads() == ["quick", "quick"]       # loaded, stopped
    boot.fake.write(card={"total": 16, "voice": 5})
    route.voice["qwen3_tts"] = "ready"
    until(boot.idle)
    assert boot.loads() == ["quick", "quick", "quick"] and boot.in_memory() == ["quick"]
    boot.engines.voice_moved()                      # saving again changes nothing
    until(boot.idle)
    assert len(boot.loads()) == 3


@pytest.mark.parametrize(("needs", "kept"), [(1_100_000_000, "1.6"), (300_000_000, "0.8"), (None, "2.6")])
def test_the_voice_keeps_what_it_takes_to_speak(boot, needs: int | None, kept: str) -> None:
    """Idle, it holds less than while it speaks. A model that filled the difference made every reply silent."""
    boot.gpu_voice("ready")
    route.voice_needs.clear()
    if needs is not None:
        route.voice_needs["qwen3_tts"] = needs
    boot.start(limits={"vram": {"reserveBytes": 5 * G}}, card={"total": 24, "voice": 4})
    assert boot.reserves() == [kept] and boot.in_memory() == ["quick"]


def test_a_lighter_voice_loads_into_a_free_card_and_the_reserve_follows(boot) -> None:
    big, small = "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
    boot.providers.save_providers(creds={"qwen3_tts": {"model": big}})
    boot.gpu_voice("ready")
    route.voice_needs["qwen3_tts"] = 2 * 10**9
    boot.start(card={"total": 24, "voice": 6}, limits={"vram": {"reserveBytes": 5 * G}})
    boot.engines.voice_moved()
    until(boot.idle)
    assert boot.reserves() == ["2.6"] and boot.loads() == ["quick"]
    boot.providers.save_providers(creds={"qwen3_tts": {"model": small}})
    boot.engines.voice_moved()
    assert boot.in_memory() == [] and "qwen3_tts" not in route.voice        # free before the voice reconnects
    route.voice_needs["qwen3_tts"] = 900_000_000
    route.voice["qwen3_tts"] = "ready"
    until(boot.idle)
    assert boot.reserves() == ["2.6", "1.4"] and boot.in_memory() == ["quick"]


# --- switching --------------------------------------------------------------------------------------


def test_a_model_that_does_not_fit_leaves_the_old_one_answering(boot) -> None:
    boot.engines._save(brain="quick")
    boot.gpu_voice("ready")
    boot.start(card={"total": 16, "voice": 6.5})
    end = boot.press(type="engines.use", id="clever", role="talking")
    assert boot.model_step()["state"] == "failed"
    assert boot.model_step()["detail"] == (
        "CLEVER doesn't fit next to the voice: it needs 9 GB of graphics memory and 8.5 GB is free. "
        "1.0 GB more is kept free for speaking, as you set in Magnitude. A smaller context, down to 16K, "
        "was not enough. Press RESET TO AUTOMATIC below. "
        "QUICK is only standing in: CLEVER is tried again at the next start.")
    assert end["model"] == "clever" and boot.in_memory() == ["quick"] and boot.card.wired == ["quick"]
    assert hear(voice(boot)) == "quick/none" and not route.held()


def test_the_pcs_own_sentence_gives_the_numbers() -> None:
    said = ("Not enough GPU memory (VRAM) right now. This model needs 9 GB of GPU memory (VRAM) and 4 GB is available. "
            "Close other apps or services using the GPU, or choose a smaller model.")
    assert magnitude._lack({"message": said}) == {"needs": 9.0, "free": 4.0, "card": True, "ram": False, "disk": False}


def test_the_last_press_wins(boot) -> None:
    boot.start()
    boot.card.wired.clear()
    boot.fake.write(slow=1000)
    boot.push("huge")
    until(lambda: boot.loads()[-1] == "huge")
    assert boot.card.seen[-1]["switching"] is True
    boot.fake.write(slow=0)
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.loads() == ["quick", "huge", "clever"] and boot.in_memory() == ["clever"]
    assert boot.card.wired == ["clever"] and boot.model_step()["state"] == "done" and not route.held()


def test_a_question_held_by_a_switch_goes_to_the_new_model(boot) -> None:
    """Its session still names the old one, which would make Magnitude swap straight back."""
    boot.start()
    boot.fake.write(slow=4)
    boot.push("huge")
    until(lambda: route.held())
    assert hear(voice(boot)) == "huge/-"
    until(boot.idle)
    boot.press(type="engines.use", id="quick", role="talking")
    assert hear(voice(boot)) == "quick/none" and route.moved == {"huge": "quick"}


def test_a_request_stopped_by_a_switch_asks_once_more(boot) -> None:
    boot.start()
    llm, logged = voice(boot), []
    stopped = Path(str(boot.fake.dir / "state.json") + ".stopped")
    for ask in (lambda: hear(llm), lambda: llm.complete([])[0],
                lambda: asyncio.run(llm.warmup([{"role": "user", "content": "hi"}], log=logged.append)) or "quick/"):
        stopped.touch()
        before = len(asked(boot))
        assert ask().startswith("quick/") and len(asked(boot)) == before + 2
    assert len(logged) == 1 and "model warm" in logged[0]


def test_a_stopped_request_waits_for_the_model_that_is_coming(boot) -> None:
    boot.start()
    Path(str(boot.fake.dir / "state.json") + ".stopped").touch()
    got: list[str] = []
    asking = threading.Thread(target=lambda: got.append(hear(voice(boot))))
    asking.start()
    until(lambda: len(asked(boot)) == 1)
    with route.hold():
        time.sleep(1)
        assert got == [] and len(asked(boot)) == 1
    asking.join(10)
    assert got == ["quick/none"] and route._running == 0


# --- a load that goes wrong -------------------------------------------------------------------------


def test_a_load_that_was_stopped_is_asked_for_once_more(boot, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(local, "LOAD_LOST_S", 0.3)
    boot.start(lost=1)
    assert boot.loads() == ["quick", "quick"] and boot.in_memory() == ["quick"]
    assert "not loading any more (Stopped replacement), asking for it again" in capsys.readouterr().out


def test_a_load_that_is_stopped_twice_says_so(boot, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(local, "LOAD_LOST_S", 0.3)
    boot.start(lost=9)
    assert boot.loads() == ["quick", "quick"] and boot.model_step()["state"] == "failed"
    assert "stopped twice while it was loading (Stopped replacement)" in boot.model_step()["detail"]
    assert "(last state: Stopped replacement)" in capsys.readouterr().out and not route.held()


def test_a_load_stuck_at_queued_names_the_stage(boot, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(local, "LOAD_STUCK_S", 1)
    boot.start(stuck=1)
    assert boot.model_step()["state"] == "failed" and boot.loads() == ["quick"]
    assert "is stuck: Waiting for memory 0%" in boot.model_step()["detail"]
    assert "Magnitude's stage: queued" in boot.model_step()["detail"]
    assert "(last state: Loading queued 0%)" in capsys.readouterr().out and not route.held()


def test_a_slow_load_that_moves_is_waited_for(boot, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local, "LOAD_STUCK_S", 1.2)
    began = time.monotonic()
    boot.start(slow=8, stages=[["loading_weights", i / 10] for i in range(9)])
    assert time.monotonic() - began > 2.4 and boot.in_memory() == ["quick"]


def test_a_failed_load_shows_magnitudes_reason(boot) -> None:
    boot.start(short=["quick"])
    assert boot.model_step()["state"] == "failed" and not route.held()
    assert boot.model_step()["detail"] == (
        "QUICK doesn't fit (needs 61 GB of RAM, 20.5 GB free). No model is loaded. Press TALKING to try again.")


# --- when no model fits -----------------------------------------------------------------------------


def test_a_failed_load_at_start_loads_nothing_else_and_answers_with_the_reason(boot, capsys) -> None:
    """The PC: Qwen4 lacked memory at start-up, and a bigger model was loaded right after it."""
    from providers.engine_pipeline import _failure_line

    boot.start(short=["quick"], short_gb=6.2)
    reason = "QUICK couldn't load: 6.2 GB of RAM needed, 20.5 GB free."
    llm = voice(boot)
    for _ in range(2):
        with pytest.raises(route.NotLoaded) as e:
            hear(llm)
        assert _failure_line("the language model", e.value) == reason
    with pytest.raises(route.NotLoaded):
        llm.complete([])
    assert boot.loads() == ["quick"] and asked(boot) == [] and boot.engines.talking == "quick"
    assert boot.card.seen[-1]["blocked"] is True
    out = capsys.readouterr().out
    assert out.count("[Engines] memory: RAM ") == 1 and "; most held by " in out
    assert out.index("[Engines] before loading: JARVIS uses ") < out.index("[Engines] loading QUICK Q4")

    boot.press(type="engines.refresh")                              # opening the ENGINE tab keeps the reason
    assert boot.model_step()["state"] == "failed"
    assert boot.model_step()["detail"] == (
        "QUICK doesn't fit (needs 6.2 GB of RAM, 20.5 GB free). No model is loaded. Press TALKING to try again.")
    boot.fake.write(short=[])
    boot.press(type="engines.use", id="quick", role="talking")      # TALKING again is the retry
    assert boot.card.seen[-1]["blocked"] is False and hear(llm) == "quick/none"


def test_a_failed_switch_with_nothing_loaded_before_loads_nothing_else(boot) -> None:
    boot.fake.write(short=["quick"])
    boot.press(type="engines.use", id="quick", role="talking")
    boot.engines._save(model="clever")
    boot.fake.write(calls=[])
    boot.press(type="engines.use", id="quick", role="talking")
    assert boot.loads() == ["quick"] and boot.in_memory() == [] and boot.engines.talking == "quick"
    assert boot.model_step()["detail"].endswith("No model is loaded. Press TALKING to try again.")


def test_a_button_that_fails_during_the_load_ahead_loads_nothing_else(boot) -> None:
    boot.start(wait=False, slow=1000, short=["huge"])
    until(lambda: boot.loads() == ["quick"] and boot.engines._worker is None)
    boot.push("huge")
    until(lambda: route.blocked and boot.idle())
    assert boot.loads() == ["quick", "huge"] and boot.in_memory() == [] and not route.held()


@pytest.mark.parametrize(("needs", "back"), [(4, False), (6.2, True)])
def test_after_a_memory_shortage_no_bigger_model_comes_back(boot, capsys, needs: float, back: bool) -> None:
    """clever, the one from before, takes 5 GB of system memory."""
    boot.engines._save(model="clever")
    boot.start()
    boot.fake.write(short=["quick"], short_gb=needs)
    boot.press(type="engines.use", id="quick", role="talking")
    out, detail = capsys.readouterr().out, boot.model_step()["detail"]
    if back:
        assert boot.loads() == ["clever", "quick", "clever"] and detail.endswith(
            "CLEVER is only standing in: QUICK is tried again at the next start.")
        assert "[Engines] going back to CLEVER because QUICK Q4 could not be loaded" in out and not route.blocked
    else:
        assert boot.loads() == ["clever", "quick"] and "CLEVER needs even more memory" in detail
        assert "[Engines] not going back to CLEVER: it needs 5.0 GB" in out and route.blocked.startswith("QUICK")


def test_a_job_still_runs_and_answers_while_the_talking_model_is_blocked(boot) -> None:
    boot.start(short=["quick"])
    boot.fake.write(short=[])
    worker = boot.ask([{"event": "approval.request", "command": "x"}])
    until(lambda: boot.boards[-1]["approval"])
    assert hear(voice(boot)) == "clever/none"
    worker.answers.append(True)
    worker.go.set()
    until(boot.settled)
    assert not route.blocked and boot.in_memory() == ["quick"]


def test_the_load_ahead_empties_ollama_first(boot) -> None:
    boot.asked[:] = ["install"]
    boot.start()
    assert boot.asked.count("ollama unloaded") == 1 and boot.in_memory() == ["quick"]


def test_the_page_file_is_named_when_windows_ran_out_of_it(boot, monkeypatch, capsys) -> None:
    """The PC: 10.6 GB of RAM were free, 6.8 GB of commit were left."""
    from providers.engine_pipeline import PipelineEngine

    from jarvis.engines import memory

    monkeypatch.setattr(memory, "page_file_short", lambda: True)
    boot.start(short=["quick"], short_gb=6.2)
    reason = ("QUICK couldn't load: Windows has run out of page file space (6.2 GB needed, 20.5 GB left). "
              "Close some apps or make the page file bigger.")
    assert boot.model_step()["detail"] == f"{reason} No model is loaded. Press TALKING to try again."
    assert f"s: {reason} (last state" in capsys.readouterr().out
    with pytest.raises(route.NotLoaded) as e:
        hear(voice(boot))
    assert str(e.value) == reason

    said: list[str] = []
    PipelineEngine._report(SimpleNamespace(_log=said.append), "the language model", None, e.value)
    out = capsys.readouterr()
    assert said == [] and not out.out and not out.err           # the failed load has said it
    PipelineEngine._report(SimpleNamespace(_log=said.append), "the language model", None, ValueError("odd"))
    assert "ValueError: odd" in capsys.readouterr().err         # anything else keeps its traceback


@pytest.mark.parametrize(("domain", "message", "page_file", "named"), [
    ("gpu_memory", "Not enough memory.", False, "4.5 GB of graphics memory needed, 4 GB free"),
    ("system_memory", "Not enough memory.", False, "4.5 GB of RAM needed, 4 GB free"),
    ("system_memory", "Not enough memory.", True, "run out of page file space (4.5 GB needed, 4 GB left)"),
    ("storage", "Not enough memory.", False, "4.5 GB of disk space needed, 4 GB free"),
    (None, "Not enough GPU memory (VRAM) right now.", False, "4.5 GB of graphics memory needed, 4 GB free"),
])
def test_the_reason_names_the_memory_that_was_short(
        boot, monkeypatch, capsys, domain, message, page_file, named) -> None:
    from jarvis.engines import memory

    monkeypatch.setattr(memory, "page_file_short", lambda: page_file)
    lack = magnitude._lack({"message": message, "shortage": {
        "domain": domain, "requiredBytes": 45 * 10**8, "availableBytes": 4 * 10**9}})
    failed = {"id": "quick", "name": "QUICK", "quant": "Q4", "loaded": False, "stage": "", "state": "Failed",
              "load_error": message, "lack": lack}
    monkeypatch.setattr(magnitude, "find_model", lambda _: failed)
    monkeypatch.setattr(magnitude, "on_disk", lambda: [failed])
    monkeypatch.setattr(local, "LOAD_GRACE_S", -1)
    with pytest.raises(local.NoRoom) as e:
        boot.engines._follow("quick", "QUICK Q4", lambda: False)
    boot.engines._block("quick", e.value)
    kind = named.split(" of ")[-1].split(" needed")[0].split(" (")[0]
    assert named in route.blocked and f"short of {kind})" in capsys.readouterr().out
    assert kind in boot.engines._explain("quick", e.value)


def test_the_room_hears_the_reason_once_and_the_keyboard_every_time(monkeypatch, capsys) -> None:
    from providers.engine_pipeline import PipelineEngine

    class Refuses:
        async def chat(self, messages: Any, tools: Any = None) -> Any:
            raise route.NotLoaded(route.blocked)
            yield

    class Speaker:
        said: list[str] = []

        async def speak(self, text: str) -> Any:
            self.said.append(text)
            yield b"00"

    monkeypatch.setattr(route, "blocked", "")
    route.block("QUICK couldn't load: 4.5 GB of RAM needed, 4 GB free.")
    log: list[str] = []
    speaker = Speaker()
    engine = PipelineEngine(Refuses(), None, speaker, log=log.append)

    def ask(text: str, heard: bool) -> int:
        async def go() -> None:
            engine._heard_text = text if heard else ""
            await engine.send_client_content(turns={"parts": [{"text": text}]})
            await engine._gen

        before = len(speaker.said)
        asyncio.run(go())
        return len(speaker.said) - before

    assert ask("hello", heard=True) == 1
    assert ask("the radio", heard=True) == 0 and ask("[SYSTEM_ALERT] GPU load is at 96%", heard=False) == 0
    assert ask("typed", heard=False) == 1
    assert ask("hello again", heard=True) == 0          # the card has it
    assert engine._history == []        # the next model doesn't answer what was asked of this one
    out = capsys.readouterr()
    assert log == [f"SYS: {route.blocked}"] and out.out.count("no answer") == 1 and not out.err

    route.block(route.blocked)              # another try failed the same way
    assert ask("and now", heard=True) == 1 and len(log) == 2


# --- a choice is saved when it is pressed, and can be switched off ---------------------------------


def in_the_form(pc) -> str:  # noqa: F811
    return pc.providers.get_provider_config(local.SERVICE)["model"]


def restart(pc, monkeypatch: pytest.MonkeyPatch, **state: Any) -> None:  # noqa: F811
    """JARVIS closes and opens again; Magnitude has nothing in memory."""
    models = pc.fake.read()["models"]
    for m in models.values():
        m["residencyState"] = {"_tag": "Unloaded"}
    pc.fake.write(models=models, calls=[], **state)
    old = pc.engines
    for name, value in (("stand_in", ""), ("blocked", ""), ("moved", {})):
        monkeypatch.setattr(route, name, value)
    new = local.LocalEngines(old.a)
    old.__dict__.update({k: v for k, v in new.__dict__.items() if k not in ("a", "_wire")})
    monkeypatch.setattr(local, "current", old)
    pc.start()


def test_a_choice_that_fails_is_saved_and_tried_first_at_the_next_start(boot, monkeypatch) -> None:
    """The PC: Qwen4 never loaded, so Mistral stayed saved and loaded at every start."""
    boot.start()
    llm = voice(boot)                                   # a session that asks for quick by name
    boot.fake.write(short=["clever"], short_gb=6.2)
    end = boot.press(type="engines.use", id="clever", role="talking")
    assert boot.engines.talking == "clever" and in_the_form(boot) == "clever" and end["retry"]
    assert hear(llm) == hear(voice(boot, model="clever")) == "quick/none"
    detail = boot.model_step()["detail"]
    assert detail.endswith("QUICK is only standing in: CLEVER is tried again at the next start.")
    boot.press(type="engines.refresh")
    assert boot.model_step()["detail"] == detail
    boot.engines.voice_moved()                          # saving the ENGINE tab for something else
    until(boot.idle)
    assert boot.engines.talking == "clever" and boot.in_memory() == ["quick"]

    restart(boot, monkeypatch, short=[])
    assert boot.loads() == ["clever"] and boot.in_memory() == ["clever"]


def test_the_choice_is_saved_while_the_model_still_loads(boot) -> None:
    boot.start()
    boot.fake.write(slow=6, calls=[])
    boot.push("clever")
    until(lambda: boot.loads() == ["clever"])
    assert boot.engines.talking == "clever"
    until(boot.idle)


def test_the_old_choice_stays_when_there_is_no_disk_space(boot) -> None:
    boot.start()
    boot.press(type="engines.use", id="nospace", role="talking")
    assert boot.engines.talking == "quick" and boot.engines.brain == "clever"


def test_a_voice_that_still_names_the_old_model_gets_the_chosen_one(boot) -> None:
    boot.engines._save(model="huge")                    # JARVIS closed during the load
    llm = voice(boot)
    boot.start()
    assert boot.loads() == ["huge"] and in_the_form(boot) == "huge" and hear(llm).startswith("huge")


@pytest.mark.parametrize("state", ["Ready", "Loading"])
def test_a_model_magnitude_brought_back_is_stopped_first(boot, state: str) -> None:
    models = boot.fake.read()["models"]
    models["clever"]["residencyState"] = {"_tag": state, "stage": "queued", "fraction": 0, "left": 10**9}
    boot.start(models=models)
    calls = [c for c in boot.fake.read()["calls"] if c.startswith(("models load", "models stop"))]
    assert calls == ["models stop clever", "models load quick"] and boot.in_memory() == ["quick"]


def test_talking_switched_off_loads_nothing_and_says_so(boot, monkeypatch) -> None:
    boot.start()
    end = boot.press(type="engines.clear", role="talking")
    assert (end["model"], end["brain"], end["retry"]) == ("", "clever", False) and boot.in_memory() == []
    said = "No TALKING model is chosen, so none is loaded."
    assert boot.model_step()["detail"] == f"{said} Press TALKING on one below."

    restart(boot, monkeypatch)
    assert boot.loads() == [] and boot.model_step()["detail"].startswith(said)
    with pytest.raises(route.NotLoaded, match="Choose one in the ENGINE tab"):
        hear(voice(boot))
    boot.engines.voice_moved()
    until(boot.idle)
    assert boot.engines.talking == "" and boot.loads() == [] and route.blocked

    worker = boot.ask([ANSWER])                         # the brain still does its jobs, and leaves
    until(lambda: boot.said and boot.settled())
    assert worker.seen == [(["clever"], "clever")] and boot.in_memory() == [] and route.blocked
    boot.press(type="engines.use", id="huge", role="brain")
    assert boot.engines.talking == "" and boot.in_memory() == []
    boot.press(type="engines.use", id="quick", role="talking")
    assert hear(voice(boot)) == "quick/none" and boot.engines.brain == "huge"


def test_switching_talking_off_stops_the_load_ahead(boot) -> None:
    boot.start(wait=False, slow=1000)
    until(lambda: boot.loads() == ["quick"] and boot.engines._worker is None)
    boot.press(type="engines.clear", role="talking")
    until(boot.idle)
    assert boot.in_memory() == [] and route.blocked and not route.held()


def test_without_a_brain_the_talking_model_does_the_jobs(boot) -> None:
    boot.start()
    end = boot.press(type="engines.clear", role="brain")
    assert (end["brain"], end["brain_chosen"]) == ("quick", False)
    assert [a[0] for a in boot.asked if isinstance(a, tuple)][-1] == "quick"       # what Hermes was told
    worker = boot.ask([ANSWER])
    until(lambda: boot.said and boot.settled())
    assert worker.seen == [(["quick"], "")] and boot.loads() == ["quick"]
    end = boot.press(type="engines.use", id="huge", role="talking")
    assert (end["brain"], end["brain_chosen"]) == ("huge", False)


def test_with_both_switched_off_a_job_says_what_to_press(boot) -> None:
    boot.start()
    boot.press(type="engines.clear", role="brain")
    boot.press(type="engines.clear", role="talking")
    with pytest.raises(local.EngineError, match="Press BRAIN or TALKING"):
        boot.engines.start_job(lambda: False, lambda m: None)
    boot.engines.end_job()
    assert boot.in_memory() == []


# --- a page file that Windows is still making bigger ------------------------------------------------


def _short_page_file(boot, monkeypatch: pytest.MonkeyPatch, room: list[float]) -> None:
    monkeypatch.setattr(local, "COMMIT_WAIT_S", 1.5)
    monkeypatch.setattr(local, "COMMIT_LOOK_S", 0.1)
    monkeypatch.setattr(local.memory, "page_file_short", lambda: True)
    monkeypatch.setattr(local.memory, "room", lambda: int((room.pop(0) if len(room) > 1 else room[0]) * G))


def test_a_page_file_shortage_is_waited_out_once(boot, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    room = [5.9, 5.9, 5.9, 10.2]

    def left() -> int:
        now = room.pop(0) if len(room) > 1 else room[0]
        if now > 6.2:
            boot.fake.write(short=[])
        return int(now * G)

    _short_page_file(boot, monkeypatch, [0])
    monkeypatch.setattr(local.memory, "room", left)
    boot.start(short=["quick"], short_gb=6.2)
    assert boot.loads() == ["quick", "quick"] and boot.in_memory() == ["quick"] and not route.blocked
    assert any("Waiting for Windows to free memory" in (e["loading"] or {}).get("stage", "") for e in boot.card.seen)
    assert "10.2 GB can be used after" in capsys.readouterr().out


def test_a_page_file_that_stays_short_is_said_and_not_tried_again(boot, monkeypatch: pytest.MonkeyPatch) -> None:
    _short_page_file(boot, monkeypatch, [5.9])
    boot.start(short=["quick"], short_gb=6.2)
    assert boot.loads() == ["quick"] and "page file" in route.blocked


def test_only_one_more_try_is_made(boot, monkeypatch: pytest.MonkeyPatch) -> None:
    _short_page_file(boot, monkeypatch, [50])
    boot.start(short=["quick"], short_gb=6.2)
    assert boot.loads() == ["quick", "quick"] and "page file" in route.blocked


# --- room for other apps ----------------------------------------------------------------------------


def _ram(monkeypatch: pytest.MonkeyPatch, gb: float) -> None:
    monkeypatch.setattr(local.memory, "available", lambda: int(gb * G))


def test_magnitude_may_use_what_the_other_apps_leave(boot, monkeypatch: pytest.MonkeyPatch) -> None:
    _ram(monkeypatch, 24)
    boot.start()
    assert boot.ram_limits() == []                          # on the graphics card alone
    boot.push("clever")                                     # 5 GB of RAM
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.ram_limits() == ["16G"] and boot.in_memory() == ["clever"]      # 18 GB, in 1024s
    assert boot.fake.read()["killed"] == [] and boot.card.seen[-1]["tight"] == ""
    assert boot.fake.read()["limits"]["vram"]["reserveBytes"] == G


def test_a_model_that_needs_the_room_loads_and_says_what_is_left(boot, monkeypatch: pytest.MonkeyPatch) -> None:
    _ram(monkeypatch, 7)
    boot.start()
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.ram_limits() == ["5G"] and boot.in_memory() == ["clever"]
    assert boot.card.seen[-1]["tight"] == ("CLEVER uses about 5 GB of RAM and left only 2.0 GB for other apps "
                                           "when it loaded.")
    boot.push("quick")
    until(lambda: boot.engines.talking == "quick" and boot.idle())
    assert boot.card.seen[-1]["tight"] == ""


def test_the_room_can_be_chosen_and_counts_from_the_next_load(boot, monkeypatch: pytest.MonkeyPatch) -> None:
    _ram(monkeypatch, 24)
    boot.start()
    assert boot.card.seen[-1]["keep_free"] == {"options": (4, 6, 8), "using": 6, "own": ""}
    for size, using in ((8, 8), (5, 8), ("4", 8)):
        asyncio.run(boot.engines.handle({"type": "engines.keep", "size": size}))
        assert boot.engines.keep_free == using
    assert boot.ram_limits() == [] and boot.loads() == ["quick"]
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.ram_limits() == ["14G"]


def test_the_users_own_ram_limit_stays_and_the_voice_still_gets_its_room(boot, monkeypatch: pytest.MonkeyPatch) -> None:
    _ram(monkeypatch, 24)
    boot.gpu_voice("ready")
    boot.start(limits={"vram": {"reserveBytes": 5 * G}, "host": {"maxBytes": 7 * 1024**3}})
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.ram_limits() == [] and boot.fake.read()["limits"]["host"] == {"maxBytes": 7 * 1024**3}
    assert boot.reserves() == ["0.5"] and boot.card.seen[-1]["keep_free"]["own"] == "7 GB"


def test_jarvis_own_ram_limit_hides_no_model_and_is_raised_for_it(boot, monkeypatch: pytest.MonkeyPatch) -> None:
    """Under a limit Magnitude calls a bigger model too big for the computer."""
    _ram(monkeypatch, 12)
    boot.start(host={"clever": 3 * G, "huge": 20 * G})
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.ram_limits() == ["5G"]
    assert magnitude.find_model("huge")["fits"] is False
    row = next(m for m in boot.card.seen[-1]["models"] if m["id"] == "huge")
    assert row["fits"] and row["ram"] == 20 * G
    _ram(monkeypatch, 30)
    boot.push("huge")
    until(lambda: boot.engines.talking == "huge" and boot.idle())
    assert boot.ram_limits() == ["5G", "22G"] and boot.in_memory() == ["huge"]


def test_the_best_model_leaves_other_apps_their_room(boot) -> None:
    def best(spare: int) -> str:
        return next(m["id"] for m in magnitude.models(spare=spare) if m["best"])

    assert best(20 * G) == "clever"
    assert best(4 * G) == "quick"


def test_free_disk_is_that_of_the_models_own_folder(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other = tmp_path / "home", tmp_path / "drive_d"
    home.mkdir()
    other.mkdir()
    monkeypatch.setattr(magnitude, "DATA", home)
    asked: list[Any] = []
    monkeypatch.setattr(magnitude.shutil, "disk_usage", lambda p: asked.append(p) or SimpleNamespace(free=9))
    assert magnitude.models_dir() == home / "models"
    config = home / "config.json"
    config.write_text(json.dumps({"modelsDirectory": str(other / "models")}))      # not made yet
    assert magnitude.models_dir() == (other / "models").resolve()
    assert magnitude.free_disk() == 9 and asked == [other.resolve()]
    (other / "file").write_text("")
    for ignored in ("models", "", str(other / "file")):        # as Magnitude ignores them
        config.write_text(json.dumps({"modelsDirectory": ignored}))
        assert magnitude.models_dir() == home / "models"
    config.write_text("{broken")
    assert magnitude.models_dir() == home / "models"


def test_a_limit_typed_by_hand_is_kept_even_when_it_is_the_one_jarvis_set(boot, monkeypatch) -> None:
    _ram(monkeypatch, 24)
    boot.start()
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.ram_limits() == ["16G"]
    typed = {"maxBytes": 16 * 1024**3}
    boot.fake.write(limits={"vram": {"reserveBytes": G}, "host": typed})
    _ram(monkeypatch, 30)
    for model in ("quick", "clever"):
        boot.push(model)
        until(lambda model=model: boot.engines.talking == model and boot.idle())
    assert boot.ram_limits() == ["16G"] and boot.fake.read()["limits"]["host"] == typed
    assert boot.card.seen[-1]["keep_free"]["own"] == "16 GB"


def test_a_limit_from_the_version_before_is_still_jarvis_own(boot, monkeypatch) -> None:
    _ram(monkeypatch, 24)
    boot.engines._save(ram_max="9G")
    boot.start(limits={"vram": {"reserveBytes": G}, "host": {"maxBytes": 9 * 1024**3}})
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    assert boot.ram_limits() == ["16G"] and boot.card.seen[-1]["keep_free"]["own"] == ""


@pytest.mark.parametrize(("host", "said"), [(None, "17.2 GB, set by JARVIS"), (7 * 1024**3, "7.5 GB, set by you")])
def test_the_memory_is_shown_after_a_load_and_once_more(boot, monkeypatch, capsys, host, said) -> None:
    monkeypatch.setattr(local, "MEMORY_AGAIN_S", 0.3)
    _ram(monkeypatch, 24)
    boot.start(limits={"vram": {"reserveBytes": G}, **({"host": {"maxBytes": host}} if host else {})})
    capsys.readouterr()
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    time.sleep(1)
    lines = [x for x in capsys.readouterr().out.splitlines()
             if x.startswith("[Engines] memory") and "CLEVER" in x]
    assert len(lines) == 2 and "later" not in lines[0] and "later" in lines[1]
    for line in lines:
        assert said in line and "24.0 of 96.0 GB RAM free (6 GB wanted for other apps)" in line
        assert "Magnitude uses" in line and "JARVIS uses" in line


def test_too_little_ram_later_is_said_on_the_card_and_nothing_is_reloaded(boot, monkeypatch) -> None:
    monkeypatch.setattr(local, "MEMORY_AGAIN_S", 0.1)
    monkeypatch.setattr(local, "MEMORY_LOOK_S", 0.1)
    _ram(monkeypatch, 24)
    boot.start()
    boot.push("clever")
    until(lambda: boot.engines.talking == "clever" and boot.idle())
    before = [c for c in boot.fake.read()["calls"] if c.startswith(("models load", "models stop", "memory set"))]
    _ram(monkeypatch, 2.2)
    until(lambda: "2.2 GB of RAM is free now, less than the 6 GB" in boot.card.seen[-1]["tight"])
    _ram(monkeypatch, 6.2)                                  # hardly more: it stays
    time.sleep(0.4)
    assert boot.card.seen[-1]["tight"]
    _ram(monkeypatch, 12)
    until(lambda: boot.card.seen[-1]["tight"] == "")
    assert before == [c for c in boot.fake.read()["calls"]
                      if c.startswith(("models load", "models stop", "memory set"))]
