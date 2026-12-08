"""Settings, kept in ``config/settings.json`` (never committed).

Writes are atomic (write to a temp file, then rename) and guarded by a lock, and a file
that can't be parsed is moved aside instead of being lost.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(os.environ.get("JARVIS_CONFIG_DIR", ROOT / "config"))
MEMORY_DIR = Path(os.environ.get("JARVIS_MEMORY_DIR", ROOT / "memory"))
PLUGINS_DIR = Path(os.environ.get("JARVIS_PLUGINS_DIR", ROOT / "plugins"))
HUD_DIST = ROOT / "hud" / "dist"

DEFAULTS: dict[str, Any] = {
    "assistant_name": "JARVIS",
    "user_name": "",
    # auto: Gemini Live when a key is set (here or in GEMINI_API_KEY), otherwise the demo.
    "engine": "auto",
    "voice_name": "Charon",
    "wake_word_enabled": True,
    "push_to_talk_enabled": False,
    "host": "127.0.0.1",
    "port": 7400,
    "hud": {"look": "reticle", "accent": "#ff3d6e", "sound": False, "cards_from": "edges"},
    "plugins_enabled": {},
    "plugin_config": {},
}


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or CONFIG_DIR / "settings.json"
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            data: dict[str, Any] = {}
            if self.path.exists():
                try:
                    data = json.loads(self.path.read_text("utf-8"))
                    if not isinstance(data, dict):
                        raise ValueError("settings must be a JSON object")
                except (ValueError, OSError):
                    broken = self.path.with_suffix(f".broken-{int(time.time())}.json")
                    try:
                        self.path.rename(broken)
                    except OSError:
                        pass
                    data = {}
            self._data = _merge(DEFAULTS, data)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def all(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data = _merge(self._data, patch)
            self._save()
            return self.all()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def public(self) -> dict[str, Any]:
        """What the HUD may see: no keys, PINs or secrets."""
        data = self.all()
        for k in list(data):
            if any(s in k for s in ("key", "secret", "token", "pin", "password", "hash")):
                data.pop(k)
        data.pop("plugin_config", None)
        return data


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = json.loads(json.dumps(base))
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out
