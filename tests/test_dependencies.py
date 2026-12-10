"""Every package the code imports is installed by requirements.txt, and every tool loads.

A fresh install once looked fine and still lacked half its tools, because the old code imports
most packages inside a ``try`` and quietly does less without them. These tests make a missing
package a failing test instead of a silent gap.
"""

from __future__ import annotations

import ast
import importlib
import re
import sys
from pathlib import Path

import pytest

from jarvis import compat
from jarvis.core import deps

ROOT = Path(__file__).resolve().parents[1]
SCANNED = [ROOT / "lviii", ROOT / "jarvis", ROOT / "plugins", ROOT / "main.py"]
LAZY = re.compile(r"""\b(?:LazyModule|installed)\(\s*["']([\w.]+)["']""")

# Modules that only the old Qt window, or engines nothing loads any more, use.
NOT_LOADED = ("core.qt", "core.avatar", "core.tts", "core.stt")


def _python_files() -> list[Path]:
    out: list[Path] = []
    for p in SCANNED:
        out += [p] if p.is_file() else [f for f in p.rglob("*.py") if "__pycache__" not in f.parts]
    return out


def _local_names() -> set[str]:
    """Top-level names that are this repo's own code (lviii/ is on sys.path when it runs)."""
    names: set[str] = set()
    for base in (ROOT, ROOT / "lviii"):
        names |= {p.stem if p.suffix == ".py" else p.name for p in base.iterdir()}
    for f in _python_files():  # sibling imports inside a folder
        names |= {p.stem for p in f.parent.glob("*.py")}
    return names


def _third_party_imports() -> dict[str, set[str]]:
    std = set(sys.stdlib_module_names) | {"__future__"}
    local = _local_names()
    found: dict[str, set[str]] = {}
    for f in _python_files():
        src = f.read_text(encoding="utf-8", errors="replace")
        names: list[str] = []
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.append(node.module)
        names += LAZY.findall(src)
        for name in names:
            top = name.split(".")[0]
            if top not in std and top not in local:
                found.setdefault(top, set()).add(str(f.relative_to(ROOT)))
    return found


def test_every_imported_package_is_declared() -> None:
    known = {d.module.split(".")[0] for d in deps.REQUIRED + deps.OPTIONAL} | set(deps.IGNORED)
    undeclared = {m: sorted(fs)[:3] for m, fs in _third_party_imports().items() if m not in known}
    assert not undeclared, (
        "These packages are imported but not in jarvis/core/deps.py (and so probably not in "
        f"requirements.txt): {undeclared}")


def _requirement_names(path: Path) -> set[str]:
    names: set[str] = set()
    for line in path.read_text("utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        names.add(re.split(r"[\s;<>=!~\[]", line, maxsplit=1)[0].lower().replace("_", "-"))
    return names


def test_requirements_txt_matches_the_dependency_list() -> None:
    in_file = _requirement_names(ROOT / "requirements.txt")
    listed = {d.package.lower().replace("_", "-") for d in deps.REQUIRED}
    assert in_file == listed, {"only in requirements.txt": in_file - listed,
                               "only in deps.py": listed - in_file}


def test_old_requirements_file_points_at_the_main_one() -> None:
    text = (ROOT / "lviii" / "requirements-lviii.txt").read_text("utf-8")
    assert "-r ../requirements.txt" in text


def test_every_required_package_is_installed_here() -> None:
    gone = deps.missing()
    assert not gone, "pip install -r requirements.txt is missing: " + ", ".join(d.package for d in gone)


def _lviii_modules() -> list[str]:
    out: list[str] = []
    for pkg in ("actions", "plugins", "core", "providers", "memory", "dashboard"):
        for f in sorted((ROOT / "lviii" / pkg).rglob("*.py")):
            rel = f.relative_to(ROOT / "lviii").with_suffix("")
            if "__pycache__" in rel.parts or rel.name.startswith("_") and rel.name != "__init__":
                continue
            name = ".".join(rel.parts[:-1] if rel.name == "__init__" else rel.parts)
            if not name.startswith(NOT_LOADED):
                out.append(name)
    return out


@pytest.mark.parametrize("module", _lviii_modules())
def test_every_lviii_module_imports(module: str) -> None:
    compat.activate()
    try:
        importlib.import_module(module)
    except OSError as e:  # a system library (PortAudio) missing on a headless test machine
        if "PortAudio" in str(e):
            pytest.skip(str(e))
        raise


def test_check_reports_missing_packages_with_the_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deps, "installed", lambda m: m not in {"mss", "pdfplumber"})
    monkeypatch.setattr(deps, "playwright_browser_missing", lambda: False)
    cards = deps.check()
    assert len(cards) == 1
    body = cards[0]["body"]
    assert "mss" in body and "pdfplumber" in body and "-m pip install mss pdfplumber" in body
    assert cards[0]["label"] == "MISSING PACKAGES · 2"


def test_check_is_quiet_when_everything_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deps, "installed", lambda m: True)
    monkeypatch.setattr(deps, "playwright_browser_missing", lambda: False)
    assert deps.check() == []


def test_platform_only_packages_are_only_checked_there() -> None:
    win_only = {d.package for d in deps.REQUIRED if d.platforms == (deps.WIN,)}
    assert "pywinauto" in win_only and "pycaw" in win_only
    assert all(not d.applies("darwin") for d in deps.REQUIRED if d.package in win_only)
    assert all(d.applies("win32") for d in deps.REQUIRED if not d.platforms)
