"""Starting JARVIS on a local model: one greeting with the news once the model and the voice are ready, every
message answered, and no alarm about work JARVIS does itself."""

from __future__ import annotations

import asyncio
import sys
import time
import types
from types import SimpleNamespace
from typing import Any

import pytest
from test_local_engines import card, fake, providers, unused_port  # noqa: F401  - fixtures
from test_qwen3_tts import FakeModel, qwen  # noqa: F401  - fixture
from test_self_control import pc  # noqa: F401  - fixture
from test_tool_budget import talk  # noqa: F401  - fixture

from jarvis.engines import route

HEADLINES = "1. Storm hits coast\n2. Nvidia climbs"


def said(p: Any) -> list[str]:
    return [str(m["content"]) for m in p.j._engine._history if m["role"] == "assistant"]


async def app(p: Any, text: str) -> None:
    await p.j.session.send_client_content(turns={"role": "user", "parts": [{"text": text}]})


# --- what arrives during a reply -------------------------------------------------------------------

def test_everything_that_arrives_during_a_reply_gets_its_own_answer(pc) -> None:  # noqa: F811
    p = pc.make()

    async def story() -> None:
        p.rounds[:] = ["Good evening, sir.", "The fan is off.", "A storm hits the coast.", "The GPU is busy."]
        done, voice = asyncio.Event(), p.j._engine._tts

        class Talking:
            async def speak(self, text: str) -> Any:
                await done.wait()
                async for pcm in voice.speak(text):
                    yield pcm

        p.j._engine._tts = Talking()
        await app(p, "[BRIEFING] Greet the user.")
        assert await p.until(lambda: len(p.prompts) == 1)
        await app(p, "[BRIEFING] The news: a storm.")
        await app(p, "[SYSTEM_ALERT] GPU load is at 98%.")
        await p.hear("is the fan off")
        done.set()
        assert await p.until(lambda: len(said(p)) == 4)

    p.run(story)
    assert said(p) == ["Good evening, sir.", "The fan is off.", "A storm hits the coast.", "The GPU is busy."]
    asked = [m[-1]["content"] for m in p.prompts]
    assert "is the fan off" in asked[1] and "storm" in asked[2] and "GPU" in asked[3]     # the user first
    for before, after in zip(p.prompts, p.prompts[1:], strict=False):
        assert after[:len(before)] == before        # what the model has read stays as it was
        assert after[len(before)]["role"] == "assistant"


def test_a_message_during_a_tool_waits_for_the_answer(pc) -> None:  # noqa: F811
    from test_self_control import call

    p = pc.make()

    async def story() -> None:
        run = p.j._execute_tool

        async def slow(fc: Any) -> Any:
            await app(p, "[SYSTEM_ALERT] GPU load is at 98%.")
            return await run(fc)

        p.j._execute_tool = slow
        await p.say("close it", [call("news_widget", action="dismiss")], "Nothing is up.", "The GPU is busy.")
        assert await p.until(lambda: "The GPU is busy." in said(p))

    p.run(story)
    roles = [m["role"] for m in p.j._engine._history]
    assert roles == ["user", "assistant", "tool", "assistant", "user", "assistant"]


def test_what_was_not_said_goes_to_the_next_conversation(pc) -> None:  # noqa: F811
    from providers.engine_pipeline import PipelineEngine

    p = pc.make()

    async def story() -> None:
        gate = asyncio.Event()

        class Slow:
            caps = p.j._engine._llm.caps

            async def chat(self, *a: Any, **k: Any) -> Any:
                await gate.wait()
                yield {"text": "x"}

        old = PipelineEngine(Slow(), config=p.cfg)
        for text in ("[BRIEFING] news", "[SYSTEM_ALERT] hot", "a typed question"):
            await old.send_client_content(turns={"parts": [{"text": text}]})
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        left = old.unsaid()
        await old.close()
        assert [t[0] for t in left] == ["[BRIEFING] news", "[SYSTEM_ALERT] hot"]
        p.rounds[:] = ["News.", "Hot."]
        p.j._engine.say_later(left)
        await p.j._engine.warmup()
        assert await p.until(lambda: said(p) == ["News.", "Hot."])

    p.run(story)


def test_news_waits_for_a_model_that_is_not_there(pc) -> None:  # noqa: F811
    p = pc.make()

    async def story() -> None:
        engine, llm = p.j._engine, p.j._engine._llm

        class Gone:
            caps = llm.caps

            async def chat(self, *a: Any, **k: Any) -> Any:
                raise route.NotLoaded("No model.")
                yield

        engine._llm = Gone()
        await app(p, "[BRIEFING] The news.")
        assert await p.until(lambda: engine._waiting)
        engine._llm = llm
        await p.say("hello", "Hello.", "A storm.")
        assert await p.until(lambda: said(p) == ["Hello.", "A storm."])

    p.run(story)


