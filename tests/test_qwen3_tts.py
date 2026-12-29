"""The Qwen3-TTS voice provider, with a fake model standing in for the GPU."""

from __future__ import annotations

import asyncio
import sys
import time
import types

import numpy as np
import pytest

from jarvis import compat


class FakeModel:
    calls: list[tuple] = []
    loaded: list[str] = []

    def __init__(self, name: str) -> None:
        self.name = name

    @classmethod
    def from_pretrained(cls, name: str) -> FakeModel:
        cls.loaded.append(name)
        return cls(name)

    def warmup(self) -> None:
        pass

    def generate_voice_design(self, text, instruct, language):
        FakeModel.calls.append(("design", text, instruct, language))
        return [np.zeros(2400, dtype=np.float32)], 24000

    def _chunks(self, n: int = 5):
        for _ in range(n):
            FakeModel.calls.append(("chunk",))
            time.sleep(0.02)
            yield np.full(1200, 0.1, dtype=np.float32), 24000, {}

    def generate_voice_clone_streaming(self, text, language, ref_audio, ref_text, chunk_size):
        FakeModel.calls.append(("clone", text, language, ref_audio, ref_text, chunk_size))
        return self._chunks()

    def generate_voice_design_streaming(self, text, instruct, language, chunk_size):
        FakeModel.calls.append(("design_stream", text, language))
        return self._chunks()


@pytest.fixture
def qwen(monkeypatch: pytest.MonkeyPatch, tmp_path):
    compat.activate()
    fake = types.ModuleType("faster_qwen3_tts")
    fake.FasterQwen3TTS = FakeModel
    monkeypatch.setitem(sys.modules, "faster_qwen3_tts", fake)
    FakeModel.calls, FakeModel.loaded = [], []
    from providers import tts_qwen3

    monkeypatch.setattr(tts_qwen3, "_voice_dir", lambda: tmp_path)
    tts_qwen3._models.clear()
    yield tts_qwen3
    tts_qwen3._models.clear()


async def _collect(tts, text: str, language: str = "", stop_after: int | None = None) -> list[bytes]:
    out = []
    gen = tts.speak(text, language=language)
    try:
        async for pcm in gen:
            out.append(pcm)
            if stop_after is not None and len(out) >= stop_after:
                break
    finally:
        await gen.aclose()
    return out


def test_whisper_codes_map_to_qwen_language_names(qwen) -> None:
    assert qwen.language_name("en") == "English"
    assert qwen.language_name("zh-CN") == "Chinese"
    assert qwen.language_name("zh_TW") == "Chinese"
    assert qwen.language_name("tr") == "Auto"
    assert qwen.language_name("") == "Auto"


def test_voice_is_designed_once_then_cloned_for_every_sentence(qwen) -> None:
    tts = qwen.Qwen3TTS({})
    pcm = asyncio.run(_collect(tts, "Good evening. 晚上好。", language="zh"))

    designs = [c for c in FakeModel.calls if c[0] == "design"]
    clones = [c for c in FakeModel.calls if c[0] == "clone"]
    assert len(designs) == 1 and designs[0][2] == qwen.BUTLER
    assert len(clones) == 2  # one per sentence
    ref = qwen.reference_path(qwen.BUTLER)
    assert ref.exists()
    assert all(c[2] == "Chinese" and c[3] == str(ref) and c[4] == qwen.REF_LINE for c in clones)
    # The design model is dropped after recording, so only the Base model stays on the GPU.
    assert list(qwen._models) == [qwen.BASE_MODELS[0]]
    # 24 kHz 16-bit mono: 2 sentences x 5 chunks x 1200 samples x 2 bytes.
    assert sum(len(p) for p in pcm) == 2 * 5 * 1200 * 2


def test_saved_reference_is_reused(qwen) -> None:
    asyncio.run(_collect(qwen.Qwen3TTS({}), "One."))
    FakeModel.calls.clear()
    asyncio.run(_collect(qwen.Qwen3TTS({}), "Two."))
    assert not [c for c in FakeModel.calls if c[0] == "design"]


def test_new_description_designs_a_new_voice(qwen) -> None:
    asyncio.run(_collect(qwen.Qwen3TTS({"voice": "A cheerful robot."}), "Hi."))
    designs = [c for c in FakeModel.calls if c[0] == "design"]
    assert designs and designs[0][2] == "A cheerful robot."
    assert qwen.reference_path("A cheerful robot.") != qwen.reference_path(qwen.BUTLER)


