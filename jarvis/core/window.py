"""The native HUD window (pywebview), when there is one: file dialogs and dropped files.

A browser can't tell a page where a file lives on disk, so choosing a file or folder for JARVIS
to work on goes through the window: its own Open dialog, or a file dropped onto it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger("jarvis.window")

WINDOW: Any = None
on_file: Callable[[str], None] | None = None  # set by the engine: a path was chosen or dropped


def attach(window: Any) -> None:
    """Remember the window and listen for files dropped on it."""
    global WINDOW
    WINDOW = window

    def bind() -> None:
        try:
            from webview.dom import DOMEventHandler  # type: ignore[import-not-found]

            def dropped(event: dict[str, Any]) -> None:
                files = (event.get("dataTransfer") or {}).get("files") or []
                path = next((f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")), None)
                if path and on_file:
                    on_file(str(path))

            doc = window.dom.document
            doc.events.dragover += DOMEventHandler(lambda e: None, True, True)
            doc.events.drop += DOMEventHandler(dropped, True, True)
        except Exception as e:  # noqa: BLE001 — dropping is a nicety; the dialog still works
            log.info("file drop unavailable: %s", e)

    try:
        window.events.loaded += bind
    except Exception as e:  # noqa: BLE001
        log.info("window events unavailable: %s", e)


def pick(folder: bool = False) -> str | None:
    """Show the window's Open dialog. None when cancelled or when there is no window."""
    if WINDOW is None:
        return None
    import webview  # type: ignore[import-not-found]

    kind = getattr(webview, "FileDialog", None)
    if kind is not None:
        mode = kind.FOLDER if folder else kind.OPEN
    else:
        mode = webview.FOLDER_DIALOG if folder else webview.OPEN_DIALOG
    try:
        got = WINDOW.create_file_dialog(mode, allow_multiple=False)
    except Exception as e:  # noqa: BLE001
        log.info("file dialog failed: %s", e)
        return None
    if not got:
        return None
    return str(got[0] if isinstance(got, (list, tuple)) else got)


def toggle_fullscreen() -> bool:
    """Full screen on or off. False when there is no window to change."""
    if WINDOW is None:
        return False
    try:
        WINDOW.toggle_fullscreen()
        return True
    except Exception as e:  # noqa: BLE001
        log.info("fullscreen failed: %s", e)
        return False


_maximised = False


def toggle_maximise() -> bool | None:
    """Maximise the window, or put it back. The new state, or None when there is no window."""
    global _maximised
    if WINDOW is None:
        return None
    try:
        if _maximised:
            WINDOW.restore()
        else:
            WINDOW.maximize()
        _maximised = not _maximised
    except Exception as e:  # noqa: BLE001 — older pywebview: fall back to full screen
        log.info("maximise failed (%s); using full screen", e)
        WINDOW.toggle_fullscreen()
        _maximised = not _maximised
    return _maximised
