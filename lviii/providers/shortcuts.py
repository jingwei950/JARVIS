"""
Learned shortcuts: commands that worked once skip the language model next time.

WHY
    On a local model every turn pays for the model twice when it calls a tool:
    once to choose the call, once to phrase the answer. "Turn off the fan" took
    5-30 s on gemma4:12b, nearly all of it the model. The same words always mean
    the same call, so once a call has worked for a sentence, the next time that
    sentence is heard the call is made straight away and its result is spoken.

WHAT IS LEARNED, AND WHAT IS NOT
    Only tools in SHORTCUT_TOOLS, whose results are short sentences meant to be
    said (the home devices). Only when the model answered the sentence with ONE
    call in its first round, and the result was not a question or a failure.
    Matching is exact on the tidied sentence, never fuzzy: "turn on the fan" and
    "turn off the fan" differ by one word, and a near match must not flip one
    into the other.

WHERE
    memory/shortcuts.json, beside the rest of what this computer remembers.
    Deleting the file forgets every shortcut.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

SHORTCUT_TOOLS = frozenset({"chu_lai"})

# Said before or around a command and never part of it. Whisper also writes the
# wake word several ways ("Javis"), so those are stripped too.
_LEADING = ("hey", "hi", "ok", "okay", "yo", "jarvis", "javis", "jervis", "jarvas",
            "please", "can", "could", "would", "will", "you", "u", "kindly", "just")
_ANYWHERE = {"please", "sir", "jarvis", "javis"}
_TRAILING = ("for", "me", "please", "now", "thanks", "thank", "you", "jarvis", "javis")

# A result that asks something back or reports a failure is not a success.
_NOT_OK = re.compile(
    r"^(status=(failed|ask|error)|i don't|i do not|i couldn't|i could not|i can't|"
    r"i can only|the home service|that device isn't|what should|which |there's no|"
    r"there is no|no device|nothing |sorry)",
    re.IGNORECASE)


def tidy(text: str) -> str:
    """The command in a sentence: lower case, no punctuation, no wake word or
    politeness around it. "Hey Jarvis, can you turn off the fan for me?" and
    "turn off the fan" give the same thing."""
    words = re.sub(r"[^\w\s]", " ", str(text or "").lower()).split()
    while words and words[0] in _LEADING:
        words.pop(0)
    while words and words[-1] in _TRAILING:
        words.pop()
    return " ".join(w for w in words if w not in _ANYWHERE)


def result_ok(result: Any) -> bool:
    text = str(result or "").strip()
    if not text or text.endswith("?"):
        return False
    return not _NOT_OK.match(text)


_READS = {"read", "status", "get", "check", "query", "state", "list", "show"}
_WHERE = {"action", "room", "kind", "device"}


def _is_read(args: dict) -> bool:
    action = str((args or {}).get("action") or "").strip().lower()
    if action in _READS:
        return True
    return not action and not any(k not in _WHERE for k in (args or {}))


def _chu_lai_changes(args: dict) -> bool:
    """Would this call CHANGE something, read the way the tool itself reads it?
    gemma4 put 'set brightness to 20%' in `action`; before the tool understood
    that, the call only read the status, and must not have become a shortcut."""
    try:
        from plugins import chu_lai
    except Exception:
        return not _is_read(args)
    p = chu_lai.tidy(dict(args or {}))
    return chu_lai.action_of(p) == "change"


# tool -> does this call change something (only those are worth a shortcut)
_CHANGES = {"chu_lai": _chu_lai_changes}


def is_command(tool: str, args: dict) -> bool:
    check = _CHANGES.get(tool)
    return check(args) if check else not _is_read(args)


class ShortcutBook:
    def __init__(self, path: Path | None, tools: frozenset[str] = SHORTCUT_TOOLS):
        self.path = Path(path) if path else None
        self.tools = tools
        self._lock = threading.Lock()
        self._book: dict[str, dict[str, Any]] = {}
        self._load()

    # ── storage ──────────────────────────────────────────────────────────────
    def _load(self) -> None:
        if not self.path or not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            book = data.get("shortcuts") if isinstance(data, dict) else None
            if isinstance(book, dict):
                # Re-checked on every start, so a shortcut learned before the tool
                # understood its call (a status read) is dropped, not replayed.
                self._book = {k: v for k, v in book.items()
                              if isinstance(v, dict) and v.get("tool") in self.tools
                              and is_command(str(v["tool"]), dict(v.get("args") or {}))}
        except Exception:
            self._book = {}

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": 1, "shortcuts": self._book},
                                      ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    # ── use ──────────────────────────────────────────────────────────────────
    def can_learn(self, tool: str) -> bool:
        return tool in self.tools

    def match(self, text: str) -> tuple[str, dict] | None:
        key = tidy(text)
        with self._lock:
            hit = self._book.get(key) if key else None
            if not hit:
                return None
            hit["uses"] = int(hit.get("uses") or 0) + 1
            hit["last"] = time.strftime("%Y-%m-%d %H:%M")
            tool, args = str(hit["tool"]), dict(hit.get("args") or {})
            self._save()
        return tool, args

    def learn(self, text: str, tool: str, args: dict) -> bool:
        key = tidy(text)
        # One or two words ("fan", "lights off") are too little to be sure what
        # was meant: leave those to the model.
        if not key or len(key.split()) < 3 or tool not in self.tools:
            return False
        # Only commands. A status read answers "is the fan on?", and the same call
        # made for "turn the fan's light on" (a model that misread it) would
        # otherwise become a shortcut that never changes anything.
        if not is_command(tool, args):
            return False
        with self._lock:
            self._book[key] = {"tool": tool, "args": dict(args or {}), "uses": 0,
                               "learned": time.strftime("%Y-%m-%d %H:%M"),
                               "said": str(text).strip()}
            self._save()
        return True

    def forget(self, text: str) -> bool:
        key = tidy(text)
        with self._lock:
            gone = self._book.pop(key, None) is not None
            if gone:
                self._save()
        return gone

    def __len__(self) -> int:
        return len(self._book)