def test_interrupting_stops_generation(qwen) -> None:
    tts = qwen.Qwen3TTS({})
    asyncio.run(_collect(tts, "A long sentence that nobody will hear the end of.", stop_after=1))
    qwen._EXEC.submit(lambda: None).result()  # let the worker notice the stop
    assert len([c for c in FakeModel.calls if c[0] == "chunk"]) < 5


def test_design_only_mode_skips_the_reference(qwen) -> None:
    asyncio.run(_collect(qwen.Qwen3TTS({"consistent": "0"}), "Hello.", language="en"))
    kinds = [c[0] for c in FakeModel.calls if c[0] != "chunk"]
    assert kinds == ["design_stream"]


def test_model_errors_reach_the_pipeline(qwen, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a, **k):
        raise RuntimeError("CUDA out of memory")

    monkeypatch.setattr(FakeModel, "generate_voice_clone_streaming", boom)
    with pytest.raises(RuntimeError, match="out of memory"):
        asyncio.run(_collect(qwen.Qwen3TTS({}), "Hello."))


def test_pipeline_hands_it_the_heard_language_and_registry_lists_it(qwen) -> None:
    from providers import registry
    from providers.engine_pipeline import _accepts_language

    assert _accepts_language(qwen.Qwen3TTS({}))
    assert "qwen3_tts" in {d["id"] for d in registry.discover("tts")}


def test_transformers_versions_that_break_qwen_are_named_with_the_fix(qwen) -> None:
    assert qwen.transformers_problem("5.16.1") == ""
    assert qwen.transformers_problem("5.15.1") == ""
    assert qwen.transformers_problem("5.17.0")  # rope_theta clash
    assert qwen.transformers_problem("5.20.2")
    problem = qwen.transformers_problem("5.27.0")
    assert "5.27.0" in problem and qwen.TRANSFORMERS_PIN in problem
    assert qwen.transformers_problem("6.0.0")
    assert qwen.transformers_problem("dev") == ""


def test_a_broken_transformers_stops_before_loading(qwen, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.metadata as md

    monkeypatch.setattr(md, "version", lambda name: "5.27.0")
    with pytest.raises(RuntimeError, match="pip install"):
        asyncio.run(_collect(qwen.Qwen3TTS({}), "Hello."))
    assert not FakeModel.loaded


def test_the_voice_in_use_keeps_only_its_own_model(qwen) -> None:
    """Another model, from an earlier choice, held its memory until JARVIS closed."""
    small, big = qwen.BASE_MODELS[1], qwen.BASE_MODELS[0]
    for cfg, left in (({"model": big}, big), ({"model": small}, small), ({"consistent": ""}, qwen.DESIGN_MODEL)):
        asyncio.run(qwen.Qwen3TTS(cfg).warmup())
        assert list(qwen._models) == [left]


def test_the_voice_gives_back_unused_memory_once_after_its_warm_up(qwen, monkeypatch, capsys) -> None:
    done, held = [], [6 * 10**9]
    gpu = types.SimpleNamespace(empty_cache=lambda: (done.append("clean"), held.__setitem__(0, 4 * 10**9)),
                                memory_allocated=lambda: 4 * 10**9, memory_reserved=lambda: held[0])
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=gpu))
    monkeypatch.setattr(FakeModel, "warmup", lambda self: done.append("warm"))
    tts = qwen.Qwen3TTS({})
    qwen.reference_path(tts.description).write_bytes(b"RIFF")      # the voice was designed on an earlier day
    asyncio.run(tts.warmup())
    assert done == ["warm", "clean"]
    lines = [x for x in capsys.readouterr().out.splitlines() if x.startswith("[Engines] voice")]
    assert "before clean-up" in lines[0] and "6.0 GB held" in lines[0]
    assert "ready" in lines[1] and "4.0 GB held" in lines[1] and len(lines) == 2

    asyncio.run(_collect(tts, "Hello there. How are you?"))
    asyncio.run(tts.warmup())                                      # a reconnect
    assert done == ["warm", "clean"]


# --- the graphics card is nearly full ----------------------------------------------------------------


def _card(monkeypatch, idle: int, peak: int) -> list[str]:
    cleaned: list[str] = []
    gpu = types.SimpleNamespace(empty_cache=lambda: cleaned.append("clean"), memory_allocated=lambda: idle,
                                memory_reserved=lambda: idle, reset_peak_memory_stats=lambda: None,
                                max_memory_reserved=lambda: peak)
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=gpu))
    return cleaned


