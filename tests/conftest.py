import os

import pytest

# Before anything imports the memory modules: a test run in a fresh checkout once joined the user's
# real synced memory with an empty one of its own. Tests that need syncing switch it on in a temp folder.
os.environ["JARVIS_MEMORY_SYNC"] = "off"


@pytest.fixture(autouse=True)
def _no_real_key(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Tests never reach Gemini or write to the real memory folder."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("jarvis.engine.gemini_live.MEMORY_DIR", tmp_path / "memory", raising=False)


@pytest.fixture(autouse=True)
def _no_real_legacy_keys(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Never read the real config/api_keys.json."""
    monkeypatch.setattr("jarvis.compat.api_keys_file", lambda: tmp_path / "no-api-keys.json")
