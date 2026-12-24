"""What the computer's memory went to, for the console. Names and sizes only; a figure that can't be read is
left out.

Windows refuses memory at its commit limit (RAM plus page file) even while RAM looks free, and what a program
takes on the graphics card counts towards it too. So both are shown.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil

import psutil

from .process import WINDOWS

GB = 1e9


def _commit() -> dict[str, int]:
    """Windows' commit limit, what is left of it, and the page file's size. Empty elsewhere."""
    if not WINDOWS:
        return {}
    import ctypes

    class Status(ctypes.Structure):     # MEMORYSTATUSEX
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32), *(
            (name, ctypes.c_uint64) for name in (
                "ram", "ram_free", "limit", "left", "virtual", "virtual_free", "extended"))]

    s = Status()
    s.length = ctypes.sizeof(s)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
        return {}
    return {"limit": s.limit, "left": s.left, "page_file": max(0, s.limit - s.ram)}


def _private(info: object) -> int:
    """Memory of this program alone, where the system tells it apart (Windows)."""
    return int(getattr(info, "private", 0) or getattr(info, "rss", 0))


def _biggest(count: int = 5) -> list[tuple[str, int]]:
    held: dict[str, int] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        if p.info["memory_info"]:       # None for programs JARVIS may not look at
            name = os.path.basename(p.info["name"] or "?")
            held[name] = held.get(name, 0) + _private(p.info["memory_info"])
    return sorted(held.items(), key=lambda x: -x[1])[:count]


def available() -> int:
    """RAM that programs could take now."""
    return int(psutil.virtual_memory().available)


def total() -> int:
    return int(psutil.virtual_memory().total)


def room() -> int:
    """What Windows would give a program now: the smaller of the free RAM and what is left to commit."""
    return min([available(), *(c["left"] for c in [_commit()] if c)])


def _registry() -> list[str]:
    """Windows' own list of page files: those in use, then those set up."""
    import winreg

    found: list[str] = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                        r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management") as key:
        for name in ("ExistingPageFiles", "PagingFiles"):
            with contextlib.suppress(OSError):
                found += winreg.QueryValueEx(key, name)[0]
    return found


def page_file_drives() -> list[str]:
    """The drives that hold a page file, "C:" first. There can be more than one."""
    if not WINDOWS:
        return []
    drives: set[str] = set()
    with contextlib.suppress(Exception):
        drives = {m[1].upper() + ":" for f in _registry() if (m := re.search(r"([A-Za-z]):\\", f))}
    return sorted(drives) or [os.environ.get("SystemDrive", "C:")]


def _free_on(drives: list[str]) -> str:
    parts = []
    for d in drives:
        try:
            parts.append(f"{d} ({shutil.disk_usage(d + os.sep).free / GB:.0f} GB free)")
        except OSError:
            parts.append(d)
    return " and ".join(parts)


def page_file_advice() -> str:
    drives = page_file_drives()
    where = f" on {_free_on(drives)}" if drives else ""
    return f"Close some apps or make the page file{where} bigger."


def shortage_line() -> str:
    parts = []
    with contextlib.suppress(Exception):
        ram = psutil.virtual_memory()
        parts.append(f"RAM {ram.available / GB:.1f} of {ram.total / GB:.1f} GB available")
    with contextlib.suppress(Exception):
        if c := _commit():
            parts.append(f"commit {c['left'] / GB:.1f} of {c['limit'] / GB:.1f} GB left")
            parts.append(f"page file {c['page_file'] / GB:.1f} GB on {_free_on(page_file_drives())}")
    with contextlib.suppress(Exception):
        parts.append("most held by " + ", ".join(f"{name} {size / GB:.1f} GB" for name, size in _biggest()))
    return "[Engines] memory: " + "; ".join(parts)


def page_file_short() -> bool:
    """Whether Windows' commit limit, not RAM, is what stops a model: only the page file can then help."""
    with contextlib.suppress(Exception):
        c = _commit()
        return bool(c) and c["left"] < psutil.virtual_memory().available
    return False


def voice_line(when: str, in_use: int, held: int) -> str:
    """`in_use` and `held` are PyTorch's graphics memory. Windows counts it towards commit too."""
    own = ""
    with contextlib.suppress(Exception):
        own = f", JARVIS uses {_private(psutil.Process().memory_info()) / GB:.1f} GB{' of commit' if WINDOWS else ''}"
    return (f"[Engines] voice {when}: {in_use / GB:.1f} GB in use on the graphics card, "
            f"{held / GB:.1f} GB held by PyTorch{own}")


def _held_by_magnitude() -> int:
    """RAM of Magnitude's programs and whatever they started."""
    found: dict[int, psutil.Process] = {}
    for p in psutil.process_iter(["name"]):
        if "magnitude" in (p.info["name"] or "").lower():
            with contextlib.suppress(psutil.Error):
                found.update({q.pid: q for q in (p, *p.children(recursive=True))})
    held = 0
    for p in found.values():
        with contextlib.suppress(psutil.Error):
            held += p.memory_info().rss
    return held


def after_line(when: str, limit: str, target: int) -> str:
    """`limit` says what Magnitude may use and who set it, `target` is what other apps were to have."""
    parts = []
    with contextlib.suppress(Exception):
        parts.append(f"{available() / GB:.1f} of {total() / GB:.1f} GB RAM free ({target} GB wanted for other apps)")
    parts.append(f"Magnitude's RAM limit: {limit}")
    with contextlib.suppress(Exception):
        parts.append(f"Magnitude uses {_held_by_magnitude() / GB:.1f} GB")
    with contextlib.suppress(Exception):
        parts.append(f"JARVIS uses {psutil.Process().memory_info().rss / GB:.1f} GB")
    return f"[Engines] memory {when}: " + ", ".join(parts)


def before_line() -> str:
    parts = []
    with contextlib.suppress(Exception):
        own = psutil.Process().memory_info()
        commit = f" ({_private(own) / GB:.1f} GB commit)" if WINDOWS else ""
        parts.append(f"JARVIS uses {own.rss / GB:.1f} GB{commit}")
    with contextlib.suppress(Exception):
        parts.append(f"{psutil.virtual_memory().available / GB:.1f} GB RAM free")
    with contextlib.suppress(Exception):
        if c := _commit():
            parts.append(f"{c['left'] / GB:.1f} GB commit left")
    return "[Engines] before loading: " + ", ".join(parts)