def test_warming_up_measures_what_speaking_takes(qwen, monkeypatch, capsys) -> None:
    from jarvis.engines import route

    monkeypatch.setattr(route, "voice_needs", {})
    _card(monkeypatch, 4 * 10**9, 5_500_000_000)
    tts = qwen.Qwen3TTS({})
    asyncio.run(tts.warmup())
    assert route.voice_needs == {"qwen3_tts": 1_500_000_000}
    assert "speaking takes 1.5 GB more" in capsys.readouterr().out
    said = [c for c in FakeModel.calls if c[0] == "clone"]
    assert [c[1] for c in said] == [qwen.REHEARSAL]
    asyncio.run(tts.warmup())                       # a reconnect says nothing again
    assert len([c for c in FakeModel.calls if c[0] == "clone"]) == 1


def test_a_failed_rehearsal_measures_nothing(qwen, monkeypatch) -> None:
    from jarvis.engines import route

    monkeypatch.setattr(route, "voice_needs", {})
    _card(monkeypatch, 4 * 10**9, 4 * 10**9)

    def boom(*a, **k):
        raise RuntimeError("CUDA out of memory")

    monkeypatch.setattr(FakeModel, "generate_voice_clone_streaming", boom)
    asyncio.run(qwen.Qwen3TTS({}).warmup())
    assert route.voice_needs == {}


def _full_card(monkeypatch, failures: int, after: int = 0) -> list[str]:
    """A model that runs out of memory this many times, after so many chunks."""
    tries: list[str] = []

    def speak(self, text, **k):
        tries.append(text)
        if after:
            yield from self._chunks(after)
        if len(tries) <= failures:
            raise RuntimeError("CUDA out of memory. Tried to allocate 256 MiB")
        yield from self._chunks(2)

    monkeypatch.setattr(FakeModel, "generate_voice_clone_streaming", speak)
    return tries


def test_a_full_card_is_cleaned_and_the_sentence_tried_once_more(qwen, monkeypatch) -> None:
    cleaned, tries = _card(monkeypatch, 0, 0), _full_card(monkeypatch, 1)
    tts = qwen.Qwen3TTS({})
    qwen.reference_path(tts.description).write_bytes(b"RIFF")
    assert sum(map(len, asyncio.run(_collect(tts, "Hello.")))) == 2 * 1200 * 2
    assert tries == ["Hello."] * 2 and cleaned == ["clean"]


def test_a_card_that_stays_full_is_tried_only_twice(qwen, monkeypatch) -> None:
    _card(monkeypatch, 0, 0)
    tries = _full_card(monkeypatch, 9)
    with pytest.raises(RuntimeError, match="out of memory"):
        asyncio.run(_collect(qwen.Qwen3TTS({}), "Hello."))
    assert len(tries) == 2


def test_a_sentence_already_half_heard_is_not_repeated(qwen, monkeypatch) -> None:
    _card(monkeypatch, 0, 0)
    tries = _full_card(monkeypatch, 1, after=2)
    with pytest.raises(RuntimeError, match="out of memory"):
        asyncio.run(_collect(qwen.Qwen3TTS({}), "Hello."))
    assert len(tries) == 1


def test_the_lighter_model_speaks_with_the_same_recording(qwen) -> None:
    big, small = qwen.BASE_MODELS
    asyncio.run(qwen.Qwen3TTS({"model": big}).warmup())
    FakeModel.calls.clear()
    FakeModel.loaded.clear()
    tts = qwen.Qwen3TTS({"model": small})
    asyncio.run(tts.warmup())
    asyncio.run(_collect(tts, "Hello."))
    assert FakeModel.loaded == [small] and list(qwen._models) == [small]       # no VoiceDesign, no 1.7B
    clones = [c for c in FakeModel.calls if c[0] == "clone"]
    assert clones and {c[3] for c in clones} == {str(qwen.reference_path(qwen.BUTLER))}


def test_both_sizes_are_offered_in_plain_words_and_the_big_one_is_the_default(qwen) -> None:
    from providers import registry

    decl = next(d for d in registry.discover("tts") if d["id"] == "qwen3_tts")
    model = next(f for f in decl["needs"] if f.key == "model")
    assert dict(zip(model.labels, model.choices, strict=True)) == {
        "1.7B, best voice": "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "0.6B, lighter": "Qwen/Qwen3-TTS-12Hz-0.6B-Base"}
    assert model.default == model.choices[0]
