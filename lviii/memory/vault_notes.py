"""
memory/vault_notes.py — JARVIS's facts as notes the user can read and edit.

The facts live in <vault>/JARVIS, one note per subject, one line per fact:

    - Favorite browser: Dia
    - Allergic to nuts

The user owns these lines as much as JARVIS does. Changing one corrects JARVIS,
deleting one makes it forget, and adding one teaches it. Everything else in a
note (headings, paragraphs, indented lines, checkboxes) is left exactly as it is.

This module only finds the vault and turns text into facts and back. Deciding
which change is the newest belongs to memory_sync.py.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

FOLDER = "JARVIS"
RECORDS = ".sync"       # inside FOLDER; Obsidian does not show dot folders
PRIVATE = "Private"     # inside FOLDER; the user's, for models on their own computers only

NOTES = {
    "identity":      "About me",
    "preferences":   "Preferences",
    "relationships": "People",
    "projects":      "Projects",
    "wishes":        "Plans",
    "notes":         "Notes",
}

_INTRO = "> JARVIS remembers these. Change a line to correct it, or delete a line to make it forget."
_BULLET = re.compile(r"^([-*+][ \t]+)(\S.*?)[ \t]*$")
_CHECKBOX = re.compile(r"^\[.\](\s|$)")
_LABELLED = re.compile(r"^(.{1,200}?)(:[ \t]+|：[ \t]*)(\S.*)$")


# ── Finding the vault ─────────────────────────────────────────────────────────

def obsidian_configs() -> list[Path]:
    """Where Obsidian lists its vaults, on this system."""
    home = Path.home()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        return [(Path(base) if base else home / "AppData" / "Roaming") / "obsidian" / "obsidian.json"]
    if sys.platform == "darwin":
        return [home / "Library" / "Application Support" / "obsidian" / "obsidian.json"]
    conf = os.environ.get("XDG_CONFIG_HOME")
    return [(Path(conf) if conf else home / ".config") / "obsidian" / "obsidian.json",
            home / ".var" / "app" / "md.obsidian.Obsidian" / "config" / "obsidian" / "obsidian.json"]


def vaults(configs: list[Path] | None = None) -> list[Path]:
    """Obsidian's vaults on this computer: the open one first, then the newest."""
    for cfg in configs if configs is not None else obsidian_configs():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            found = [v for v in (data.get("vaults") or {}).values()
                      if isinstance(v, dict) and v.get("path")]
        except (OSError, ValueError, AttributeError):
            continue
        found.sort(key=lambda v: (bool(v.get("open")), v.get("ts", 0)), reverse=True)
        paths = [p for p in (Path(v["path"]).expanduser() for v in found) if p.is_dir()]
        if paths:
            return paths
    return []


def detect_vault(configs: list[Path] | None = None) -> Path | None:
    """The vault Obsidian has open, else the one it opened most recently."""
    return next(iter(vaults(configs)), None)


def memory_vault(found: list[Path]) -> Path | None:
    """The vault the memory belongs in: the one that already holds it, or the only
    one there is. With several to choose from the user has to say, or two
    computers could settle on different ones."""
    holding = [p for p in found if (p / FOLDER / RECORDS).is_dir()]
    if holding:
        return holding[0] if len(holding) == 1 else None
    return found[0] if len(found) == 1 else None


# ── Lines and facts ───────────────────────────────────────────────────────────

def slug(text: str) -> str:
    return re.sub(r"[\W_]+", "_", str(text or "").lower()).strip("_")


def _sentence_key(text: str) -> str:
    return "_".join(slug(text).split("_")[:6])


def flat_value(value) -> str:
    """A fact's value as it stands on one line."""
    if isinstance(value, dict):
        value = value.get("value", "")
    return re.sub(r"\s+", " ", str(value or "")).strip()


def is_fact(category: str, key: str, value) -> bool:
    return (category in NOTES and not key.startswith("#")
            and bool(slug(key)) and bool(flat_value(value)))


def line_for(key: str, value: str) -> str:
    if _sentence_key(value) == key and not _LABELLED.match(value):
        return f"- {value}"
    label = re.sub(r"_+", " ", key).strip()
    return f"- {label[:1].upper()}{label[1:]}: {value}"


def is_private(vault: Path, path: Path) -> bool:
    """Is it JARVIS/Private or something in it, however the path is spelled? No
    tool can tell yet which model asks, so for now nothing hands these out."""
    want = (FOLDER.casefold(), PRIVATE.casefold())
    for p in (vault / path, (vault / path).resolve()):
        # Anywhere in the path: one vault can hold another, or JARVIS can be chosen as the vault.
        parts = [x.casefold() for x in p.parts]
        if want in zip(parts, parts[1:], strict=False):
            return True
    return False


def _scan(text: str):
    """(line with its ending, marker, label with its colon, key, value) for every
    line. The last three are None for a line that is not a fact."""
    seen: dict[str, int] = {}
    lines = text.splitlines(keepends=True)
    front = bool(lines) and lines[0].strip() == "---" and any(x.strip() == "---" for x in lines[1:])
    fence = False
    for i, line in enumerate(lines):
        if front:
            front = i == 0 or line.strip() != "---"
            yield line, "", "", None, None
            continue
        if line.lstrip().startswith(("```", "~~~")):
            # One that is never closed is a slip, and must not hide every line below it.
            fence = not fence and any(x.lstrip().startswith(("```", "~~~")) for x in lines[i + 1:])
        m = None if fence else _BULLET.match(line.rstrip("\r\n"))
        if not m or _CHECKBOX.match(m[2]):
            yield line, "", "", None, None
            continue
        lab = _LABELLED.match(m[2])
        label, value = (lab[1] + lab[2], lab[3]) if lab else ("", m[2])
        key = slug(lab[1]) if lab else _sentence_key(value)
        if not key:
            yield line, "", "", None, None
            continue
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:                   # a second line with the same label is its own fact
            key = f"{key}_{seen[key]}"
        yield line, m[1], label, key, value


def parse(text: str) -> dict[str, str]:
    """{key: value} for the facts in a note."""
    return {key: flat_value(value) for _, _, _, key, value in _scan(text) if key}


def render(text: str | None, title: str, facts: dict[str, str], gone: set[str]) -> str:
    """The note with `facts` in it and the lines in `gone` taken out. A line that
    is already right is not touched, so every computer writes the same text."""
    if not (text or "").strip():
        text = f"# {title}\n\n{_INTRO}\n\n"
    eol = "\r\n" if "\r\n" in text else "\n"
    out: list[str] = []
    last, done = None, set()
    for line, marker, label, key, value in _scan(text):
        if key in gone:
            continue
        if key in facts:
            done.add(key)
            if flat_value(value) != facts[key]:
                ending = line[len(line.rstrip("\r\n")):]
                line = ((marker + label + facts[key]) if label else line_for(key, facts[key])) + ending
        out.append(line)
        if key:
            last = len(out)
    # A line that would not read back as the same fact would be added again at every
    # sync, so such a fact stays out of the note (JARVIS still remembers it).
    new = [line_for(k, v) + eol for k, v in facts.items()
           if k not in done and parse(line_for(k, v)) == {k: v}]
    if new:
        at = len(out) if last is None else last
        if at and not out[at - 1].endswith(("\n", "\r")):
            out[at - 1] += eol
        out[at:at] = new
    return "".join(out)
