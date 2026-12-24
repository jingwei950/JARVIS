"""TALKING and BRAIN: two models of which Magnitude holds one at a time, swapped around Hermes's jobs."""

from __future__ import annotations

import asyncio
import os
import time
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from test_ask_hermes import ANSWER, FakeHermes, ah
from test_local_engines import card, fake, providers, unused_port  # noqa: F401  - fixtures

from jarvis.engines import hermes, local, magnitude, route

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake CLI is a shebang script")
SHORTAGE = "Not enough system memory right now. This model needs 61.0 GB and 20.5 GB is available."


def until(check, seconds: float = 15) -> None:
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.02)
    assert check()


@pytest.fixture
def pc(card, providers, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    """Set up, talking with "quick" on Magnitude and thinking with "clever"."""
    installed = {"_tag": "Installed", "installation": {}, "residencyState": {"_tag": "Unloaded"}}
    card.fake.write(models={"quick": installed, "clever": installed, "huge": installed})
    card.press(type="engines.setup")
    card.press(type="engines.use", id="quick")
    card.press(type="engines.use", id="clever", role="brain")
    providers.save_providers(mode="pipeline", pipeline={"llm": local.SERVICE},
                             creds={local.SERVICE: {"base_url": route.BASE_URL, "model": "quick"}})
    monkeypatch.setattr(ah, "_current", None)
    monkeypatch.setattr(ah, "_history", [])
    boards: list[dict[str, Any]] = []
    said: list[str] = []
    player = SimpleNamespace(bus=SimpleNamespace(emit=lambda kind, payload: boards.append(payload["hermes"])))

    def in_memory() -> list[str]:
        return [i for i, m in card.fake.read()["models"].items()
                if (m.get("residencyState") or {}).get("_tag") in ("Ready", "Loading")]

    def loads() -> list[str]:
        """What was loaded, and what was stopped with nothing loaded in its place. A model that is replaced may be
        stopped first, for a look at how much RAM there is."""
        said = [c.split()[1:] for c in card.fake.read()["calls"] if c.startswith(("models load", "models stop"))]
        return [c[1] for i, c in enumerate(said)
                if not (c[0] == "stop" and said[i + 1:] and said[i + 1][0] == "load" and said[i + 1][1] != c[1])]

    def ask(script: Any) -> Any:
        """Start a job. `seen` is what was in memory when Hermes got it."""
        worker = script if isinstance(script, FakeHermes) else FakeHermes(script)
        worker.seen = []
        start = worker.start_run
        worker.start_run = lambda *a: worker.seen.append((in_memory(), route.stand_in)) or start(*a)
        monkeypatch.setattr(ah, "hermes", worker)
        assert '"error"' not in ah.ask_hermes({"brief": "a job"}, player=player, speak=said.append)
        return worker

    def settled() -> bool:
        return card.engines._jobs == 0 and not card.engines._away and not card.engines._swap.locked()

    card.fake.write(calls=[])
    card.asked[:] = ["install"]
    return SimpleNamespace(card=card, engines=card.engines, press=card.press, asked=card.asked, fake=card.fake,
                           providers=providers, boards=boards, said=said, ask=ask, loads=loads, in_memory=in_memory,
                           settled=settled)


def voice(pc, base: str = "", model: str = "quick") -> Any:
    from providers.llm_openai import OpenAICompatLLM

    return OpenAICompatLLM({"base_url": base or route.BASE_URL, "model": model})


def hear(llm: Any, messages: Any = None) -> str:
    async def go() -> str:
        messages_ = messages or [{"role": "user", "content": "hi"}]
        return "".join([p.get("text", "") async for p in llm.chat(messages_)])

    return asyncio.run(go())


# --- choosing -------------------------------------------------------------------------------------


def test_one_model_from_before_does_both_and_never_swaps(pc) -> None:
    pc.engines.a.settings.data[local.SETTING] = {"enabled": True, "model": "quick"}
    assert pc.engines.talking == pc.engines.brain == "quick"
    worker = pc.ask([ANSWER])
    until(lambda: pc.said and pc.settled())
    assert pc.loads() == [] and worker.seen == [(["quick"], "")]
    assert "loading" not in [b["status"] for b in pc.boards]


def test_each_role_is_chosen_without_disturbing_the_other(pc) -> None:
    end = pc.press(type="engines.refresh")
    assert (end["model"], end["brain"]) == ("quick", "clever")
    assert pc.in_memory() == ["quick"] and pc.card.wired == ["quick"]   # picking the brain loaded nothing
    end = pc.press(type="engines.use", id="huge", role="talking")
    assert (end["model"], end["brain"]) == ("huge", "clever") and pc.card.wired == ["quick", "huge"]
    assert pc.asked[-3:] == [("clever", 65536, ""), "stop", "start"]
    end = pc.press(type="engines.use", id="quick")     # no role: both, as the old button did
    assert (end["model"], end["brain"]) == ("quick", "quick")


# --- a job ----------------------------------------------------------------------------------------


class Crashes(FakeHermes):
    def events(self, run_id: str):
        yield {"event": "tool.started", "tool": "terminal"}
        raise ConnectionError("Hermes went away")


ENDINGS = {
    "done": ([ANSWER], "done"), "failed": ([{"event": "run.failed", "error": "x"}], "failed"),
    "cancelled": ([{"event": "run.cancelled"}], "cancelled"), "stream ends": ([], "failed"),
    "crash": (Crashes([]), "failed"),
}


@pytest.mark.parametrize("ending", ENDINGS)
def test_the_brain_comes_in_for_the_job_and_the_talking_model_back_after_it(pc, ending: str) -> None:
    script, status = ENDINGS[ending]
    worker = pc.ask(script)
    until(lambda: pc.boards[-1]["finished"] and pc.settled())
    assert worker.seen == [(["clever"], "clever")]
    assert pc.boards[-1]["status"] == status and pc.loads() == ["clever", "quick"]
    assert pc.in_memory() == ["quick"] and route.stand_in == "" and not route._loading
    loading = next(b for b in pc.boards if b["status"] == "loading")
    assert loading["steps"][0]["msg"] == "Loading the brain model, CLEVER Q4"
    if ending in ("crash", "stream ends"):
        assert worker.stopped == ["run_1"]      # it must not go on asking for the brain


def test_the_time_limit_brings_the_talking_model_back(pc, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ah, "TIMEOUT_S", 4)
    pc.ask([{"event": "approval.request", "command": "x"}])
    until(lambda: pc.boards[-1]["finished"] and pc.settled())
    assert pc.boards[-1]["status"] == "failed" and "45 minutes" in pc.boards[-1]["text"]
    assert pc.in_memory() == ["quick"]


def test_stop_while_the_brain_loads(pc) -> None:
    pc.fake.write(slow=1000)
    worker = pc.ask([ANSWER])
    until(lambda: pc.loads() == ["clever"])
    pc.fake.write(slow=0)
    assert ah.cancel()
    until(lambda: pc.boards[-1]["finished"] and pc.settled())
    assert pc.boards[-1]["status"] == "cancelled" and worker.jobs == [] and not pc.said
    assert pc.loads() == ["clever", "quick"] and pc.in_memory() == ["quick"]


def test_a_second_job_during_the_swap_back_gets_the_brain(pc) -> None:
    pc.ask([ANSWER])
    until(lambda: pc.boards[-1]["status"] == "thinking" or pc.boards[-1]["finished"])
    pc.fake.write(slow=1000)
    until(lambda: pc.loads() == ["clever", "quick"])    # on its way back, and slow
    pc.fake.write(slow=0)
    second = pc.ask([ANSWER])
    until(lambda: len(pc.said) == 2 and pc.settled())
    assert second.seen == [(["clever"], "clever")]
    assert pc.loads() == ["clever", "quick", "clever", "quick"] and pc.in_memory() == ["quick"]


def test_quitting_mid_job_loads_nothing_more(pc) -> None:
    worker = pc.ask([{"event": "approval.request", "command": "x"}])
    until(lambda: pc.boards[-1]["approval"])
    pc.engines.shutdown()
    worker.stop_run("run_1")
    until(lambda: pc.engines._jobs == 0 and not pc.engines._swap.locked())
    assert pc.loads() == ["clever"] and not route._loading


def test_a_brain_without_memory_says_magnitudes_numbers(pc) -> None:
    pc.fake.write(short=["clever"])
    worker = pc.ask([ANSWER])
    until(lambda: pc.boards[-1]["finished"] and pc.settled())
    assert pc.boards[-1]["status"] == "failed" and SHORTAGE in pc.boards[-1]["text"]
    assert worker.jobs == [] and "[HERMES FAILED]" in pc.said[0]
    assert pc.in_memory() == ["quick"] and hear(voice(pc)) == "quick/none"


@pytest.mark.parametrize(("failure", "text"), [
    ({"_tag": "MemoryShortage", "message": "This model needs 61 GB and 20 GB is available."},
     "This model needs 61 GB and 20 GB is available."),
    ({"_tag": "MemoryShortage", "message": "Not enough system memory right now.",
      "shortage": {"requiredBytes": 61e9, "availableBytes": 20.5e9}}, SHORTAGE)])
def test_the_shortage_message_keeps_its_numbers(failure: dict[str, Any], text: str) -> None:
    assert magnitude._failure(failure) == text


def test_changing_models_waits_for_the_job(pc) -> None:
    worker = pc.ask([{"event": "approval.request", "command": "x"}])
    until(lambda: pc.boards[-1]["approval"])
    asyncio.run(pc.engines.handle({"type": "engines.use", "id": "huge", "role": "brain"}))
    until(lambda: any(s["detail"].startswith("Waiting for Hermes") for s in pc.card.seen[-1]["steps"]))
    assert pc.engines.brain == "huge" and pc.engines._brain_until == "clever"   # saved, but the job keeps its own
    assert "start" not in pc.asked and pc.in_memory() == ["clever"]
    worker.answers.append(True)
    worker.go.set()
    until(lambda: pc.engines.brain == "huge" and pc.engines._worker is None and pc.settled())
    assert pc.in_memory() == ["quick"]


# --- the voice meanwhile --------------------------------------------------------------------------


def test_the_brain_answers_the_voice_while_it_works(pc) -> None:
    llm = voice(pc)
    picture = [{"role": "user", "content": [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {}}]}]
    assert hear(llm) == "quick/none" and llm.complete([])[0] == "quick/-"
    worker = pc.ask([{"event": "approval.request", "command": "x"}])
    until(lambda: pc.boards[-1]["approval"])
    assert hear(llm) == "clever/none" and llm.complete([])[0] == "clever/none"      # the same provider object
    assert hear(llm, picture) == "clever/none"
    with pytest.raises(RuntimeError, match="cannot see"):
        llm.complete(picture)
    asyncio.run(pc.engines.handle({"type": "engines.effort", "role": "talking", "effort": "high"}))
    assert hear(llm) == "clever/high"
    # Another service on another address is never sent here.
    assert route.target("https://api.groq.com/openai/v1", "m", True) == route.Target(
        "https://api.groq.com/openai/v1", "m", "")
    worker.answers.append(True)
    worker.go.set()
    until(lambda: pc.settled())
    assert hear(llm) == "quick/high"


