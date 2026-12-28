"""The short list of command words that Whisper gets, and that hearing never fails because of it."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from test_local_engines import providers  # noqa: F401  - fixture

PCM = b"\x01\x00" * 16000


def ears(language: str, refuses: Exception | None = None) -> tuple[Any, list[dict[str, Any]]]:
    from providers.stt_whisper import WhisperSTT

    asked: list[dict[str, Any]] = []

    class Model:
        def transcribe(self, samples: Any, **kw: Any) -> Any:
            asked.append(kw)

            def segments() -> Any:
                if refuses and "hotwords" in kw:
                    raise refuses
                yield SimpleNamespace(text=" Dismiss the widget.")

            return segments(), SimpleNamespace(language=language or "en", language_probability=1.0)

    stt = WhisperSTT({"language": language})
    stt._model = Model()
    return stt, asked


def hear(stt: Any) -> str:
    return asyncio.run(stt.transcribe(PCM))


@pytest.mark.parametrize("language", ["en", "EN"])
def test_english_gets_the_command_words(providers, language) -> None:  # noqa: F811
    stt, asked = ears(language)
    assert hear(stt) == "Dismiss the widget."
    assert "dismiss" in asked[0]["hotwords"] and "initial_prompt" not in asked[0] and asked[0]["beam_size"] == 1


@pytest.mark.parametrize("language", ["", "zh", "ms"])
def test_no_other_language_gets_them(providers, language) -> None:  # noqa: F811
    stt, asked = ears(language)
    hear(stt)
    assert len(asked) == 1 and "hotwords" not in asked[0]


@pytest.mark.parametrize("refuses", [TypeError("unexpected keyword argument 'hotwords'"), RuntimeError("too long")])
def test_a_refused_list_never_stops_hearing(providers, capsys, refuses) -> None:  # noqa: F811
    stt, asked = ears("en", refuses)
    assert hear(stt) == hear(stt) == "Dismiss the widget."
    assert ["hotwords" in kw for kw in asked] == [True, False, False]
    assert capsys.readouterr().out.count("[STT] the list of command words can't be used") == 1