# --- the opening briefing --------------------------------------------------------------------------

@pytest.fixture
def start(pc, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    import jarvis_live

    news = {"wait": 0.0, "text": HEADLINES}
    monkeypatch.setattr(jarvis_live, "_fetch_news_sync", lambda topic: time.sleep(news["wait"]) or news["text"])
    monkeypatch.setattr(jarvis_live, "load_memory", dict)
    monkeypatch.setattr(jarvis_live, "pop_last_session", lambda: None)
    p = pc.make()
    ready = SimpleNamespace(at=0.4)

    def run(story: Any) -> None:
        async def go() -> None:
            p.j._warm = asyncio.create_task(asyncio.sleep(ready.at))
            await story(asyncio.create_task(p.j._send_startup_briefing({})))
        p.run(go)

    return SimpleNamespace(p=p, j=p.j, run=run, news=news, ready=ready, pc=pc)


def test_one_greeting_with_the_news_once_the_voice_is_ready(start) -> None:
    p = start.p

    async def story(briefing: Any) -> None:
        await asyncio.sleep(0.2)
        assert p.prompts == [] and start.j._briefing_waits      # and JARVIS doesn't fall asleep meanwhile
        await briefing
        assert await p.until(lambda: said(p))

    start.run(story)
    [prompt] = p.prompts
    asked = prompt[-1]["content"]
    assert "Greet the user" in asked and "Storm hits coast" in asked and "fetching" not in asked
    assert len(start.pc.ui.on_screen()) == 2 and not start.j._briefing_waits


def test_a_question_during_the_start_is_answered_first_and_at_once(start) -> None:
    p = start.p

    async def story(briefing: Any) -> None:
        await asyncio.sleep(0.05)
        start.j._last_user_speech = time.monotonic() - 1.9
        start.j._last_heard = "is the fan off"
        await p.say("is the fan off", "It is, sir.")
        assert not briefing.done() and said(p) == ["It is, sir."]
        await briefing
        assert await p.until(lambda: len(said(p)) == 2)

    start.run(story)
    asked = p.prompts[-1][-1]["content"]
    assert "Storm hits coast" in asked and "Greet the user" not in asked


def test_slow_news_follows_the_greeting(start) -> None:
    p, start.news["wait"] = start.p, 4.5

    async def story(briefing: Any) -> None:
        await briefing
        assert await p.until(lambda: len(said(p)) == 2)

    start.run(story)
    assert "Greet the user" in p.prompts[0][-1]["content"] and "Storm" not in p.prompts[0][-1]["content"]
    assert "Storm hits coast" in p.prompts[1][-1]["content"]


def test_news_for_a_sleeping_jarvis_is_on_the_screen_and_in_the_log(start) -> None:
    async def story(briefing: Any) -> None:
        start.j._awake = False
        await briefing

    start.run(story)
    assert start.p.prompts == [] and len(start.pc.ui.on_screen()) == 2
    assert "asleep when the briefing was ready" in start.pc.logs()


# --- alerts ----------------------------------------------------------------------------------------

@pytest.fixture
def monitor(providers, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    from actions import system_monitor as sm

    now = {"gpu": 98.0, "cpu": 5.0}
    monkeypatch.setattr(sm, "_get_gpu_usage", lambda: now["gpu"])
    monkeypatch.setattr(sm, "_get_cpu_temp", lambda: -1.0)
    monkeypatch.setattr(sm.psutil, "cpu_percent", lambda interval=None: now["cpu"])
    monkeypatch.setattr(sm.psutil, "virtual_memory", lambda: SimpleNamespace(percent=40.0))
    monkeypatch.setattr(sm.time, "monotonic", lambda: 10_000.0)
    return SimpleNamespace(m=sm.SystemMonitor(), now=now)


def test_jarvis_does_not_warn_about_its_own_work(monitor) -> None:
    monitor.now["cpu"] = 99.0
    assert not any(monitor.m.check(own_work=True) for _ in range(20))
    assert monitor.m.check() is None and monitor.m.check() is None      # one reading is no alert
    alert = monitor.m.check()
    assert "GPU load is at 98%" in alert and "CPU usage" in alert


def test_a_peak_is_no_alert(monitor) -> None:
    for gpu in (98, 98, 20, 98, 98):
        monitor.now["gpu"] = gpu
        assert monitor.m.check() is None


def test_own_work_is_a_load_a_reply_or_the_voice(pc, monkeypatch) -> None:  # noqa: F811
    p = pc.make()
    monkeypatch.setattr(route, "voice", {})

    async def story() -> None:
        assert not p.j._own_work()
        with route.hold():
            assert p.j._own_work()
        route.voice["qwen3_tts"] = "loading"
        assert p.j._own_work()
        route.voice["qwen3_tts"] = "ready"
        assert not p.j._own_work()
        p.j._warm = asyncio.create_task(asyncio.sleep(0.05))
        assert p.j._own_work()
        await p.j._warm
        assert not p.j._own_work()

    p.run(story)


def test_an_alert_waits_until_it_can_be_said_and_is_in_the_log(pc, monkeypatch) -> None:  # noqa: F811
    import jarvis_live

    p, real = pc.make(), asyncio.sleep
    alerts = ["[SYSTEM_ALERT] GPU load is at 98%. Briefly inform the user in their language."]
    p.j._sys_monitor = SimpleNamespace(check=lambda own: alerts.pop() if alerts else None)

    async def story() -> None:
        monkeypatch.setattr(jarvis_live.asyncio, "sleep", lambda s: real(0.01 if s == 10 else s))
        p.j._awake = False
        task = asyncio.create_task(p.j._run_system_monitor())
        assert await p.until(lambda: "GPU load is at 98%." in pc.logs())
        await real(0.1)
        assert p.prompts == []
        p.j._awake = True
        assert await p.until(lambda: said(p))
        await real(0.1)
        task.cancel()

    p.run(story)
    assert len(p.prompts) == 1 and "GPU load" in p.prompts[0][-1]["content"]


def test_what_cannot_be_said_is_in_the_log(pc) -> None:  # noqa: F811
    p = pc.make()

    async def story() -> None:
        async def broken(**k: Any) -> None:
            raise ConnectionError("gone")

        p.j.session = SimpleNamespace(send_client_content=broken)
        p.j._routine_say("take the bread out")
        assert await p.until(lambda: 'Could not say the reminder "take the bread out": gone' in pc.logs())

    p.run(story)


# --- side work, and the files on disk --------------------------------------------------------------

@pytest.mark.parametrize(("can", "chosen", "sent"), [
    (None, "", "none"), (["none", "low", "high"], "", "none"), (["low", "high"], "", "low"),
    (["high"], "", ""), (["none", "high"], "high", "high")])
def test_side_work_thinks_as_little_as_it_can(monkeypatch, can, chosen, sent) -> None:
    monkeypatch.setattr(route, "known", {"m": {"efforts": can}} if can else {})
    monkeypatch.setattr(route, "efforts", {"m": chosen} if chosen else {})
    monkeypatch.setattr(route, "moved", {})
    assert route.target(route.BASE_URL, "m", spoken=False).effort == sent


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch):
    disk: dict[str, str] = {}

    def snapshot_download(name: str, local_files_only: bool = False) -> str:
        assert local_files_only
        if name not in disk:
            raise FileNotFoundError(name)
        return disk[name]

    mod = types.ModuleType("huggingface_hub")
    mod.snapshot_download = snapshot_download      # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", mod)
    return disk


def test_the_voice_is_loaded_from_disk_when_it_is_there(qwen, hub, monkeypatch) -> None:  # noqa: F811
    hub["Qwen/voice"] = "/cache/voice"
    qwen._load("Qwen/voice")
    qwen._load("Qwen/other")
    assert FakeModel.loaded == ["/cache/voice", "Qwen/other"]

    real = FakeModel.from_pretrained.__func__

    def half(cls: Any, name: str) -> Any:
        if name.startswith("/"):
            raise OSError("model.safetensors is missing")
        return real(cls, name)

    qwen._models.clear()
    monkeypatch.setattr(FakeModel, "from_pretrained", classmethod(half))
    qwen._load("Qwen/voice")
    assert FakeModel.loaded[-1] == "Qwen/voice"


def test_whisper_asks_the_internet_only_for_what_is_missing(providers, monkeypatch) -> None:  # noqa: F811
    from providers import stt_whisper

    asked: list[tuple[str, bool]] = []

    class Model:
        def __init__(self, name: str, local_files_only: bool = False, **how: Any) -> None:
            asked.append((name, local_files_only))
            if name == "new" and local_files_only:
                raise FileNotFoundError(name)

    mod = types.ModuleType("faster_whisper")
    mod.WhisperModel = Model    # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", mod)
    for name in ("small", "new"):
        ears = stt_whisper.PROVIDER["build"]({"model": name, "backend": "local"}) if "build" in getattr(
            stt_whisper, "PROVIDER", {}) else stt_whisper.WhisperSTT({"model": name, "backend": "local"})
        ears._load_blocking()
    assert asked == [("small", True), ("new", True), ("new", False)]