def test_a_question_during_the_load_waits_and_keeps_the_session_alive(pc, monkeypatch: pytest.MonkeyPatch) -> None:
    from providers import engine_pipeline

    monkeypatch.setattr(engine_pipeline, "_ALIVE_EVERY_S", 0.1)
    monkeypatch.setattr(route, "stand_in", "")
    llm = voice(pc, "http://127.0.0.1:11434/v1", "gemma4")      # on Ollama: redirected once the brain is in

    async def talk() -> list[Any]:
        engine = engine_pipeline.PipelineEngine(llm, None, None, config=None, log=lambda s: None)
        loading = route.hold()
        loading.__enter__()
        await engine.send_client_content(turns={"role": "user", "parts": [{"text": "hi"}]})
        got = [await asyncio.wait_for(anext(engine.receive()), 5) for _ in range(3)]
        route.stand_in = "clever"
        loading.__exit__(None, None, None)
        async for msg in engine.receive():
            got.append(msg)
            if msg.server_content and msg.server_content.turn_complete:
                return got

    got = asyncio.run(talk())
    assert all(m.server_content is None and m.data is None and m.tool_call is None for m in got[:3])
    said = [m.server_content.output_transcription.text for m in got
            if m.server_content and m.server_content.output_transcription]
    assert len(said) == 1 and said[0].startswith("clever/")


