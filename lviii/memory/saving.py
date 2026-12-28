"""
memory/saving.py — what the save_memory tool may keep, and how it is taken back.

WHY THIS IS CODE AND NOT ONLY WORDING
    The tool's description always said "not for one-time commands". Smaller local
    models save them anyway: "turn on the fan" became a memory about the fan. So
    what the user SAID is checked here too, whatever the model decided.

WHAT IS KEPT
    Lasting things: who the user is, people, preferences, projects, plans, and
    corrections they give. Never a device action, a one-off command, a search or a
    question, unless the user says it is meant to last ("remember ...", "I like the
    fan on low at night").
"""
from __future__ import annotations

import re
import threading

from memory.memory_manager import _empty_memory, forget, load_memory, update_memory
from memory.vault_notes import slug

CATEGORIES = tuple(_empty_memory())

_LASTING = re.compile(
    r"\b(remember|don'?t forget|keep in mind|note that|from now on|always|never|usually|normally|"
    r"every (day|night|morning|evening|week|time)|prefers?|preferred|i (really )?(like|love|hate|want it)|"
    r"favou?rite|by default|call me|my name|i'?m|i am|i mean|means?|refers? to|it'?s called|we call)\b"
    r"|记住|记得|别忘|以后|总是|每天|每次|每晚|喜欢|讨厌|最爱|叫我|我叫|我是|我的意思",
    re.IGNORECASE)

# "i want you to ..." is a request, so it is taken off before the first word is read.
_LEAD = re.compile(
    r"^(?:(?:hey|hi|ok|okay|yo|so|and|then|also|well|now|jarvis|javis|jervis|sir|please|just|"
    r"(?:can|could|would|will) you|i (?:want|need|would like) you to|i'?d like you to|"
    r"help me(?: to)?|let'?s|go ahead and)\b[\s,.!]*)+",
    re.IGNORECASE)
_COMMAND = re.compile(
    r"^(turn|switch|set|put|make|change|dim|brighten|raise|lower|increase|decrease|open|close|launch|start|"
    r"stop|pause|resume|play|skip|mute|unmute|search|find|look|google|show|list|read|tell|give|check|get|"
    r"send|message|email|write|draft|delete|move|copy|rename|download|take|dismiss|hide|zoom|scroll|click|type|"
    r"press|remind|wake|go to sleep|sleep|shut|restart|lock|undo|try|do it|run|book|order|buy|add|remove|"
    r"translate|summari[sz]e|explain|calculate|convert)\b"
    r"|^(请|帮我)?(打开|关掉|关上|关闭|开|关|调|播放|搜索|查|找|停|设置|显示)",
    re.IGNORECASE)
_QUESTION = re.compile(
    r"^(what|who|whom|whose|where|when|why|how|which|is|are|am|was|were|do|does|did|can|could|would|will|"
    r"should|has|have you|any)\b", re.IGNORECASE)
# Something about the user, in a sentence that also asks or orders.
_ABOUT_ME = re.compile(
    r"\bmy (?!(room|bedroom|house|home|computer|pc|laptop|screen|phone|notes?|vault|calendar|email|"
    r"fans?|lights?|lamps?|tv|volume)\b)\w+( \w+)? (is|are|was|will|has|likes?|loves?|works?|lives?)\b",
    re.IGNORECASE)

_DEVICE = re.compile(
    r"\b(lights?|lamps?|fans?|air ?con\w*|ac|tv|television|heater|plug|socket|curtains?|blinds?|"
    r"brightness|volume|speaker|widgets?|window|tab|timer|alarm)\b", re.IGNORECASE)
_STATE = re.compile(
    r"^(on|off|low|medium|high|open|closed|muted|\d+\s*%?|speed \d+)$"
    r"|\b(turned|switched|set|changed|is (currently |now )?(on|off)|dimmed|opened|closed|played|"
    r"asked|requested|wants? (it|the|to turn)|status|currently)\b", re.IGNORECASE)

_lock = threading.Lock()
_last: tuple[str, str, object] | None = None       # (category, key, what was there before)


def why_not(category: str, key: str, value: str, said: str = "") -> str:
    """Why this is not worth remembering, or "" when it is. `said` is the user's
    own sentence; blank when it is not known."""
    if category == "identity" and key == "language":
        return ""                                   # noticed by JARVIS itself, not said
    said = re.sub(r"\s+", " ", said or "").strip().replace("’", "'")
    text = f"{key.replace('_', ' ')} {value}"
    if said and not _LASTING.search(said) and not _ABOUT_ME.search(said):
        core = _LEAD.sub("", said)
        if _COMMAND.search(core):
            return "it was a one-off command"
        if said.endswith(("?", "？")) or _QUESTION.search(core):
            return "it was a question"
    if _DEVICE.search(text) and not _LASTING.search(said) and not _LASTING.search(text) and (
            _STATE.search(value.strip()) or _STATE.search(text)):
        return "it was something a device did"
    return ""


def save(args: dict, said: str = "", show=None) -> str:
    """The save_memory tool. `show` puts a small line on the screen."""
    global _last
    category = str(args.get("category") or "").strip().lower()
    if category not in CATEGORIES:
        category = "notes"
    key, value = slug(args.get("key"))[:60].strip("_"), str(args.get("value") or "").strip()

    if str(args.get("action") or "").strip().lower() == "forget":
        return _forget(category, key, show)
    if not key or not value:
        return "Nothing saved: key and value are both needed."
    reason = why_not(category, key, value, said)
    if reason:
        print(f"[Memory] not kept, {reason}: {category}/{key}")
        return f"Not kept, because {reason}. Don't mention it; just answer the user."
    with _lock:
        before = (load_memory().get(category) or {}).get(key)
        update_memory({category: {key: {"value": value}}})
        after = (load_memory().get(category) or {}).get(key)
        if after == before:
            return "ok"
        _last = (category, key, before)
    print(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
    if show and key != "language":
        show(f"Remembered: {_say(key, value)}")
    return "ok"


def _forget(category: str, key: str, show) -> str:
    """Forget the fact with this key, or with none, take back the last one saved."""
    global _last
    with _lock:
        if not key:
            if not _last:
                return "Nothing was saved recently. Ask the user which fact to forget."
            category, key, before = _last
            _last = None
            if before is not None:                  # it replaced something: put that back
                update_memory({category: {key: before}})
                if show:
                    show(f"Put back: {_say(key, before)}")
                return "Taken back; the earlier fact is remembered again."
        else:
            memory = load_memory()
            hits = [c for c in (category, *CATEGORIES) if key in (memory.get(c) or {})]
            if not hits:
                return ("No stored fact has that key. Call recall_memory to find it, then use "
                        "the key it gives.")
            category = hits[0]
            if _last and _last[:2] == (category, key):
                _last = None
        note = forget(key, category)
    if show and note.startswith("Forgotten"):
        show(f"Forgotten: {key.replace('_', ' ')}")
    return note


def _say(key: str, value) -> str:
    if isinstance(value, dict):
        value = value.get("value", "")
    label = key.replace("_", " ")
    return f"{label[:1].upper()}{label[1:]}: {value}"
