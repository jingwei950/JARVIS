"""
memory/memory_sync.py — one memory on every computer, through a synced folder.

HOW IT WORKS
    Point every machine at the same folder that a sync tool keeps identical —
    Syncthing, Dropbox, Google Drive, iCloud Drive. Each machine writes ONE file
    there, named after itself (MacBook-Air.json), and only ever reads the
    others'. Two machines never write the same file, so the sync tool never has
    a conflict to resolve and never leaves a "conflict copy" behind.

    Each file records every fact this machine knows, with the time it last
    changed, and a tombstone for every fact that was forgotten:

        {"machine": "MacBook-Air", "entries": {
            "preferences/coffee": {"ts": 1765000000.0, "data": {"value": ...}},
            "notes/old_wifi":     {"ts": 1765000100.0, "deleted": true}}}

    Merging is fact by fact: for each fact the newest change, from whichever
    machine, wins. A tombstone is a change too, so a fact forgotten on one
    machine is not brought back by another that still had it.

    memory/long_term.json is this machine's working copy, which every other
    module reads and writes. sync() runs whenever memory is loaded or saved. It
    notices what changed in the working copy since the last sync (even changes
    made by code that writes the file directly), stamps those, takes in newer
    changes from the other machines and rewrites the working copy only if
    something arrived.

IN THE OBSIDIAN VAULT
    With a vault on this machine, the files above live in <vault>/JARVIS/.sync
    and the facts are also written as notes in <vault>/JARVIS, which the user
    can edit (memory/vault_notes.py). A note is compared with what this machine
    last saw in it, so only a line the user really changed or removed counts.
    The older synced folder is read once, when a machine first joins the vault,
    and is never written again: it stays as the backup.

WHAT COUNTS AS FORGETTING
    Only being told: forget() (the FORGET button, "forget that"), a line the user
    removed from a note, or the same on another computer. A fact that is merely
    missing from long_term.json was lost, and is put back. That is what a second
    copy of JARVIS with an empty memory (a test run, a fresh checkout) looks like.

    memory/sync_state.json, beside the working copy, holds what was in it at the
    last sync, so a change made here can be told from a copy that fell behind.
    Whatever a sync changes or removes without JARVIS being told here (an edit in
    a note, another computer) is first written to memory/changed_elsewhere.json,
    with the old value, for KEEP_DAYS. When a sync takes facts out of a working
    copy that never synced before, or more than MAX_AT_ONCE out of any, the whole
    file is kept too, as long_term.before-<time>.json.

TWO COMPUTERS WRITING THE SAME NOTE
    When both learn something before the sync tool has exchanged files, it keeps
    one note and turns the other into a conflict copy, on the computer that lost.
    The note then lacks lines this computer wrote, which the user never removed.
    So each computer lists the notes it wrote (hash and time) beside its records:
    a note that is exactly as some computer wrote it holds no edits. The list can
    arrive after the note, so a line that is still in the conflict copy was not
    removed either, and an earlier value there is not a correction.

    Clocks: "newest" is each machine's own clock. Computers that sync time over
    the network are within a second of each other, which is plenty for facts
    a person says out loud.

WHERE THE FOLDER IS (without a vault)
    The setting memory_sync_dir (config_manager.get_memory_sync_dir). Blank
    means find it: first the folder Syncthing on this machine shares under the
    ID "jarvis-memory", wherever it was accepted (Syncthing puts an accepted
    folder in the home folder under its label, e.g. "JARVIS memory" in your user folder on Windows);
    then ~/Sync/JARVIS-memory, ~/JARVIS memory or ~/JARVIS-memory if one exists.
    Otherwise this machine does not sync. Set it by hand from a terminal:

        python -m memory.memory_sync --dir ~/Sync/JARVIS-memory
        python -m memory.memory_sync --status
        python -m memory.memory_sync --off

    JARVIS_MEMORY_SYNC=off in the environment switches all of this off, vault
    included. Tests and trial runs must set it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path

from memory import vault_notes as notes

DEFAULT_DIR = Path.home() / "Sync" / "JARVIS-memory"
SYNCTHING_FOLDER_ID = "jarvis-memory"
_FALLBACK_DIRS = (DEFAULT_DIR, Path.home() / "JARVIS memory", Path.home() / "JARVIS-memory")
TOMBSTONE_DAYS = 180          # a forgotten fact's tombstone outlives any offline laptop
_LIST_PREFIX = "#"            # entry key for an item of a list category: "sessions/#<hash>"
KEEP_DAYS = 90
WROTE_KEPT = 20               # how many of its own notes a computer lists, per note
_BROUGHT = 1e-6               # times this, a date before the vault is older than any date in it
MAX_AT_ONCE = 3               # more facts than this going at once needs a second look
STATE_NAME = "sync_state.json"
OVERRULED_NAME = "changed_elsewhere.json"
_WHOLE = "*"                  # entry key for a category that is neither dict nor list

_lock = threading.RLock()
_notice = ""                     # what the user should know about the last sync, for the HUD
_last_sig: tuple | None = None   # file stamps at the last sync, to skip work when nothing moved
_found: tuple[float, Path | None] = (0.0, None)   # (when looked up, folder) for the blank setting
_FOUND_TTL = 60.0


# ── Settings ──────────────────────────────────────────────────────────────────

def _syncthing_configs() -> list[Path]:
    """Where Syncthing keeps config.xml on each system, newest layout first."""
    home = Path.home()
    out = []
    if sys.platform == "win32":
        for var in ("LOCALAPPDATA", "APPDATA"):
            base = os.environ.get(var)
            if base:
                out.append(Path(base) / "Syncthing" / "config.xml")
                # SyncTrayzor runs its own copy of Syncthing with its own home.
                out.append(Path(base) / "SyncTrayzor" / "syncthing" / "config.xml")
    elif sys.platform == "darwin":
        out.append(home / "Library" / "Application Support" / "Syncthing" / "config.xml")
    else:
        state = os.environ.get("XDG_STATE_HOME") or str(home / ".local" / "state")
        conf = os.environ.get("XDG_CONFIG_HOME") or str(home / ".config")
        out += [Path(state) / "syncthing" / "config.xml", Path(conf) / "syncthing" / "config.xml"]
    return out


def syncthing_folder(folder_id: str = SYNCTHING_FOLDER_ID) -> Path | None:
    """The path this machine's Syncthing shares `folder_id` at, read from its
    config.xml, or None. Reading the file needs no API key and works whether or
    not Syncthing is running."""
    import xml.etree.ElementTree as ET
    for cfg in _syncthing_configs():
        try:
            root = ET.parse(cfg).getroot()
        except (OSError, ET.ParseError):
            continue
        for folder in root.iter("folder"):
            if folder.get("id") == folder_id and folder.get("path"):
                return Path(os.path.expanduser(folder.get("path"))).resolve()
    return None


def _find_dir() -> Path | None:
    global _found
    when, path = _found
    if time.monotonic() - when < _FOUND_TTL and when:
        return path
    path = syncthing_folder()
    if path is None or not path.is_dir():
        path = next((p for p in _FALLBACK_DIRS if p.is_dir()), None)
    _found = (time.monotonic(), path)
    return path


def switched_off() -> bool:
    if os.environ.get("JARVIS_MEMORY_SYNC", "").strip().lower() == "off":
        return True
    try:
        from memory.config_manager import get_memory_sync_dir
        return get_memory_sync_dir() == "off"
    except Exception:
        return False


def vault_dir() -> tuple[Path | None, bool]:
    """(the user's vault, whether one was chosen). The vault is remembered once
    found, so opening another vault in Obsidian does not move the memory; a
    chosen vault that is missing gives (None, True)."""
    if switched_off():
        return None, False
    try:
        from memory.config_manager import (
            get_memory_vault_dir, get_plugin_setting, save_memory_vault_dir)
        chosen = str(get_plugin_setting("obsidian_vault", "vault_path", "") or "").strip()
        chosen = chosen or get_memory_vault_dir()
    except Exception:
        return None, False
    if chosen:
        path = Path(chosen).expanduser()
        return (path if path.is_dir() else None), True
    path = notes.memory_vault(notes.vaults())
    if path is not None:
        save_memory_vault_dir(str(path))
    return path, path is not None


def where() -> dict[str, str]:
    """Where the facts are kept, for the HUD and the console."""
    vault, chosen = vault_dir()
    if vault is not None:
        return {"kind": "vault", "path": str(vault / notes.FOLDER), "note": _notice}
    if switched_off():
        return {"kind": "local", "path": "", "note": ""}
    folder, several = None, 0
    if chosen:
        note = ("Your Obsidian vault can't be found, so JARVIS is using the memory on this computer. "
                "It goes into the vault when the vault is back.")
    else:
        folder, several = sync_dir(), len(notes.vaults())
        note = (f"You have {several} Obsidian vaults, so JARVIS is still using its old memory. Put the folder of "
                "the one to use in the Obsidian plugin's settings, the same vault on every computer."
                if several else
                "No Obsidian vault found, so JARVIS is still using its old memory. Set the vault's folder in the "
                "Obsidian plugin's settings.")
    return {"kind": "folder" if folder else "local", "path": str(folder or ""), "note": f"{_notice} {note}".strip()}


def sync_dir() -> Path | None:
    """The synced folder used without a vault, or None when there is none."""
    if switched_off():
        return None
    try:
        from memory.config_manager import get_memory_sync_dir
        configured = get_memory_sync_dir()
    except Exception:
        configured = ""
    if configured == "off":
        return None
    if configured:
        path = Path(os.path.expanduser(configured))
        return path if path.is_dir() else None
    return _find_dir()


def machine_name() -> str:
    try:
        from memory.config_manager import get_memory_sync_machine
        name = get_memory_sync_machine()
    except Exception:
        name = ""
    if not name:
        name = socket.gethostname().split(".")[0] or "machine"
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-") or "machine"


# ── Flattening memory into facts and back ────────────────────────────────────

def _item_key(item) -> str:
    raw = json.dumps(item, sort_keys=True, ensure_ascii=False)
    return _LIST_PREFIX + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def flatten(memory: dict) -> dict[str, object]:
    """{"category/key": value} for every fact in the memory dict."""
    out: dict[str, object] = {}
    for cat, items in (memory or {}).items():
        if isinstance(items, dict):
            for key, entry in items.items():
                out[f"{cat}/{key}"] = entry
        elif isinstance(items, list):
            for item in items:
                out[f"{cat}/{_item_key(item)}"] = item
        else:
            out[f"{cat}/{_WHOLE}"] = items
    return out


def unflatten(entries: dict[str, dict]) -> dict:
    """Rebuild the memory dict from live (not deleted) records. List items are
    put back in the order they were first written."""
    memory: dict = {}
    lists: dict[str, list] = {}
    for ck, rec in entries.items():
        if rec.get("deleted"):
            continue
        cat, _, key = ck.partition("/")
        if key == _WHOLE:
            memory[cat] = rec.get("data")
        elif key.startswith(_LIST_PREFIX):
            lists.setdefault(cat, []).append(rec)
        else:
            bucket = memory.setdefault(cat, {})
            if isinstance(bucket, dict):
                bucket[key] = rec.get("data")
    for cat, recs in lists.items():
        recs.sort(key=lambda r: (r.get("born", r.get("ts", 0)), r.get("ts", 0)))
        memory[cat] = [r.get("data") for r in recs]
    return memory


# ── Files ─────────────────────────────────────────────────────────────────────

class _Unreadable(Exception):
    """A file that exists but could not be read this time — on Windows, usually
    Syncthing or an antivirus holding it for a moment."""


def _read_json(path: Path, strict: bool = False) -> dict | None:
    """The file's JSON object, or None if it is missing or not an object. With
    strict, a file that exists but cannot be read after a few tries raises
    _Unreadable instead of looking like an empty file."""
    last = None
    for attempt in range(5):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            last = e
            time.sleep(0.05 * (attempt + 1))
    if strict:
        raise _Unreadable(f"{path.name}: {last}") from last
    return None


def _write_json(path: Path, data: dict) -> None:
    """Write through a temp file and one rename, so neither the app nor the sync
    tool ever reads half a file. The folder's .stignore skips *.tmp. On Windows
    the rename fails while another program has the file open, so it is retried
    for about a second before giving up."""
    _write_text(path, json.dumps(data, indent=1, ensure_ascii=False))


def _read_working_copy(path: Path) -> dict | None:
    """The working copy, or None when it is missing or damaged. A damaged one is
    set aside, never mistaken for a memory with nothing in it."""
    try:
        return _read_json(path, strict=True)
    except _Unreadable as e:
        if not isinstance(e.__cause__, ValueError):
            raise                             # held by another program: next time
        aside, n = path.with_name(f"{path.stem}.damaged.json"), 1
        while aside.exists():
            n += 1
            aside = path.with_name(f"{path.stem}.damaged-{n}.json")
        print(f"[MemorySync] ⚠️ {path.name} is damaged; kept as {aside.name}")
        os.replace(path, aside)
        return None


def _write_text(path: Path, text: str, when: float | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    if when is not None:
        os.utime(tmp, (when, when))         # before the rename, so the sync tool sees one change
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def _others(folder: Path, me: str) -> list[Path]:
    # Skip conflict copies a sync tool may still make if two machines were
    # ever given the same name ("x.sync-conflict-...json", "x (1).json").
    return [p for p in sorted(folder.glob("*.json"))
            if p.stem != me and ".sync-conflict-" not in p.name and " (" not in p.name]


def _signature(files: list[Path]) -> tuple:
    stamps = []
    for p in files:
        try:
            st = p.stat()
            stamps.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            stamps.append((p.name, 0, 0))
    return tuple(stamps)


# ── The sync itself ───────────────────────────────────────────────────────────

def mark(value) -> str:
    """A short mark that tells one value from another without repeating it."""
    raw = notes.flat_value(value) if isinstance(value, dict) and "value" in value else \
        json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def tombstone(rec: dict, ts: float) -> dict:
    """`was`, here and on a changed fact, is the value before: it tells an old line,
    still in an older note, from a new one the user wrote under the same label."""
    return {"ts": ts, "deleted": True, "was": mark(rec.get("data"))}


def _is_fact(ck: str) -> bool:
    cat, _, key = ck.partition("/")
    return cat != "monitors" and key != _WHOLE and not key.startswith(_LIST_PREFIX)


def merge(mine: dict[str, dict], local: dict | None, others: list[dict], now: float,
          known: dict[str, str] | None = None, edits=None, told: frozenset | set = frozenset()) -> tuple[dict, bool]:
    """Pure merge step, kept free of files so it can be tested.

    mine    — this machine's records from its last sync
    local   — the working copy as it is now, or None when it is missing or broken
    others  — the other machines' records
    known   — {fact: mark of its value} in this working copy at its last sync, or
              None when this copy has never synced
    told    — the facts JARVIS was told to forget here
    edits   — called with the records to put the user's own edits in; returns
              whether it changed any
    Returns (records, changed)."""
    records = {ck: dict(rec) for ck, rec in mine.items() if isinstance(rec, dict)}
    changed = False

    # 1. What changed here since the last sync gets stamped now. A copy that has
    # never synced has no "since": its facts are dated by when they were saved.
    # A copy that fell behind still holds what it held then: that is no change.
    flat = flatten(local or {})
    for ck, value in flat.items():
        rec = records.get(ck)
        if rec is None or rec.get("deleted") or rec.get("data") != value:
            ts = _saved_ts(value) if known is None else now
            if known is None and rec is not None and rec.get("ts", 0) >= ts:
                continue
            if known is not None and rec is not None and known.get(ck) == mark(value):
                continue
            new = {"ts": ts, "data": value}
            if rec is not None and not rec.get("deleted"):
                new["was"] = mark(rec.get("data"))
            if rec is not None and "born" in rec and not rec.get("deleted"):
                new["born"] = rec["born"]
            elif ck.partition("/")[2].startswith(_LIST_PREFIX):
                new["born"] = now
            records[ck] = new
            changed = True
    for ck, rec in list(records.items()):
        if rec.get("deleted") or ck in flat:
            continue
        # Briefings already given and watched topics are dropped by the code that
        # rewrites the file; facts only by being told. "{}" is a lost file.
        dropped = local and known and ck in known and not _is_fact(ck)
        if ck in told or dropped:
            records[ck] = tombstone(rec, now)
            changed = True

    # 2. Newer changes from other machines win, fact by fact.
    for theirs in others:
        for ck, rec in theirs.items():
            if not isinstance(rec, dict) or not isinstance(rec.get("ts"), (int, float)):
                continue
            ours = records.get(ck)
            if ours is None or rec["ts"] > ours.get("ts", 0):
                records[ck] = dict(rec)
                changed = True

    # 3. The user's own edits in the vault.
    if edits is not None and edits(records):
        changed = True

    # 4. Old tombstones are dropped once every machine has surely seen them.
    cutoff = now - TOMBSTONE_DAYS * 86400
    for ck in [ck for ck, r in records.items() if r.get("deleted") and r.get("ts", 0) < cutoff]:
        del records[ck]
        changed = True
    return records, changed


def _saved_ts(value) -> float:
    """When a fact was saved, from its own "updated" / "date" field (a day), or
    0 when it carries none. Used only for a machine's very first sync."""
    if isinstance(value, dict):
        day = value.get("updated") or value.get("date") or value.get("added") or ""
        try:
            return time.mktime(time.strptime(str(day)[:10], "%Y-%m-%d"))
        except (ValueError, OverflowError):
            pass
    return 0.0


class _VaultNotes:
    """The notes in <vault>/JARVIS during one sync: what the user changed in them
    since `seen` (what this machine last read there), and writing them back."""

    def __init__(self, folder: Path, seen: dict[str, dict[str, str]], first: bool,
                 wrote: dict[str, list], others_wrote: list[dict]):
        self.folder, self.seen = folder, seen
        self.wrote = {cat: list(v) for cat, v in wrote.items()}        # the notes this computer wrote
        self.all_wrote = [self.wrote, *(w for w in others_wrote if isinstance(w, dict))]
        self.held: dict[str, dict[str, set[str]]] = {}      # category -> what the conflict copies say
        self.plan: dict[str, tuple[Path, str, int, float]] = {}
        self.first = first          # no computer has used this folder yet: the lines are the user's
        self.notice = ""
        self.text: dict[str, tuple[str | None, int]] = {}      # category -> (text, mtime)
        self.copies: list[Path] = []                           # conflict copies taken in
        for cat, title in notes.NOTES.items():
            path = folder / f"{title}.md"
            try:
                stamp = path.stat().st_mtime_ns
                self.text[cat] = (path.read_bytes().decode("utf-8"), stamp)
            except FileNotFoundError:
                self.text[cat] = (None, 0)
            except (OSError, UnicodeDecodeError) as e:
                print(f"[MemorySync] ⚠️ {path.name} could not be read, so it is left alone: {e}")

    @staticmethod
    def _names(records: dict[str, dict], cat: str) -> dict[str, str]:
        """How a key reads in a note -> the key it is stored under."""
        return {notes.slug(k): k for c, _, k in (ck.partition("/") for ck in records)
                if c == cat and not k.startswith(_LIST_PREFIX)}

    def _as_written(self, cat: str, text: str, when: float) -> bool:
        """Is the note exactly as some computer wrote it, at the time it did? The
        time matters: removing the newest line gives the text from before it."""
        digest = _digest(text)
        return any(isinstance(e, list) and len(e) == 2 and e[0] == digest and abs(e[1] - when) < 2
                   for w in self.all_wrote for e in w.get(cat) or ())

    def take_edits(self, records: dict[str, dict]) -> bool:
        changed = False
        copies = []
        for cat, title in notes.NOTES.items():
            for copy in sorted(self.folder.glob(f"{title}.sync-conflict-*.md")):
                try:
                    text, when = copy.read_bytes().decode("utf-8"), copy.stat().st_mtime
                except (OSError, UnicodeDecodeError):
                    continue
                found = notes.parse(text)
                if not self._as_written(cat, text, when):
                    copies.append((cat, found, when))
                self.copies.append(copy)
                held = self.held.setdefault(cat, {})
                for key, value in found.items():
                    held.setdefault(key, set()).add(value)
        for cat, (text, stamp) in self.text.items():
            # A note that is missing or blank was not edited: it is written again.
            if text is not None and text.strip() and not self._as_written(cat, text, stamp / 1e9):
                changed |= self._take(records, cat, notes.parse(text), stamp / 1e9, True)
        for cat, found, when in copies:
            changed |= self._take(records, cat, found, when, False)
        return changed

    def _take(self, records, cat, found, when, whole) -> bool:
        changed = False
        names, seen = self._names(records, cat), self.seen.get(cat) or {}
        day = time.strftime("%Y-%m-%d", time.localtime(when))
        for key, value in found.items():
            ck = f"{cat}/{names.get(key, key)}"
            rec = records.get(ck) or {}
            same = not rec.get("deleted") and notes.flat_value(rec.get("data")) == value
            if value == seen.get(key) or same:
                continue
            ts = rec.get("ts", 0)
            # After a conflict, the value from before a change is the other
            # computer not knowing yet, not the user putting it back.
            if cat in self.held and rec.get("was") == mark({"value": value}):
                continue
            # A line whose words were never the forgotten ones is the user's own.
            own = self.first or (rec.get("deleted") and rec.get("was") != mark({"value": value}))
            if when > ts or own:
                new = {"ts": max(when, ts + 0.001), "data": {"value": value, "updated": day}}
                if rec and not rec.get("deleted"):
                    new["was"] = mark(rec.get("data"))
                records[ck] = new
                changed = True
        held = self.held.get(cat) or {}
        gone = [key for key in (seen if whole else ()) if key not in found and key not in held]
        if len(gone) > MAX_AT_ONCE and len(gone) > len(found):
            # Most of a note at once is a cut-off file far more often than a wish.
            self.notice = (f"Most of the lines in {notes.NOTES[cat]} were gone at once, so JARVIS put them back. "
                           "If you meant to remove them, delete fewer at a time or use FORGET here.")
            print(f"[MemorySync] ⚠️ {self.notice}")
            return changed
        for key in gone:
            ck = f"{cat}/{names.get(key, key)}"
            rec = records.get(ck)
            if rec and not rec.get("deleted") and when > rec.get("ts", 0):
                records[ck] = tombstone(rec, when)
                changed = True
        return changed

    def prepare(self, records: dict[str, dict]) -> bool:
        """Work out what the notes should say. True when any has to be written; what
        will be written is then in `wrote`, so the list travels ahead of the note."""
        self.now_seen = dict(self.seen)
        for cat, (text, stamp) in self.text.items():
            facts, gone = {}, set()
            mine = [(ck.partition("/")[2], r) for ck, r in records.items() if ck.partition("/")[0] == cat]
            for key, rec in sorted(mine, key=lambda x: (x[1].get("ts", 0), x[0])):
                if rec.get("deleted") and not key.startswith(_LIST_PREFIX):
                    gone.add(notes.slug(key))
                elif notes.is_fact(cat, key, rec.get("data")):
                    facts[notes.slug(key)] = notes.flat_value(rec["data"])
            gone -= set(facts)
            if text is None and not facts:
                self.now_seen.pop(cat, None)
                continue
            new = notes.render(text, notes.NOTES[cat], facts, gone)
            if new == text:
                self.now_seen[cat] = notes.parse(new)
                continue
            when = round(time.time(), 3)
            self.plan[cat] = (self.folder / f"{notes.NOTES[cat]}.md", new, stamp, when)
            self.wrote[cat] = [*(self.wrote.get(cat) or []), [_digest(new), when]][-WROTE_KEPT:]
        return bool(self.plan)

    def write(self) -> dict[str, dict[str, str]]:
        """Write the notes and return what this computer has now seen in them."""
        for cat, (path, new, stamp, when) in self.plan.items():
            try:
                if (path.stat().st_mtime_ns if path.exists() else 0) != stamp:
                    continue                # the user is typing in it: next time
                _write_text(path, new, when)
            except OSError as e:
                print(f"[MemorySync] ⚠️ {path.name} could not be written: {e}")
                continue
            self.now_seen[cat] = notes.parse(new)
        for copy in self.copies:
            done = self.folder / notes.RECORDS / "merged"
            try:
                done.mkdir(parents=True, exist_ok=True)
                os.replace(copy, done / copy.name)
            except OSError:
                pass
        return self.now_seen


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _log_overruled(memory_path: Path, before: dict[str, object], after: dict[str, object], cks: list[str]) -> None:
    path = memory_path.with_name(OVERRULED_NAME)
    oldest = time.strftime("%Y-%m-%d", time.localtime(time.time() - KEEP_DAYS * 86400))
    kept = [e for e in (_read_working_copy(path) or {}).get("changes") or ()     # damaged: set aside, not lost
            if isinstance(e, dict) and str(e.get("when") or "") >= oldest]
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    kept += [{"when": now, "fact": ck, "was": before[ck], "now": after.get(ck)} for ck in cks]
    _write_json(path, {"about": "Facts changed or removed by an edit in a note or by another computer. "
                                f"Entries go after {KEEP_DAYS} days; delete this file to drop them now.",
                       "changes": kept})


def _keep_a_copy(memory_path: Path, local: dict | None, mine: dict, merged: dict,
                 known: dict | None, told: set) -> str:
    """Before facts change or leave that JARVIS was not told about here, keep the
    old values, and the whole file when there are many."""
    after = flatten(merged)
    before = {ck: rec.get("data") for ck, rec in mine.items() if not rec.get("deleted")} | flatten(local or {})
    overruled = [ck for ck, v in before.items() if _is_fact(ck) and ck not in told
                 and (ck not in after or mark(after[ck]) != mark(v))]
    if overruled:
        _log_overruled(memory_path, before, after, overruled)
    lost = [ck for ck, v in flatten(local or {}).items() if _is_fact(ck) and ck not in told
            and (ck not in after or (known is None and mark(after[ck]) != mark(v)))]
    if not lost or (known is not None and len(lost) <= MAX_AT_ONCE):
        return ""
    stem, n = f"{memory_path.stem}.before-{time.strftime('%Y%m%d-%H%M%S')}", 1
    copy = memory_path.with_name(f"{stem}.json")
    while copy.exists():
        n += 1
        copy = memory_path.with_name(f"{stem}-{n}.json")
    _write_json(copy, local or {})
    print(f"[MemorySync] {len(lost)} facts here were changed or forgotten elsewhere; kept as {copy.name}")
    return (f"{len(lost)} facts on this computer had been changed or forgotten elsewhere. "
            f"The older ones are kept in memory/{copy.name}.")


def forget(memory_path: Path, ck: str) -> None:
    """Note that JARVIS was told to forget "category/key". Kept in the state file,
    so it still counts when the shared folder is not there right now."""
    if switched_off():
        return
    with _lock:
        path = memory_path.with_name(STATE_NAME)
        state = _read_json(path) or {}
        state["forget"] = sorted({*(state.get("forget") or ()), ck})
        _write_json(path, state)


def _from_before_the_vault(paths: list[Path], local: dict | None, others: list[dict]) -> tuple[list[dict], dict | None]:
    """What a computer brings along when it moves to the vault: the facts of the
    old synced folder and of its own copy that the vault does not know. What the
    vault has, or has forgotten, stays as it is there.

    The old folder's deletions only filter; they are never recorded in the vault.
    Old code on another computer can mark every fact deleted at any time, and
    here that would undo the vault on every computer. And what is brought along
    is dated before everything else (in order), because the vault's own records
    may still be on their way, and must win when they arrive."""
    newest: dict[str, dict] = {}
    for p in paths:
        for ck, rec in ((_read_json(p, strict=True) or {}).get("entries") or {}).items():
            if isinstance(rec, dict) and isinstance(rec.get("ts"), (int, float)) \
                    and rec["ts"] > newest.get(ck, {}).get("ts", -1):
                newest[ck] = rec
    for ck, value in flatten(local or {}).items():
        ts = _saved_ts(value)
        if ts > newest.get(ck, {}).get("ts", -1):
            newest[ck] = {"ts": ts, "data": value}
    known = {ck for entries in others for ck in entries}
    moved = {ck: {**rec, "ts": rec["ts"] * _BROUGHT} for ck, rec in newest.items()
             if not rec.get("deleted") and ck not in known}
    return [moved], None if local is None else {}


def _files(memory_path: Path, folder: Path, vault: Path | None) -> list[Path]:
    out = [memory_path, *sorted(folder.glob("*.json"))]
    return out + (sorted((vault / notes.FOLDER).glob("*.md")) if vault else [])


def sync(memory_path: Path, force: bool = False) -> bool:
    """Bring the working copy, this machine's records and the notes in the vault
    up to date. Returns True if the working copy was rewritten. Never raises: a
    sync problem must not stop the assistant remembering on this machine."""
    global _last_sig, _notice
    vault, chosen = vault_dir()
    folder = vault / notes.FOLDER / notes.RECORDS if vault else None if chosen else sync_dir()
    if folder is None:
        return False
    with _lock:
        try:
            sig = _signature(_files(memory_path, folder, vault))
            if not force and sig == _last_sig:
                return False
            folder.mkdir(parents=True, exist_ok=True)
            me = machine_name()
            mine_path = folder / f"{me}.json"
            state_path = memory_path.with_name(STATE_NAME)
            state = _read_json(state_path) or {}
            told = {str(ck) for ck in state.get("forget") or ()}
            if state.get("folder") != str(folder) or not isinstance(state.get("known"), dict):
                state = {}
            # This machine's own file and the working copy must be read for
            # real: taken for empty, every fact would look new or forgotten.
            own = _read_json(mine_path, strict=True) or {}
            mine = own.get("entries") or {}
            local = _read_working_copy(memory_path)
            sources = _others(folder, me)
            before_vault = []
            if vault and not mine_path.exists():
                old = sync_dir()            # the memory from before the vault, taken in once
                before_vault = sorted(p for p in old.glob("*.json")
                                      if ".sync-conflict-" not in p.name) if old else []
            others, wrote, complete = [], [], True
            for p in sources:
                try:
                    theirs = _read_json(p, strict=True) or {}
                except _Unreadable:
                    complete = False          # take it in next time
                    continue
                if isinstance(theirs.get("entries"), dict):
                    others.append(theirs["entries"])
                    wrote.append(theirs.get("wrote"))
            held = local
            if vault and not mine_path.exists():
                moved, held = _from_before_the_vault(before_vault, local, others)
                others += moved

            pages = _VaultNotes(vault / notes.FOLDER, state.get("notes") or {},
                                not any(folder.glob("*.json")), own.get("wrote") or {}, wrote) if vault else None
            known = state["known"] if state else None
            records, changed = merge(mine, held, others, time.time(), known,
                                     pages.take_edits if pages else None, told)
            merged = unflatten(records)
            _notice = (_keep_a_copy(memory_path, local, mine, merged, known, told)
                       or (pages.notice if pages else "") or _notice)
            to_write = pages.prepare(records) if pages else False
            if changed or to_write or not mine_path.exists():
                _write_json(mine_path, {"machine": me, "version": 1,
                                        "written": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                        "entries": records,
                                        **({"wrote": pages.wrote} if pages else {})})
            rewrote = False
            if local is None or flatten(merged) != flatten(local) or _order(merged) != _order(local):
                _write_json(memory_path, merged)
                rewrote = True
            new_state = {"folder": str(folder), "known": {ck: mark(v) for ck, v in flatten(merged).items()},
                         "notes": pages.write() if pages else {}}
            if new_state != state:
                _write_json(state_path, new_state)
            _last_sig = _signature(_files(memory_path, folder, vault)) if complete else None
            return rewrote
        except Exception as e:
            print(f"[MemorySync] ⚠️ sync failed: {e}")
            return False


def _order(memory: dict) -> dict:
    return {c: [_item_key(i) for i in v] for c, v in (memory or {}).items() if isinstance(v, list)}


def status(memory_path: Path) -> str:
    vault, chosen = vault_dir()
    folder = vault / notes.FOLDER / notes.RECORDS if vault else None if chosen else sync_dir()
    if folder is None and (chosen or switched_off()):
        return where()["note"] or "Memory sync is switched off on this machine."
    if folder is None:
        from memory.config_manager import get_memory_sync_dir
        if get_memory_sync_dir() == "off":
            return "Memory sync is switched off on this machine (--off)."
        return ("Memory sync is off: no synced folder found. Looked for the Syncthing "
                f"folder with ID '{SYNCTHING_FOLDER_ID}' and for "
                + ", ".join(str(p) for p in _FALLBACK_DIRS) + ". Set one with "
                "`python -m memory.memory_sync --dir <synced folder>`.")
    me = machine_name()
    lines = [f"Memory sync folder: {folder}", f"This machine: {me}"]
    for p in sorted(folder.glob("*.json")):
        data = _read_json(p) or {}
        entries = data.get("entries") or {}
        live = sum(1 for r in entries.values() if isinstance(r, dict) and not r.get("deleted"))
        lines.append(f"  {p.stem}{' (this machine)' if p.stem == me else ''}: "
                     f"{live} facts, last written {data.get('written', '?')}")
    return "\n".join(lines)


def _main(argv: list[str]) -> int:
    import argparse
    from memory.config_manager import save_memory_sync_dir
    from memory.memory_manager import MEMORY_PATH
    ap = argparse.ArgumentParser(prog="python -m memory.memory_sync")
    ap.add_argument("--dir", help="the synced folder to keep memory in")
    ap.add_argument("--off", action="store_true", help="stop syncing on this machine")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args(argv)
    if a.off:
        save_memory_sync_dir("off")
    elif a.dir:
        folder = Path(os.path.expanduser(a.dir)).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        save_memory_sync_dir(str(folder))
    if a.dir or a.off or a.status or not argv:
        if not switched_off():
            sync(MEMORY_PATH, force=True)
        print(status(MEMORY_PATH))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