# --- Ollama ---------------------------------------------------------------------------------------


def test_moving_the_voice_to_ollama_empties_magnitude_first(pc) -> None:
    """Through the ENGINE tab's own save: the memory is free before the voice reconnects."""
    from jarvis.engine import lviii

    order: list[Any] = []
    panels = next(c for c in vars(lviii).values() if isinstance(c, type) and "publish_engine" in vars(c))
    tab = panels.__new__(panels)
    tab.bus = pc.engines.a.bus
    tab.live = SimpleNamespace(ui=SimpleNamespace(on_audio_device_change=lambda: order.append(pc.in_memory())))
    assert pc.in_memory() == ["quick"]
    tab.engine({"type": "engine.save", "pipeline": {"llm": local.OLLAMA}})
    assert order == [[]] and pc.loads() == ["quick"]
    pc.asked[:] = ["install"]
    tab.engine({"type": "engine.save", "pipeline": {"llm": local.SERVICE}})
    until(lambda: not pc.engines._ahead.is_alive())
    assert set(pc.asked[1:]) == {"ollama unloaded"} and pc.in_memory() == ["quick"]


def test_a_job_while_talking_with_ollama(pc) -> None:
    pc.providers.save_providers(pipeline={"llm": local.OLLAMA})
    pc.engines.voice_moved()
    pc.asked[:] = ["install"]
    llm = voice(pc, "http://127.0.0.1:11434/v1", "gemma4")
    worker = pc.ask([{"event": "approval.request", "command": "x"}])
    until(lambda: pc.boards[-1]["approval"])
    assert pc.asked[1:] == ["ollama unloaded"] and pc.in_memory() == ["clever"]
    assert hear(llm) == "clever/none" and asyncio.run(llm.keep_warm()) is False
    worker.answers.append(True)
    worker.go.set()
    until(lambda: pc.settled())
    assert pc.in_memory() == [] and pc.asked[-1] == "ollama loaded" and route.stand_in == ""


