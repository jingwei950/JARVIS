"""Files the old app shipped beside its code, which the old code reads at run time."""

from __future__ import annotations

from jarvis import compat

compat.activate()


def test_plugin_sentences_resolve() -> None:
    from core.i18n import t

    # Without locales/en.json every plugin sentence came back as its bare key.
    assert t("confirm.call", to="Ana") == "Call Ana on WhatsApp"


def test_language_names_load() -> None:
    assert (compat.LVIII / "locales" / "names" / "language_names.json").stat().st_size > 1000


def test_phone_dashboard_pages_exist() -> None:
    static = compat.LVIII / "dashboard" / "static"
    for name in ("login.html", "app.html", "crypto-js.min.js"):
        assert (static / name).stat().st_size > 1000, name


def test_plugin_context_reaches_the_session_prompt() -> None:
    src = (compat.LVIII / "jarvis_live.py").read_text("utf-8")
    assert "self._plugin_registry.prompt_context()" in src
    assert '"silent": True' not in src
