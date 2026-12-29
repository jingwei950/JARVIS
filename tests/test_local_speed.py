"""Local models get faster: Ollama kept warm, Whisper on the GPU with a CPU
fallback, short spoken answers, and learned shortcuts that skip the model."""

from __future__ import annotations

import asyncio
import json

from jarvis import compat


def _prov(name: str):
    compat.activate()
    import importlib

    return importlib.import_module(f"providers.{name}")


# ── Ollama stays loaded ────────────────────────────────────────────────────
class _Resp:
    status_code = 200
    text = ""


class _FakeClient:
    posts: list = []

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, headers=None):
        _FakeClient.posts.append((url, json))
        return _Resp()


class _FakeHttpx:
    AsyncClient = _FakeClient


def test_ollama_root_is_found_only_for_ollama() -> None:
    llm = _prov("llm_openai")
    assert llm.ollama_root("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434"
    assert llm.ollama_root("http://127.0.0.1:1234/v1") == ""
    assert llm.ollama_root("https://api.groq.com/openai/v1") == ""


def test_warmup_reads_the_prompt_once_then_keeps_the_model_loaded() -> None:
    llm_mod = _prov("llm_openai")
    m = llm_mod.OpenAICompatLLM({"base_url": "http://127.0.0.1:11434", "model": "gemma4:12b"})
    m._httpx = _FakeHttpx
    _FakeClient.posts = []
    logs: list[str] = []
    asyncio.run(m.warmup([{"role": "system", "content": "You are JARVIS."}], None, logs.append))
    urls = [u for u, _ in _FakeClient.posts]
    assert urls == ["http://127.0.0.1:11434/v1/chat/completions",
                    "http://127.0.0.1:11434/api/generate"]
    assert _FakeClient.posts[0][1]["max_tokens"] == 1
    assert _FakeClient.posts[1][1] == {"model": "gemma4:12b", "keep_alive": "60m"}
    assert any("warm" in line for line in logs)


def test_a_cloud_model_is_not_warmed() -> None:
    llm_mod = _prov("llm_openai")
    m = llm_mod.OpenAICompatLLM({"base_url": "https://api.groq.com/openai/v1", "model": "x"})
    m._httpx = _FakeHttpx
    _FakeClient.posts = []
    asyncio.run(m.warmup([], None))
    assert asyncio.run(m.keep_warm()) is False
    assert _FakeClient.posts == []


# ── Whisper on the graphics card falls back to the CPU ─────────────────────
def test_whisper_falls_back_to_cpu_when_the_card_fails(monkeypatch) -> None:
    stt = _prov("stt_whisper")
    w = stt.WhisperSTT({"device": "cuda", "model": "small"})
    loads: list[str] = []

    class _Model:
        def __init__(self, device):
            self.device = device

    async def fake_ensure(log=None):
        if w._model is None:
            loads.append(w.device)
            w._model = _Model(w.device)
        return w._model

    def fake_transcribe(samples):
        if w._model.device == "cuda":
            raise RuntimeError("Library cublas64_12.dll is not found")
        return ""

    monkeypatch.setattr(w, "_ensure_model", fake_ensure)
    monkeypatch.setattr(w, "_transcribe_blocking", fake_transcribe)
    logs: list[str] = []
    asyncio.run(w.warmup(logs.append))
    assert loads == ["cuda", "cpu"] and w.device == "cpu"
    assert any("using the CPU instead" in line for line in logs)


# ── short spoken answers ───────────────────────────────────────────────────
def test_pipeline_asks_for_short_spoken_answers() -> None:
    ep = _prov("engine_pipeline")

    class Cfg:
        system_instruction = "You are JARVIS."
        tools: list = []

    eng = ep.PipelineEngine(_LLM([]), config=Cfg())
    assert eng._system.startswith("You are JARVIS.") and ep.SPOKEN_RULE in eng._system


# ── learned shortcuts ──────────────────────────────────────────────────────
def test_tidy_drops_wake_words_and_politeness_but_keeps_on_and_off() -> None:
    sc = _prov("shortcuts")
    assert sc.tidy("Hey Jarvis, can you turn off the fan for me?") == "turn off the fan"
    assert sc.tidy("Javis turn off the fan please") == "turn off the fan"
    assert sc.tidy("turn on the fan") != sc.tidy("turn off the fan")


def test_results_that_ask_or_fail_are_not_successes() -> None:
    sc = _prov("shortcuts")
    assert sc.result_ok("Done.")
    assert sc.result_ok("Fan in My Room: Off.")
    assert not sc.result_ok("Which room?")
    assert not sc.result_ok("The Home service isn't answering.")
    assert not sc.result_ok("status=failed action=chu_lai")


def test_book_learns_matches_and_persists(tmp_path) -> None:
    sc = _prov("shortcuts")
    path = tmp_path / "shortcuts.json"
    book = sc.ShortcutBook(path)
    assert not book.learn("fan off", "chu_lai", {})               # too short to be sure
    assert not book.learn("open the browser now", "open_app", {})  # not a shortcut tool
    off = {"action": "change", "kind": "fan", "power": False}
    assert not book.learn("Turn off the fan.", "chu_lai", off)    # once could be a mishearing
    assert book.match("turn off the fan") is None
    book = sc.ShortcutBook(path)
    assert book.learn("Hey Jarvis, turn off the fan", "chu_lai", off)
    again = sc.ShortcutBook(path)
    assert again.match("hey jarvis turn off the fan please") == (
        "chu_lai", off)
    assert again.match("turn on the fan") is None
    assert json.loads(path.read_text())["shortcuts"]["turn off the fan"]["uses"] == 1


def test_vague_and_misheard_sentences_never_become_shortcuts(tmp_path) -> None:
    sc = _prov("shortcuts")
    book = sc.ShortcutBook(tmp_path / "s.json")
    fan = {"action": "change", "kind": "fan", "speed": 5}
    for said in ("Could you try it again?", "turn that back on", "Turn the van speed to 3"):
        assert not book.learn(said, "chu_lai", fan) and not book.learn(said, "chu_lai", fan), said
    assert not book.learn("turn the fan to 5", "chu_lai", fan)
    assert not book.learn("turn the fan to 5", "chu_lai", {**fan, "speed": 4})    # not the same thing twice


def test_shortcuts_saved_by_the_old_rule_go_unless_they_were_used(tmp_path) -> None:
    sc = _prov("shortcuts")
    path = tmp_path / "shortcuts.json"
    on = {"tool": "chu_lai", "args": {"action": "change", "kind": "fan", "power": True}}
    path.write_text(json.dumps({"version": 1, "shortcuts": {
        "turn on the fan": {**on, "uses": 1}, "try it again": {**on, "uses": 0},
        "try that again": {**on, "uses": 3}, "set the fin to 20": {**on, "uses": 0}}}))
    assert len(sc.ShortcutBook(path)) == 1
    assert list(json.loads(path.read_text())["shortcuts"]) == ["turn on the fan"]


class _LLM:
    caps = {"tools": True, "tool_format": "openai", "vision": False}

    def __init__(self, script):
        self.script, self.calls = list(script), 0

    async def chat(self, messages, tools=None, **kw):
        self.calls += 1
        for ev in (self.script.pop(0) if self.script else [{"text": "ok"}]):
            await asyncio.sleep(0)
            yield ev


class _STT:
    caps: dict = {}

    def __init__(self, text):
        self.text = text

    async def transcribe(self, pcm, sample_rate=16000, language="", log=None):
        return self.text


class _FR:
    def __init__(self, id, name, result):
        self.id, self.name, self.response = id, name, {"result": result}


def _run_turn(eng, ep, result: str):
    """Say something, answer every tool call with `result`, collect messages."""
    async def go():
        got = []
        eng._mic, eng._mic_bytes = [b"\x00\x01" * 4000], 8000
        await eng.flush_microphone()
        for _ in range(40):
            try:
                msg = await asyncio.wait_for(eng._queue.get(), 0.5)
            except TimeoutError:
                break
            got.append(msg)
            if msg.tool_call:
                await eng.send_tool_response(function_responses=[
                    _FR(c.id, c.name, result) for c in msg.tool_call.function_calls])
            if msg.server_content and msg.server_content.turn_complete:
                break
        return got
    return asyncio.run(go())


def _said(msgs) -> str:
    return " ".join(m.server_content.output_transcription.text for m in msgs
                    if m.server_content and m.server_content.output_transcription)


def test_a_command_that_worked_runs_without_the_model_next_time(tmp_path) -> None:
    ep, sc = _prov("engine_pipeline"), _prov("shortcuts")
    from providers.base import FunctionCall

    book = sc.ShortcutBook(tmp_path / "s.json")
    call = FunctionCall(id="c1", name="chu_lai", args={"action": "change", "kind": "fan", "power": False})
    llm = _LLM([[{"tool_calls": [call]}], [{"text": "The fan is off, sir."}]])

    class Cfg:
        system_instruction = "You are JARVIS."
        tools = [{"function_declarations": [{"name": "chu_lai", "description": "home",
                                             "parameters": {"type": "OBJECT", "properties": {}}}]}]

    book.learn("turn off the fan", "chu_lai", dict(call.args))      # it worked once before
    eng = ep.PipelineEngine(llm, _STT("Hey Jarvis, turn off the fan."), config=Cfg(), shortcuts=book)
    first = _run_turn(eng, ep, "Fan in My Room: Off.")
    assert llm.calls == 2 and "fan is off" in _said(first)
    assert book.match("turn off the fan") is not None

    second = _run_turn(eng, ep, "Fan in My Room: Off.")
    assert llm.calls == 2                       # the model was not asked again
    assert _said(second) == "Fan in My Room: Off."
    calls = [c for m in second if m.tool_call for c in m.tool_call.function_calls]
    assert [c.name for c in calls] == ["chu_lai"] and calls[0].args["power"] is False


def test_a_shortcut_that_asks_back_hands_over_to_the_model(tmp_path) -> None:
    ep, sc = _prov("engine_pipeline"), _prov("shortcuts")
    book = sc.ShortcutBook(tmp_path / "s.json")
    for _ in range(2):
        book.learn("turn off the fan", "chu_lai", {"action": "change", "power": False})
    llm = _LLM([[{"text": "Which room, sir?"}]])
    eng = ep.PipelineEngine(llm, _STT("turn off the fan"), shortcuts=book)
    msgs = _run_turn(eng, ep, "Which room?")
    assert llm.calls == 1 and "Which room, sir?" in _said(msgs)


def test_injected_text_never_teaches_a_shortcut(tmp_path) -> None:
    ep, sc = _prov("engine_pipeline"), _prov("shortcuts")
    from providers.base import FunctionCall

    book = sc.ShortcutBook(tmp_path / "s.json")
    call = FunctionCall(id="c1", name="chu_lai", args={"action": "read"})
    eng = ep.PipelineEngine(_LLM([[{"tool_calls": [call]}], [{"text": "ok"}]]), shortcuts=book)

    async def go():
        await eng.send_client_content(turns={"role": "user", "parts": [{"text": "[BRIEFING] read the home"}]})
        for _ in range(20):
            msg = await asyncio.wait_for(eng._queue.get(), 0.5)
            if msg.tool_call:
                await eng.send_tool_response(function_responses=[_FR("c1", "chu_lai", "All off.")])
            if msg.server_content and msg.server_content.turn_complete:
                return
    asyncio.run(go())
    assert len(book) == 0


def test_a_status_read_never_becomes_a_shortcut(tmp_path) -> None:
    sc = _prov("shortcuts")
    book = sc.ShortcutBook(tmp_path / "s.json")
    assert not book.learn("turn the fan light on", "chu_lai", {"action": "read", "kind": "fan"})
    assert not book.learn("what is on at home", "chu_lai", {"room": "my room"})
    on = {"action": "turn_on", "device": "fan light"}
    assert not book.learn("turn the fan light on", "chu_lai", on)
    assert book.learn("turn the fan light on", "chu_lai", on)


def test_failures_seen_on_the_pc_are_not_learned() -> None:
    sc = _prov("shortcuts")
    assert not sc.result_ok("There's no device called fan_light in My Room.")


def test_a_call_that_only_read_the_status_is_not_learned_or_kept(tmp_path) -> None:
    sc = _prov("shortcuts")
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"version": 1, "shortcuts": {
        "check the light please now": {"tool": "chu_lai", "args": {"action": "status", "kind": "light"}},
        "for the light could you turn the brightness to 20": {
            "tool": "chu_lai", "args": {"action": "set brightness to 20%", "device": "light"}, "uses": 1}}}))
    book = sc.ShortcutBook(path)
    assert len(book) == 1                     # the status read was dropped on load
    assert not book.learn("what about the fan", "chu_lai", {"action": "read", "kind": "fan"})
    dim = {"action": "brightness 20%", "device": "light"}
    assert not book.learn("dim the light to 20", "chu_lai", dim)
    assert book.learn("dim the light to 20", "chu_lai", dim)