# --- thinking -------------------------------------------------------------------------------------


def test_the_pickers_offer_what_each_model_has(pc) -> None:
    think = pc.press(type="engines.refresh")["thinking"]
    assert think["talking"] == {"options": ["none", "high"], "default": "high", "using": "none", "note": ""}
    assert think["brain"] == {"options": ["none", "low", "high", "max"], "default": "high", "using": "high", "note": ""}

    think = pc.press(type="engines.effort", role="brain", effort="max")["thinking"]
    assert think["brain"]["using"] == "max" and pc.asked[-3:] == [("clever", 65536, "max"), "stop", "start"]
    pc.press(type="engines.effort", role="talking", effort="max")       # not one of quick's
    assert hear(voice(pc)) == "quick/none"

    # A new brain without MAX falls back, and says so.
    think = pc.press(type="engines.use", id="quick", role="brain")["thinking"]
    assert think["brain"]["using"] == "high" and think["brain"]["note"] == "This model has no MAX, so it uses HIGH."
    assert ("quick", 65536, "") in pc.asked
    think = pc.press(type="engines.use", id="huge", role="brain")["thinking"]
    assert think["brain"]["options"] == [] and think["brain"]["note"] == "This model has no thinking setting."


def test_an_ignored_effort_shows_on_the_card(pc) -> None:
    route.on_ignored("quick", "none")
    assert pc.card.seen[-1]["thinking"]["talking"]["note"] == "The model ignored OFF and thinks its own way."


def test_hermes_gets_the_effort_in_its_settings(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hermes, "DATA", tmp_path)
    monkeypatch.setattr(hermes, "WORK", tmp_path / "work")

    def saved() -> dict[str, Any]:
        return yaml.safe_load((tmp_path / "config.yaml").read_text())["agent"]

    assert hermes.configure("m", 65536, "low") and saved() == {"reasoning_effort": "low"}
    assert not hermes.configure("m", 65536, "low")
    assert hermes.configure("m", 65536) and saved() == {}


def test_requests_give_up_when_a_load_never_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(route, "_loading", 1)
    with pytest.raises(RuntimeError, match="still loading"):
        route.ready_sync(route.BASE_URL, 0.1)
    route.ready_sync("https://api.groq.com/openai/v1", 0.1)
