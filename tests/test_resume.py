"""A resumption handle the server refuses is dropped, not replayed forever."""

from __future__ import annotations

import importlib

from jarvis import compat


def test_already_connected_drops_the_handle() -> None:
    compat.activate()
    live = importlib.import_module("core.gemini")
    seen = ("1008 None. BidiGenerateContent session is already connected to an existing client")
    assert live.handle_refused(seen)
    assert live.handle_refused("400 INVALID_ARGUMENT: session handle expired")
    assert not live.handle_refused("1011 internal error")
    assert not live.handle_refused("429 RESOURCE_EXHAUSTED")