# ── a reply that makes no sound says why ───────────────────────────────────
class _Voice:
    """Speaks each sentence, or fails with what it is given."""
    caps: dict = {}

    def __init__(self, *turns):
        self.turns, self.said = list(turns), []

    async def speak(self, text, language="", **kw):
        self.said.append(text)
        turn = self.turns.pop(0) if self.turns else b"\x01\x00" * 2400
        if isinstance(turn, Exception):
            raise turn
        if turn:
            yield turn


def _reply(capsys, tts, llm=None) -> tuple[list[str], list[str]]:
    """The console's and the HUD's lines about sound, for one reply."""
    ep = _prov("engine_pipeline")
    logs: list[str] = []
    llm = llm or _LLM([[{"text": "Good evening, sir."}]])
    eng = ep.PipelineEngine(llm, stt=_STT("hello"), tts=tts, log=logs.append)
    capsys.readouterr()
    _run_turn(eng, ep, "")
    printed = [x for x in capsys.readouterr().out.splitlines() if "no sound" in x]
    return printed, [x for x in logs if "No sound" in x]


def test_a_voice_out_of_graphics_memory_is_named(capsys) -> None:
    printed, shown = _reply(capsys, _Voice(*[RuntimeError("CUDA out of memory. Tried to allocate 1 GiB")] * 9))
    assert len(printed) == 1 and len(shown) == 1
    assert printed[0].startswith("[Pipeline] no sound for this reply: the graphics card is full")
    assert shown[0].startswith("ERR: No sound for this reply: the graphics card is full")


def test_a_voice_that_returns_nothing_is_named(capsys) -> None:
    printed, _ = _reply(capsys, _Voice(b"", b""))
    assert printed == ["[Pipeline] no sound for this reply: the voice returned no sound"]


def test_a_reply_that_is_heard_says_nothing(capsys) -> None:
    assert _reply(capsys, _Voice()) == ([], [])


def test_a_failed_language_model_is_spoken(capsys) -> None:
    class Broken:
        caps: dict = {}

        async def stream(self, *a, **kw):
            raise RuntimeError("connection refused")
            yield

        chat = generate = stream

    voice = _Voice()
    _reply(capsys, voice, Broken())
    assert voice.said
