"""Models beside the voice on one graphics card, with the figures of the PC they were reported from."""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_loading import boot  # noqa: F401  - fixtures
from test_local_engines import card, fake, providers, unused_port  # noqa: F401
from test_model_roles import hear, pc, voice  # noqa: F401

from jarvis.engines import hermes, local, magnitude, memory, route

G = 10**9
GIB = 1024**3
TOTAL = 17.1            # a 16 GB card, in thousands
KB = 1024


def rungs(full: float, per_16k: float) -> dict[str, int]:
    """Memory for each context: every 16K less saves the same."""
    return {str(k * KB): int((full - (64 - k) / 16 * per_16k) * G) for k in (64, 48, 32, 24, 16)}


@pytest.fixture
def small(boot, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    """The 0.6B voice: 2.6 GB while idle and 1.1 GB more while it speaks. Hermes is not installed, so no model has
    its jobs to do."""
    monkeypatch.setattr(hermes, "installed", lambda: False)
    boot.providers.save_providers(creds={"qwen3_tts": {"model": "Qwen/Qwen3-TTS-12Hz-0.6B-Base"}})
    boot.gpu_voice("ready")
    route.voice_needs["qwen3_tts"], route.voice_holds["qwen3_tts"] = 1_100_000_000, 2_600_000_000
    monkeypatch.setattr(local, "CARD_LOOK_S", 0.0)
    return boot


def free_card(monkeypatch: pytest.MonkeyPatch, free: float) -> None:
    monkeypatch.setattr(memory, "card", lambda: {"total": int(TOTAL * G), "free": int(free * G)})


def pinned(boot, model: str = "quick") -> list[str]:  # noqa: F811
    return [c.split()[3] for c in boot.fake.read()["calls"] if c.startswith(f"models context {model} ")]


# --- the reserve ----------------------------------------------------------------------------------


@pytest.mark.parametrize(("limit", "saved"), [(3 * GIB, "3G"), (5 * GIB, ""), (2 * GIB, "2G")])
def test_gemma_loads_when_only_what_the_voice_needs_is_kept_free(small, capsys, limit: int, saved: str) -> None:
    """The PC at 22:18: 8.8 GB needed, 8.2 available, because 3G was kept free for a voice that takes 1.1 more."""
    if saved:
        small.engines._save(reserve=saved)
    others = TOTAL - 2.6 - 3 * GIB / G - 8.2
    small.start(limits={"vram": {"reserveBytes": limit}}, card={"total": TOTAL - others, "voice": 2.6},
                needs={"quick": {"65536": 8.8}})
    assert small.in_memory() == ["quick"] and small.reserves() == ["1.6"] and pinned(small) == []
    assert small.card.seen[-1]["own"] == [] and small.card.seen[-1]["contexts"] == []


def test_a_reserve_typed_by_hand_stays_unless_an_old_jarvis_set_the_same(small) -> None:
    small.start(limits={"vram": {"reserveBytes": 2 * GIB}}, card={"total": TOTAL, "voice": 2.6})
    assert small.reserves() == [] and small.card.seen[-1]["own"] == ["2.1 GB of graphics memory kept free"]
    small.push("clever")
    until_idle(small)
    assert small.reserves() == [] and small.fake.read()["limits"]["vram"] == {"reserveBytes": 2 * GIB}


def until_idle(boot, talking: str = "") -> None:  # noqa: F811
    end = time.monotonic() + 30
    while time.monotonic() < end and not (boot.idle() and (not talking or boot.engines.talking == talking)):
        time.sleep(0.05)
    assert boot.idle()


def test_reset_to_automatic_clears_every_limit_and_loads_again(small) -> None:
    small.providers.save_providers(creds={local.SERVICE: {
        "base_url": magnitude.BASE_URL, "model": "quick", "max_tools": "40", "max_tool_chars": "60000"}})
    small.engines._save(own_tool_limits=True)
    small.start(limits={"vram": {"reserveBytes": 3 * GIB}, "host": {"maxBytes": 8 * GIB}},
                card={"total": TOTAL, "voice": 2.6})
    assert small.card.seen[-1]["own"] == ["3.2 GB of graphics memory kept free", "at most 8.6 GB of RAM",
                                          "40 tools and 60000 characters of tools"]
    end = small.press(type="engines.reset")
    until_idle(small)
    assert end["own"] == [] and small.in_memory() == ["quick"]
    assert small.card.seen[-1]["contexts"] == [] and pinned(small) == []
    assert small.fake.read()["limits"].keys() <= {"vram", "host"} and small.reserves()[-1] == "1.6"
    saved = small.providers.get_provider_config(local.SERVICE)
    assert not saved.get("max_tools") and not saved.get("max_tool_chars") and saved["model"] == "quick"


# --- less context when it still doesn't fit ---------------------------------------------------------


def test_half_a_gigabyte_short_gets_a_smaller_context_by_itself(small, capsys) -> None:
    """The PC at 22:26: "needs 8.8 GB of GPU memory (VRAM) and 8.3 GB is available"."""
    reserve = int(magnitude.marked(1_600_000_000)) / G
    small.start(limits={"vram": {"reserveBytes": 5 * GIB}}, card={"total": 8.3 + 2.6 + reserve, "voice": 2.6},
                rungs={"quick": rungs(8.8, 0.2)})
    out = capsys.readouterr().out
    assert small.in_memory() == ["quick"] and pinned(small) == ["24576"]
    assert "QUICK Q4: 0.5 GB of graphics memory short, trying a 24K context" in out
    assert small.card.seen[-1]["contexts"] == [{"id": "quick", "name": "QUICK", "size": 24576}]
    assert route.facts["quick"]["context"] == 24576 and route.tool_limits("quick", 40, 60_000) == (40, 22_728)


def test_each_context_is_tried_once_from_the_largest(small, capsys) -> None:
    small.start(card={"total": 12, "voice": 2.6}, rungs={"quick": rungs(9, 1)},
                needs={"quick": {"65536": 9, "32768": 8.9, "24576": 8.6, "16384": 8.5}})
    assert small.in_memory() == [] and pinned(small) == ["32768", "24576", "16384", "auto"]
    assert small.loads() == ["quick"] * 4
    step = small.model_step()
    assert step["state"] == "failed" and "A smaller context, down to 16K, was not enough." in step["detail"]
    assert "No model is loaded. Press TALKING to try again." in step["detail"]
    assert small.card.seen[-1]["contexts"] == []
    assert capsys.readouterr().out.count("[Engines] QUICK Q4 gave up after") == 4


def test_a_model_far_too_big_is_not_tried_again(small) -> None:
    small.start(card={"total": 8, "voice": 2.6}, rungs={"quick": rungs(8.8, 0.2)})
    assert small.loads() == ["quick"] and pinned(small) == []


def test_the_normal_context_can_be_had_back(small) -> None:
    small.start(card={"total": 13, "voice": 2.6}, rungs={"quick": rungs(9.5, 0.4)})
    assert pinned(small) == ["32768"]
    small.fake.write(card={"total": 20, "voice": 2.6})
    end = small.press(type="engines.context", id="quick")
    until_idle(small)
    assert pinned(small) == ["32768", "0"] or pinned(small) == ["32768", "auto"]
    assert end["contexts"] == [] and small.in_memory() == ["quick"]


# --- Inkling 2 Mini: 11.4 GB in all, 10.6 of it on an empty card -----------------------------------

INKLING = {"experts": ["clever"], "device": {"clever": 10_600_000_000}, "host": {"clever": 851_000_000},
           "smart": {"clever": 44, "quick": 21}, "rungs": {"clever": rungs(11.4, 0.5)}}


@pytest.mark.parametrize(("free", "context"), [
    (13.5, []),                 # all of it fits
    (12.0, ["32768"]),          # 10.4 GB of room for 11.4: 1 GB less
    (11.4, ["24576"]),          # 9.8: 24K leaves 0.4 off the card
    (8.0, []),                  # 6.4: five gigabytes go to RAM either way, so it keeps its context
])
def test_inkling_gets_less_context_before_it_leaves_the_card(small, monkeypatch, capsys, free, context) -> None:
    free_card(monkeypatch, free)
    small.start(**INKLING, limits={"vram": {"reserveBytes": 5 * GIB}}, card={"total": TOTAL, "voice": 2.6})
    small.push("clever")
    until_idle(small, "clever")
    assert pinned(small, "clever") == context and small.in_memory() == ["clever"]
    assert small.reserves()[0] == "1.6" and small.ram_limits()       # and the RAM for other apps is kept
    out = capsys.readouterr().out
    assert f"[Engines] graphics card: {free:.1f} of 17.1 GB free (1.6 GB of that kept free, set by JARVIS); " \
           "the voice holds 2.6 GB" in out


def test_inkling_gets_its_context_back_when_there_is_room(small, monkeypatch: pytest.MonkeyPatch) -> None:
    free_card(monkeypatch, 12.0)
    small.start(**INKLING, card={"total": TOTAL, "voice": 2.6}, limits={"vram": {"reserveBytes": 5 * GIB}})
    small.push("clever")
    until_idle(small, "clever")
    small.push("quick")
    until_idle(small, "quick")
    free_card(monkeypatch, 14.5)
    small.push("clever")
    until_idle(small, "clever")
    assert pinned(small, "clever") == ["32768", "auto"] and small.card.seen[-1]["contexts"] == []


def test_a_context_the_user_chose_is_left_alone(small, monkeypatch: pytest.MonkeyPatch) -> None:
    free_card(monkeypatch, 12.0)
    small.start(**INKLING, pinned={"clever": 49152}, card={"total": TOTAL, "voice": 2.6})
    small.push("clever")
    until_idle(small, "clever")
    assert pinned(small, "clever") == []


@pytest.mark.parametrize(("room", "spare", "best"), [
    (10 * G, 20 * G, "clever"), (4 * G, 20 * G, "clever"), (4 * G, 5 * G, "quick"), (None, 20 * G, "clever")])
def test_the_best_model_leaves_the_voice_and_other_apps_their_room(fake, room, spare, best) -> None:  # noqa: F811
    installed = {"_tag": "Installed", "installation": {}}
    fake.write(models={i: installed for i in ("quick", "clever")}, **INKLING)
    fake.write(device={"clever": 10_600_000_000, "quick": 3 * G})
    assert [m["id"] for m in magnitude.models(spare=spare, room=room) if m["best"]] == [best]


def test_a_model_that_cannot_use_ram_is_not_the_best_when_it_is_too_big_for_the_card(fake) -> None:  # noqa: F811
    installed = {"_tag": "Installed", "installation": {}}
    fake.write(models={i: installed for i in ("quick", "clever")}, smart={"quick": 90, "clever": 20},
               device={"quick": 9 * G}, host={"clever": 0})
    assert [m["id"] for m in magnitude.models(spare=20 * G, room=5 * G) if m["best"]] == ["clever"]


# --- the voice -------------------------------------------------------------------------------------


def test_a_voice_on_the_processor_gives_the_card_back(small, monkeypatch: pytest.MonkeyPatch) -> None:
    from providers import tts_qwen3

    let_go: list[bool] = []
    monkeypatch.setattr(tts_qwen3, "release", lambda: let_go.append(True))
    small.start(card={"total": TOTAL, "voice": 2.6}, limits={"vram": {"reserveBytes": 5 * GIB}})
    small.providers.save_providers(pipeline={"llm": local.SERVICE, "tts": "piper"})
    small.engines.voice_moved()
    until_idle(small)
    assert let_go == [True] and small.reserves() == ["1.6", "1.1"] and small.in_memory() == ["quick"]
    small.engines.voice_moved()
    assert let_go == [True]


def test_the_old_model_has_left_the_card_before_the_next_one_loads(small, monkeypatch: pytest.MonkeyPatch) -> None:
    """The driver gives its memory back in steps."""
    steps = [2 * G, 6 * G, 11 * G, 11 * G, 11 * G]
    seen: list[tuple[int, list[str]]] = []

    def look() -> dict[str, int]:
        free = steps.pop(0) if len(steps) > 1 else steps[0]
        seen.append((free, small.loads()))
        return {"total": int(TOTAL * G), "free": free}

    small.start(card={"total": TOTAL, "voice": 2.6})
    monkeypatch.setattr(memory, "card", look)
    small.push("clever")
    until_idle(small, "clever")
    assert small.in_memory() == ["clever"]
    assert [f for f, loads in seen if "clever" not in loads][:4] == [2 * G, 6 * G, 11 * G, 11 * G]


def test_graphics_memory_in_normal_memory_is_said_on_the_card(small, monkeypatch, capsys) -> None:
    shared = [0.2]
    monkeypatch.setattr(memory, "graphics", lambda: {"dedicated": 15 * G, "shared": int(shared[0] * G)})
    monkeypatch.setattr(local, "MEMORY_AGAIN_S", 0.2)
    monkeypatch.setattr(local, "MEMORY_LOOK_S", 0.1)
    small.start(card={"total": TOTAL, "voice": 2.6})
    time.sleep(0.6)
    assert "normal memory" not in small.card.seen[-1]["tight"]
    shared[0] = 1.5
    time.sleep(0.6)
    assert small.card.seen[-1]["tight"].startswith("1.3 GB that belongs on the graphics card is in normal memory")
    shared[0] = 0.3
    time.sleep(0.6)
    out = capsys.readouterr().out
    assert small.card.seen[-1]["tight"] == "" and out.count("makes replies slow") == 1
    assert "graphics memory with QUICK Q4 loaded: 15.0 GB on the graphics card, 0.2 GB shared" in out


# --- slow replies ----------------------------------------------------------------------------------


def test_thinking_is_off_for_talking_and_chosen_for_each_model(boot) -> None:  # noqa: F811
    boot.start()
    assert hear(voice(boot)) == "quick/none"
    boot.press(type="engines.effort", role="talking", effort="high")
    assert hear(voice(boot)) == "quick/high"
    boot.push("clever")
    until_idle(boot, "clever")
    assert hear(voice(boot)) == "clever/none"           # HIGH was for the other one
    boot.push("quick")
    until_idle(boot, "quick")
    assert hear(voice(boot)) == "quick/high"


def test_a_choice_saved_by_an_older_version_goes_to_the_model_in_use(card, monkeypatch) -> None:  # noqa: F811
    card.engines.a.settings.data.clear()
    card.engines.a.settings.update({"local_engines": {"model": "quick", "brain": "clever", "talking_effort": "high",
                                                      "brain_effort": "low"}})
    fresh = local.LocalEngines(SimpleNamespace(bus=card.engines.a.bus, settings=card.engines.a.settings, engine=None))
    assert route.efforts == {"quick": "high"} and fresh.conf["efforts"]["brain"] == {"clever": "low"}


def _turn(boot, **llm: Any) -> str:  # noqa: F811
    from providers.engine_pipeline import PipelineEngine

    class Speaker:
        async def speak(self, text: str) -> Any:
            await asyncio.sleep(0.05)
            yield b"\0" * 48_000

    async def go() -> None:
        engine = PipelineEngine(voice(boot), None, Speaker())
        await engine.send_client_content(turns={"parts": [{"text": "hello"}]})
        await engine._gen

    asyncio.run(go())


def test_the_timing_line_has_the_servers_own_figures(boot, monkeypatch, capsys) -> None:  # noqa: F811
    boot.start()
    Path(f"{boot.fake.dir / 'state.json'}.end").write_text(json.dumps({
        "choices": [], "usage": {"prompt_tokens": 9120, "completion_tokens": 43,
                                 "prompt_tokens_details": {"cached_tokens": 9001},
                                 "completion_tokens_details": {"reasoning_tokens": 0}},
        "timings": {"prompt_ms": 210.0, "predicted_per_second": 38.4}}))
    monkeypatch.setattr(memory, "graphics", lambda: {"dedicated": int(14.2 * G), "shared": int(0.3 * G)})
    _turn(boot)
    out = capsys.readouterr().out
    assert ("[Pipeline]   model  read 9,120 tokens (9,001 from the cache) in 0.21s  |  wrote 43 tokens  |  "
            "38 tokens/s  |  thinking 0 tokens") in out
    assert "[Pipeline]   memory 14.2 GB on the graphics card, 0.3 GB shared" in out and "s of audio" in out
    body = json.loads(Path(f"{boot.fake.dir / 'state.json'}.body").read_text())
    assert body["stream_options"] == {"include_usage": True} and body["reasoning_effort"] == "none"


def test_what_the_server_does_not_say_is_left_out(boot, capsys) -> None:  # noqa: F811
    boot.start()
    _turn(boot)
    out = capsys.readouterr().out
    assert "[Pipeline]   think" in out and "[Pipeline]   model " not in out and "[Pipeline]   memory" not in out


def test_a_model_that_thinks_with_thinking_off_is_named_on_the_card(boot) -> None:  # noqa: F811
    boot.start()
    Path(f"{boot.fake.dir / 'state.json'}.end").write_text(json.dumps(
        {"choices": [{"delta": {"reasoning_content": "Let me see"}}]}))
    _turn(boot)
    assert boot.card.seen[-1]["thinking"]["talking"]["note"] == "The model ignored OFF and thinks its own way."


def test_the_conversation_keeps_its_start_for_many_turns() -> None:
    """Dropping the oldest message every turn made a local model read all the rest again."""
    from providers.engine_pipeline import PipelineEngine

    engine = PipelineEngine(SimpleNamespace(caps={"history_chars": 6_000}))
    starts = []
    for i in range(60):
        engine._history += [{"role": "user", "content": f"{i} " + "a" * 200},
                            {"role": "assistant", "content": "b" * 200}]
        sent = engine._trimmed()
        assert sum(len(json.dumps(m)) for m in sent) <= 6_000 and sent[-2]["content"].startswith(f"{i} ")
        starts.append(sent[0]["content"])
    assert len(set(starts)) < 12


def test_a_long_last_question_is_still_sent() -> None:
    from providers.engine_pipeline import PipelineEngine

    engine = PipelineEngine(SimpleNamespace(caps={"history_chars": 6_000}))
    engine._history = [{"role": "user", "content": "x" * 3_000}, {"role": "assistant", "content": "y" * 1_000},
                       {"role": "user", "content": "z" * 4_000}]
    assert [m["content"][0] for m in engine._trimmed()] == ["y", "z"]


def test_speech_after_a_failed_load_is_dropped_once_it_was_told(monkeypatch: pytest.MonkeyPatch) -> None:
    from providers.engine_pipeline import PipelineEngine

    class Ears:
        async def transcribe(self, pcm: bytes, rate: int) -> str:
            return "the radio"

    class Refuses:
        base = route.BASE_URL
        asked = 0

        async def chat(self, messages: Any, tools: Any = None) -> Any:
            Refuses.asked += 1
            raise route.NotLoaded(route.blocked)
            yield

    monkeypatch.setattr(route, "blocked", "")
    route.block("QUICK couldn't load.")

    async def go() -> list[str]:
        engine, heard = PipelineEngine(Refuses(), Ears()), []
        for _ in range(3):
            engine._mic = [b"\0" * 32_000]
            heard.append(await engine.flush_microphone())
            if engine._gen:
                await engine._gen
        return heard

    assert asyncio.run(go()) == ["the radio", "", ""] and Refuses.asked == 1


# --- which model is in memory, and how much RAM it may take ----------------------------------------


def test_the_card_and_the_console_name_what_magnitude_has_loaded(small, monkeypatch, capsys) -> None:
    small.start(card={"total": TOTAL, "voice": 2.6}, allocation={
        "memoryDomains": [{"memoryDomainId": "cuda:0", "modelBytes": 9 * G, "contextBytes": G, "computeBytes": 0,
                           "auxiliaryBytes": 0},
                          {"memoryDomainId": "system", "modelBytes": 800_000_000, "contextBytes": 0,
                           "computeBytes": 0, "auxiliaryBytes": 0}],
        "streaming": {"host": {"bytes": 2_100_000_000}}})
    where = "10.0 GB on the graphics card and 2.1 GB in RAM"
    end = time.monotonic() + 5
    out = ""
    while time.monotonic() < end and "memory with" not in out:
        time.sleep(0.1)
        out += capsys.readouterr().out
    assert f"[Engines] memory with QUICK Q4 loaded: the model has {where}" in out
    assert small.press(type="engines.refresh")["loaded"] == {"name": "QUICK Q4", "where": where, "other": ""}
    models = small.fake.read()["models"]            # someone loads another one in Magnitude's own app
    models["quick"]["residencyState"], models["clever"]["residencyState"] = {"_tag": "Unloaded"}, {"_tag": "Ready"}
    small.fake.write(models=models)
    loaded = small.press(type="engines.refresh")["loaded"]
    assert loaded["name"] == "CLEVER Q4" and loaded["other"].startswith("This is not the TALKING model, QUICK.")


def test_a_new_talking_model_puts_the_old_one_out_and_it_stays_out(small) -> None:
    small.start(card={"total": TOTAL, "voice": 2.6})
    small.push("clever")
    until_idle(small, "clever")
    calls = [c for c in small.fake.read()["calls"] if c.startswith(("models load", "models stop"))]
    assert calls[-2:] == ["models stop quick", "models load clever"]
    small.engines._load_ahead()
    until_idle(small)
    assert small.in_memory() == ["clever"] and small.loads()[-1] == "clever"


@pytest.mark.parametrize(("free", "limit"), [(13.5, "3G"), (8.0, "7G"), (None, "54G")])
def test_the_ram_limit_follows_the_model(small, monkeypatch, free, limit) -> None:
    """Inkling needs 0.9 GB there, and what the voice pushes off the card. Without a limit it filled what it got."""
    if free:
        free_card(monkeypatch, free)
    monkeypatch.setattr(memory, "available", lambda: 64 * G)
    small.start(**INKLING, limits={"vram": {"reserveBytes": 5 * GIB}}, card={"total": TOTAL, "voice": 2.6})
    small.push("clever")
    until_idle(small, "clever")
    assert small.ram_limits() == [limit] and small.in_memory() == ["clever"]


def test_a_limit_of_jarvis_never_keeps_a_model_out(small, monkeypatch, capsys) -> None:
    free_card(monkeypatch, 13.5)
    small.start(limits={"vram": {"reserveBytes": 5 * GIB}}, card={"total": TOTAL, "voice": 2.6})
    small.fake.write(**INKLING, ram_refusal=4 * G)
    small.push("clever")
    until_idle(small, "clever")
    assert small.in_memory() == ["clever"] and "JARVIS's RAM limit was too low for it" in capsys.readouterr().out
    assert "host" not in small.fake.read()["limits"]


def test_every_button_of_the_card_reaches_jarvis() -> None:
    root = Path(__file__).parents[1]
    sent = set(re.findall(r"'(engines\.\w+)'", (root / "hud/src/api/types.ts").read_text(encoding="utf-8")))
    known = set(re.findall(r'"(engines\.\w+)"', (root / "jarvis/core/assistant.py").read_text(encoding="utf-8")))
    assert "engines.reset" in sent and sent <= known


def test_reset_forgets_the_smaller_context(small) -> None:
    """It was cleared in Magnitude only: the card went on saying 24K, and no load looked at the context again."""
    small.start(limits={"vram": {"reserveBytes": 3 * GIB}}, card={"total": 8.3 + 2.6 + 3 * GIB / G, "voice": 2.6},
                rungs={"quick": rungs(8.8, 0.2)})
    assert [c["size"] for c in small.card.seen[-1]["contexts"]] == [24576]
    small.press(type="engines.reset")
    until_idle(small)
    assert small.in_memory() == ["quick"] and small.card.seen[-1]["contexts"] == []


# --- a context the user chose -----------------------------------------------------------------------

MUSE = {"pinned": {"quick": 65536}, "rungs": {"quick": rungs(8.8, 0.2)}}     # 64K takes 0.2 GB more than 48K


def test_a_pinned_context_survives_a_failed_load(small, capsys) -> None:
    small.start(**MUSE, limits={}, card={"total": 8.3 + 2.6, "voice": 2.6})
    assert small.in_memory() == [] and small.loads() == ["quick"] and pinned(small) == []
    assert small.fake.read()["pinned"] == {"quick": 65536} and small.card.seen[-1]["contexts"] == []
    said = small.model_step()["detail"]
    assert "Its context was left alone, because 64K was chosen in Magnitude." in said
    assert "Or choose a smaller context for it there." in said
    assert "because 64K was chosen in Magnitude" in capsys.readouterr().out


@pytest.mark.parametrize("contexts", [
    {"size": 32768, "before": 0, "failed": True},       # the user chose 64K after JARVIS had lowered it
    {"normal": True}])
def test_a_pin_newer_than_what_jarvis_did_is_the_users(small, contexts: dict[str, Any]) -> None:
    small.engines._save(contexts={"quick": contexts})
    small.start(**MUSE, limits={}, card={"total": 8.3 + 2.6, "voice": 2.6})
    small.press(type="engines.reset")
    until_idle(small)
    assert pinned(small) == [] and small.fake.read()["pinned"] == {"quick": 65536}
    assert small.card.seen[-1]["contexts"] == []


def test_reset_gives_back_the_context_that_an_older_jarvis_lowered(small) -> None:
    small.engines._save(contexts={"quick": {"size": 24576, "before": 65536, "failed": True}})
    small.start(pinned={"quick": 24576}, rungs=MUSE["rungs"], card={"total": TOTAL, "voice": 2.6})
    assert pinned(small) == [] and small.card.seen[-1]["contexts"][0]["size"] == 24576     # it works, so it stays
    small.press(type="engines.reset")
    until_idle(small)
    assert pinned(small) == ["65536"] and small.in_memory() == ["quick"]
    assert small.card.seen[-1]["contexts"] == []


def test_reset_leaves_a_pin_alone_that_jarvis_never_touched(small) -> None:
    small.start(**MUSE, card={"total": TOTAL, "voice": 2.6})
    small.press(type="engines.reset")
    until_idle(small)
    assert pinned(small) == [] and small.fake.read()["pinned"] == {"quick": 65536} and small.in_memory() == ["quick"]


def test_muse_beside_the_voice_loads_as_it_did_with_nothing_set(small, monkeypatch, capsys) -> None:
    """The PC on 28 December: 64K pinned, the reserve on automatic, at most 7 GB of RAM, 770 MB left on the card."""
    free_card(monkeypatch, 9.57)
    monkeypatch.setattr(hermes, "installed", lambda: True)
    small.engines._save(brain="quick")
    small.start(**MUSE, limits={"host": {"maxBytes": 7 * GIB}}, card={"total": 9.57 + 2.6, "voice": 2.6})
    calls = small.fake.read()["calls"]
    assert small.in_memory() == ["quick"] and small.loads() == ["quick"]
    assert not [c for c in calls if c.startswith(("memory set", "memory reset", "models context quick "))]
    assert small.fake.read()["limits"] == {"host": {"maxBytes": 7 * GIB}}
    assert small.card.seen[-1]["unreserved"].startswith("Nothing is reserved on the graphics card for the voice")
    assert "GB free (nothing kept free for the voice)" in capsys.readouterr().out


def test_nothing_is_said_about_the_reserve_when_there_is_one_or_no_voice_on_the_card(small) -> None:
    small.start(limits={"vram": {"reserveBytes": 5 * GIB}}, card={"total": TOTAL, "voice": 2.6})
    assert small.card.seen[-1]["unreserved"] == ""
    small.engines._card_limit = 0
    assert small.engines._unreserved()
    small.providers.save_providers(pipeline={"llm": local.SERVICE, "tts": "piper"})
    assert small.engines._unreserved() == ""


@pytest.mark.parametrize(("brain", "contexts"), [("quick", []), ("clever", ["24576"])])
def test_the_model_that_does_hermes_jobs_keeps_64k(small, monkeypatch, brain: str, contexts: list[str]) -> None:
    monkeypatch.setattr(hermes, "installed", lambda: True)
    small.engines._save(brain=brain)
    small.start(card={"total": 8.3 + 2.6 + int(magnitude.marked(1_600_000_000)) / G, "voice": 2.6},
                limits={"vram": {"reserveBytes": 5 * GIB}}, rungs=MUSE["rungs"])
    assert pinned(small) == contexts and small.in_memory() == ([] if brain == "quick" else ["quick"])
    if brain == "quick":
        said = small.model_step()["detail"]
        assert "It can't fit with a 64K context, and Hermes's jobs need that much." in said
        assert "press BRAIN on another model" in said


def test_a_longer_context_steps_down_to_64k_for_hermes(fake) -> None:  # noqa: F811
    lack = {"needs": 10.0, "free": 9.5}
    fake.write(models={"quick": {"_tag": "Installed", "installation": {}}}, pinned={"quick": 131072},
               rungs={"quick": {"131072": 10 * G, "65536": 9 * G, "32768": 8 * G, "24576": 7 * G, "16384": 6 * G}})
    assert magnitude.smaller_contexts("quick", lack) == ([65536, 32768, 24576, 16384], 131072)


def test_a_mixture_of_experts_that_does_hermes_jobs_keeps_64k(small, monkeypatch: pytest.MonkeyPatch) -> None:
    free_card(monkeypatch, 12.0)
    monkeypatch.setattr(hermes, "installed", lambda: True)
    small.start(**INKLING, card={"total": TOTAL, "voice": 2.6}, limits={"vram": {"reserveBytes": 5 * GIB}})
    small.push("clever")            # it is the brain as well
    until_idle(small, "clever")
    assert pinned(small, "clever") == [] and small.in_memory() == ["clever"]
