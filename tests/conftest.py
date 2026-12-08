import pytest


@pytest.fixture(autouse=True)
def _no_real_key(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Tests never reach Gemini or write to the real memory folder."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("jarvis.engine.gemini_live.MEMORY_DIR", tmp_path / "memory", raising=False)
