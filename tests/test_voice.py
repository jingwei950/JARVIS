"""The voice loop, against a fake Gemini Live session and fake audio devices."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any

import numpy as np
import pytest
from google.genai import types as t

from jarvis.audio.dsp import EchoGuard, visemes
from jarvis.audio.gate import GateState, Route, route
from jarvis.audio.hotkeys import GlobalPTT
from jarvis.core.assistant import Assistant
from jarvis.core.config import Settings
from jarvis.engine import gemini_live as gl
from jarvis.engine import make_engine, prompt

# --- fakes -------------------------------------------------------------------------


def loud(n: int = 1280, amp: int = 8000) -> bytes:
    return (np.sin(np.arange(n) / 5) * amp).astype(np.int16).tobytes()


class FakeMic:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    def stop(self) -> None: ...


class FakeSpeaker:
    def __init__(self) -> None:
        self.played: list[bytes] = []
        self.speaking = False
        self.cleared = 0
        self.level = 0.0

    def play(self, pcm: bytes) -> None:
        self.played.append(pcm)

    def clear(self) -> None:
        self.cleared += 1
        self.speaking = False

    def stop(self) -> None: ...


class FakeWake:
    available = True

    def __init__(self) -> None:
        self.hit = False

    def heard(self, block: bytes) -> bool:
        return self.hit


class FakeSession:
    def __init__(self, script: list[t.LiveServerMessage]) -> None:
        self.script = script
        self.audio: list[bytes] = []
        self.tool_responses: list[t.FunctionResponse] = []
        self.texts: list[str] = []
        self.done = asyncio.Event()

    async def receive(self):  # one "turn" per call, like the SDK
        while self.script:
            yield self.script.pop(0)
        self.done.set()
        await asyncio.Event().wait()

    async def send_realtime_input(self, *, audio: t.Blob) -> None:
        self.audio.append(audio.data)

    async def send_tool_response(self, *, function_responses: list[t.FunctionResponse]) -> None:
        self.tool_responses.extend(function_responses)

    async def send_client_content(self, *, turns: t.Content, turn_complete: bool) -> None:
        self.texts.append(turns.parts[0].text)


def msg(**kw: Any) -> t.LiveServerMessage:
    return t.LiveServerMessage(**kw)


def server(**kw: Any) -> t.LiveServerMessage:
    return msg(server_content=t.LiveServerContent(**kw))


@pytest.fixture
def assistant(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Assistant:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    return Assistant(Settings(tmp_path / "settings.json"))


def engine_with(assistant: Assistant, sessions: dict[str, Any], opened: list[str]) -> gl.GeminiLiveEngine:
    @asynccontextmanager
    async def connect(*, model: str, config: Any):
        opened.append(model)
        s = sessions[model]
        if isinstance(s, Exception):
            raise s
        yield s

    eng = gl.GeminiLiveEngine(assistant, mic=FakeMic(), speaker=FakeSpeaker(), wake=FakeWake(), connect=connect)
    assistant.engine = eng
    return eng


def record(assistant: Assistant) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    assistant.bus.subscribe(events.append)
    return events


async def until(cond, timeout: float = 3.0) -> None:
    async def wait() -> None:
        while not cond():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait(), timeout)


# --- pure pieces -------------------------------------------------------------------


@pytest.mark.parametrize(("g", "expect"), [
    (GateState(locked=True, asleep=True), "locked"),
    (GateState(asleep=True, speaking=True), "asleep"),
    (GateState(speaking=True, muted=True), "speaking"),
    (GateState(in_echo_tail=True, push_to_talk=True), "echo"),
    (GateState(push_to_talk=True, muted=True), "ptt"),
    (GateState(push_to_talk=True, ptt_held=True), "open"),
    (GateState(muted=True), "muted"),
    (GateState(phone_audio=True), "phone"),
    (GateState(), "open"),
])
def test_gates_run_in_the_old_order(g: GateState, expect: str) -> None:
    assert route(g)[1] == expect


def test_echo_tail_passes_only_sustained_loud_speech() -> None:
    e = EchoGuard()
    e.note_output(0.05, now=100.0)
    assert e.in_tail(100.3) and not e.in_tail(100.7)
    assert route(GateState(in_echo_tail=True), e.is_speech(0.08))[0] == Route.DROP  # echo-ish
    assert [e.is_speech(0.3) for _ in range(3)] == [False, False, True]


def test_visemes_follow_the_audio() -> None:
    frames = visemes(loud(2400))
    assert len(frames) == 5 and all(len(f) == 3 for f in frames)
    assert max(f[0] for f in frames) > 0.2
    assert max(f[0] for f in visemes(bytes(4800))) == 0


@pytest.mark.parametrize(("text", "kind"), [
    ("429 RESOURCE_EXHAUSTED quota", "quota"),
    ("404 NOT_FOUND models/x is not found", "gone"),
    ("400 API key not valid", "key"),
    ("ConnectionClosedError 1011 keepalive", "network"),
    ("something odd", "other"),
])
def test_errors_are_classified(text: str, kind: str) -> None:
    assert gl.classify(RuntimeError(text)) == kind


def test_ladder_skips_cooling_models() -> None:
    first, second = gl.LIVE_MODELS[:2]
    ladder = gl.Ladder([first, second])
    assert ladder.candidates(0) == [first, second]
    ladder.cool(first, gl.QUOTA_COOLDOWN, now=0)
    assert ladder.candidates(10) == [second]
    ladder.cool(second, gl.GONE_COOLDOWN, now=0)
    assert ladder.candidates(10) == [first]  # all cooling: the one ready soonest
    assert ladder.candidates(301) == [first]


def test_session_config_matches_the_old_app() -> None:
    decl = [{"name": "system_status", "description": "x", "parameters": {"type": "object", "properties": {}}}]
    cfg = gl.build_config({"voice_name": "Puck", "proactive_audio": True, "turn_tuning": {"end_sensitivity": "low"},
                           "thinking_enabled": False}, "be brief", decl, "handle-1")
    assert cfg.response_modalities == [t.Modality.AUDIO]
    assert cfg.speech_config.voice_config.prebuilt_voice_config.voice_name == "Puck"
    assert cfg.session_resumption.handle == "handle-1"
    assert cfg.context_window_compression.sliding_window is not None
    assert cfg.input_audio_transcription is not None and cfg.output_audio_transcription is not None
    assert cfg.tools[0].function_declarations[0].name == "system_status"
    assert cfg.proactivity.proactive_audio is True
    aad = cfg.realtime_input_config.automatic_activity_detection
    assert aad.end_of_speech_sensitivity.name == "END_SENSITIVITY_LOW"
    assert cfg.thinking_config.thinking_budget == 0
    assert gl.build_config({"voice_name": "Nobody"}, "", [], None).speech_config.voice_config \
        .prebuilt_voice_config.voice_name == "Charon"


def test_prompt_has_tools_memory_and_last_session() -> None:
    text = prompt.build({"user_name": "Tony", "conversation_language": "English"}, ["system_status"],
                        memory_block="- likes tea", last_session="Talked about the build.")
    assert "Tony" in text and "system_status" in text and "likes tea" in text
    assert "Talked about the build." in text and "Speak English" in text


def test_auto_engine_needs_a_key(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    a = Assistant(Settings(tmp_path / "s.json"))
    assert type(make_engine("auto", a)).__name__ == "DemoEngine"
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert type(make_engine("auto", a)).__name__ == "GeminiLiveEngine"


def test_global_ptt_keys() -> None:
    sent: list[str] = []
    loop = asyncio.new_event_loop()
    ptt = GlobalPTT(loop, lambda m: sent.append(m["type"]))
    for key, down in [("space", True), ("space", False), ("ctrl", True), ("space", True), ("space", True),
                      ("space", False), ("ctrl", False)]:
        ptt.key_event(key, down)
    loop.run_until_complete(asyncio.sleep(0.01))
    loop.close()
    assert sent == ["ptt.down", "ptt.up"]


# --- the engine against a fake session ---------------------------------------------


async def test_a_spoken_turn(assistant: Assistant) -> None:
    session = FakeSession([
        msg(session_resumption_update=t.LiveServerSessionResumptionUpdate(new_handle="h1", resumable=True)),
        server(input_transcription=t.Transcription(text="what's the ")),
        server(input_transcription=t.Transcription(text="time")),
        server(model_turn=t.Content(parts=[t.Part(inline_data=t.Blob(data=loud(4800),
                                                                     mime_type="audio/pcm;rate=24000"))])),
        server(output_transcription=t.Transcription(text="It's noon, sir.")),
        server(turn_complete=True),
    ])
    opened: list[str] = []
    eng = engine_with(assistant, {gl.LIVE_MODELS[0]: session}, opened)
    events = record(assistant)
    task = asyncio.create_task(eng.run())
    await until(session.done.is_set)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    finals = [(e["role"], e["text"]) for e in events if e["type"] == "transcript" and e["final"]]
    assert finals == [("user", "what's the time"), ("jarvis", "It's noon, sir.")]
    states = [e["state"] for e in events if e["type"] == "state"]
    assert "standby" in states and "speaking" in states
    assert eng._speaker.played and any(e["type"] == "visemes" for e in events)
    assert eng.resume_handle == "h1" and opened == [gl.LIVE_MODELS[0]]


async def test_tool_calls_are_answered(assistant: Assistant) -> None:
    call = t.FunctionCall(id="c1", name="system_status", args={})
    session = FakeSession([msg(tool_call=t.LiveServerToolCall(function_calls=[call]))])
    eng = engine_with(assistant, {gl.LIVE_MODELS[0]: session}, [])
    events = record(assistant)
    task = asyncio.create_task(eng.run())
    await until(lambda: bool(session.tool_responses))
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    resp = session.tool_responses[0]
    assert resp.id == "c1" and resp.name == "system_status"
    assert resp.response["result"].startswith("status=")
    assert [e["type"] for e in events if e["type"].startswith("tool.")] == ["tool.start", "tool.end"]


async def test_quota_fails_over_to_the_next_model(assistant: Assistant) -> None:
    session = FakeSession([server(turn_complete=True)])
    opened: list[str] = []
    eng = engine_with(assistant, {gl.LIVE_MODELS[0]: RuntimeError("429 RESOURCE_EXHAUSTED"),
                                  gl.LIVE_MODELS[1]: session}, opened)
    task = asyncio.create_task(eng.run())
    await until(session.done.is_set)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert opened == gl.LIVE_MODELS[:2]
    assert eng.ladder.candidates()[0] == gl.LIVE_MODELS[1]


async def test_bad_key_waits_for_a_new_one(assistant: Assistant) -> None:
    session = FakeSession([])
    sessions: dict[str, Any] = {m: RuntimeError("400 API key not valid") for m in gl.LIVE_MODELS}
    opened: list[str] = []
    eng = engine_with(assistant, sessions, opened)
    task = asyncio.create_task(eng.run())
    await until(lambda: assistant.state == "error")
    assert "key" in assistant.bus.latest("state")["reason"]
    sessions[gl.LIVE_MODELS[0]] = session
    await assistant.apply_settings({"gemini_api_key": "new"})
    await until(session.done.is_set)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert opened == [gl.LIVE_MODELS[0], gl.LIVE_MODELS[0]]


async def test_voice_change_reconnects_and_resumes(assistant: Assistant) -> None:
    handle = t.LiveServerSessionResumptionUpdate(new_handle="h9", resumable=True)
    first = FakeSession([msg(session_resumption_update=handle)])
    opened: list[str] = []
    eng = engine_with(assistant, {gl.LIVE_MODELS[0]: first}, opened)
    task = asyncio.create_task(eng.run())
    await until(first.done.is_set)
    first.done.clear()
    await assistant.bus.dispatch({"type": "settings.update", "patch": {"voice_name": "Kore"}})
    await until(lambda: len(opened) == 2)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert assistant.settings.get("voice_name") == "Kore" and eng.resume_handle == "h9"


async def test_mic_gates_and_wake_word(assistant: Assistant) -> None:
    session = FakeSession([])
    eng = engine_with(assistant, {gl.LIVE_MODELS[0]: session}, [])
    task = asyncio.create_task(eng.run())
    await until(session.done.is_set)
    mic: FakeMic = eng._mic

    await mic.queue.put(loud())
    await until(lambda: len(session.audio) == 1)

    assistant.set_muted(True)
    await mic.queue.put(loud())
    await asyncio.sleep(0.05)
    assert len(session.audio) == 1
    assistant.set_muted(False)

    await eng.go_to_sleep()
    assert assistant.state == "sleeping"
    await mic.queue.put(loud())
    await asyncio.sleep(0.05)
    assert len(session.audio) == 1 and assistant.asleep
    eng._wake.hit = True
    await mic.queue.put(loud())
    await until(lambda: not assistant.asleep)
    assert assistant.state == "listening"

    await assistant.bus.dispatch({"type": "input.text", "text": "hello"})
    assert session.texts == ["hello"]
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_session_summary_is_saved_for_next_time(assistant: Assistant, tmp_path) -> None:
    eng = gl.GeminiLiveEngine(assistant, mic=FakeMic(), speaker=FakeSpeaker(), wake=FakeWake())
    assert await eng.save_summary(lambda p: asyncio.sleep(0, "x")) == ""  # nothing said yet
    eng._history = [("user", "remind me about the dentist"), ("jarvis", "Noted, sir.")]

    async def gen(p: str) -> str:
        assert "dentist" in p
        return "The user asked to be reminded about the dentist."

    for _ in range(4):
        await eng.save_summary(gen)
    items = json.loads((tmp_path / "memory" / "sessions.json").read_text())
    assert len(items) == 3
    assert gl._last_summary() == "The user asked to be reminded about the dentist."
    assert "dentist" in eng.system_prompt()


async def test_no_key_shows_an_error(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    a = Assistant(Settings(tmp_path / "s.json"))
    await gl.GeminiLiveEngine(a, mic=FakeMic(), speaker=FakeSpeaker()).run()
    assert a.state == "error" and "API key" in a.bus.latest("state")["reason"]


class FakeModels:
    def __init__(self, models: list[t.Model]) -> None:
        self._models = models

    async def list(self):
        async def gen():
            for m in self._models:
                yield m

        return gen()


async def test_gone_models_fall_back_to_what_the_key_can_use(assistant: Assistant) -> None:
    session = FakeSession([])
    sessions: dict[str, Any] = {m: RuntimeError("server rejected WebSocket connection: HTTP 404")
                                for m in gl.LIVE_MODELS}
    sessions["models/gemini-9-live"] = session
    opened: list[str] = []
    eng = engine_with(assistant, sessions, opened)

    class Client:
        class aio:  # noqa: N801
            models = FakeModels([t.Model(name="models/gemini-9-live", supported_actions=["bidiGenerateContent"]),
                                 t.Model(name="models/gemini-9-flash", supported_actions=["generateContent"])])

    eng._client = Client()
    task = asyncio.create_task(eng.run())
    await until(session.done.is_set)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert opened == [*gl.LIVE_MODELS, "models/gemini-9-live"]


def test_live_models_can_be_pinned(assistant: Assistant) -> None:
    assistant.settings.update({"live_models": ["models/x-live"]})
    assert gl.GeminiLiveEngine(assistant, mic=FakeMic(), speaker=FakeSpeaker()).ladder.models == ["models/x-live"]


async def test_speaking_shows_listening_then_thinking(assistant: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gl, "VOICE_HANG", 0.2)
    session = FakeSession([])
    eng = engine_with(assistant, {gl.LIVE_MODELS[0]: session}, [])
    task = asyncio.create_task(eng.run())
    await until(session.done.is_set)
    events = record(assistant)
    for _ in range(30):
        await eng._mic.queue.put(bytes(2560))  # room noise while it learns the floor
    for _ in range(4):
        await eng._mic.queue.put(loud())
    await until(lambda: assistant.state == "listening")
    levels = [e["in"] for e in events if e["type"] == "audio.level"]
    assert max(levels) > 0.5
    await until(lambda: assistant.state == "thinking", timeout=3)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_quiet_room_is_not_a_voice(assistant: Assistant) -> None:
    eng = gl.GeminiLiveEngine(assistant, mic=FakeMic(), speaker=FakeSpeaker())
    assistant.set_state("standby")
    for _ in range(40):
        eng._voice_activity(-52.0, 1.0)
    assert eng._floor_db < -48
    assert assistant.state == "standby"
