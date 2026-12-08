"""Runs JARVIS-LVIII's own code inside the new app, unchanged.

``lviii/`` holds the old actions, plugins, routines, memory and helpers exactly as they
were (only their data folder now points at this repo's root, so ``config/api_keys.json``
and ``memory/`` are shared). This package is the glue: it puts ``lviii/`` on the import
path and gives the old code the ``player`` object it expects, backed by the new HUD.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

from jarvis.core.config import ROOT

LVIII = ROOT / "lviii"
log = logging.getLogger("jarvis.lviii")


def activate() -> bool:
    """Make ``import core``, ``import actions``, ``import memory`` reach the old code."""
    if not LVIII.is_dir():
        return False
    path = str(LVIII)
    if path not in sys.path:
        sys.path.insert(0, path)
    # The old code was written for google-genai 2.x, whose default API was v1beta.
    os.environ.setdefault("GOOGLE_GENAI_API_VERSION", "beta")
    # The old app trusted certifi's roots as well as the system's for every urllib call (its
    # window did this at startup). Without it, python.org's Python on macOS has no roots and
    # the weather and news fetches fail with CERTIFICATE_VERIFY_FAILED.
    try:
        from core import tls

        tls.install()
    except Exception as exc:  # noqa: BLE001
        log.warning("could not add certifi's roots: %s", exc)
    # The old code reports with print(); flush each line so a log file shows it live.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(line_buffering=True)  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    return True


def api_keys_file() -> Path:
    return ROOT / "config" / "api_keys.json"


def legacy_setting(key: str, default: Any = None) -> Any:
    """A value from the old config/api_keys.json, if there is one."""
    import json

    try:
        return json.loads(api_keys_file().read_text("utf-8")).get(key, default)
    except (OSError, ValueError, AttributeError):
        return default


def json_schema(schema: Any) -> Any:
    """Gemini's upper-case schema ("OBJECT", "STRING") as JSON Schema (lower case)."""
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k == "type" and isinstance(v, str):
                out[k] = v.lower()
            else:
                out[k] = json_schema(v)
        return out
    if isinstance(schema, list):
        return [json_schema(v) for v in schema]
    return schema


class Player:
    """What the old code calls ``player`` (the Qt window), backed by the HUD and the voice."""

    def __init__(self, assistant: Any) -> None:
        self._a = assistant
        self._video: dict[str, Any] = {"playing": False}

    # Logging and speech.
    def write_log(self, text: Any, *args: Any, **kwargs: Any) -> None:
        text = str(text)
        log.info("%s", text)
        self._a.bus.emit("log", {"text": text})

    def request_say(self, text: Any, *args: Any, **kwargs: Any) -> None:
        self._a.say(str(text))

    # Video (the old app played videos in an overlay; the HUD shows them as media).
    def show_video(self, source: Any = None, *args: Any, **kwargs: Any) -> None:
        self._video = {"playing": True, "source": str(source or ""), "muted": False}
        self._a.bus.emit("hud.media", {"kind": "video", "src": str(source or ""), **kwargs})

    def video_is_playing(self) -> bool:
        return bool(self._video.get("playing"))

    def video_state(self) -> dict[str, Any]:
        return dict(self._video)

    def stop_video(self, *args: Any, **kwargs: Any) -> None:
        self._video["playing"] = False
        self._a.bus.emit("hud.media", {"kind": "video", "action": "stop"})

    def pause_video(self, *args: Any, **kwargs: Any) -> None:
        self._video["playing"] = False
        self._a.bus.emit("hud.media", {"kind": "video", "action": "pause"})

    def seek_video(self, seconds: Any = 0, *args: Any, **kwargs: Any) -> None:
        self._a.bus.emit("hud.media", {"kind": "video", "action": "seek", "to": seconds})

    def set_video_muted(self, muted: bool = True, *args: Any, **kwargs: Any) -> None:
        self._video["muted"] = bool(muted)
        self._a.bus.emit("hud.media", {"kind": "video", "action": "mute", "muted": bool(muted)})

    def show_quiz(self, *args: Any, **kwargs: Any) -> None:
        self._a.bus.emit("hud.report", {"kind": "quiz", "args": [str(a) for a in args], **kwargs})

    def __getattr__(self, name: str) -> Any:
        # Anything else the old window did: accept the call so an action never crashes on it.
        def noop(*args: Any, **kwargs: Any) -> None:
            log.debug("player.%s called (no HUD equivalent yet)", name)

        return noop
