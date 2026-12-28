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
import threading
from typing import Any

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


_nvml: Any = None


def card() -> dict[str, int]:
    """Total and free memory of the first NVIDIA card, from its driver. Empty when there is none."""
    global _nvml
    import ctypes

    class Info(ctypes.Structure):       # nvmlMemory_t
        _fields_ = [(name, ctypes.c_ulonglong) for name in ("total", "free", "used")]

    try:
        if _nvml is None:
            lib = ctypes.WinDLL("nvml") if WINDOWS else ctypes.CDLL("libnvidia-ml.so.1")
            if lib.nvmlInit_v2():
                return {}
            _nvml = lib
        device, info = ctypes.c_void_p(), Info()
        if _nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(device)) or _nvml.nvmlDeviceGetMemoryInfo(
                device, ctypes.byref(info)):
            return {}
        return {"total": info.total, "free": info.free}
    except (OSError, AttributeError):
        return {}


class _Counters:
    """Graphics memory as Task Manager counts it, from Windows' performance counters."""

    LARGE, MORE = 0x400, 0x800007D2

    def __init__(self) -> None:
        import ctypes

        self.c, self.pdh, self.query = ctypes, ctypes.WinDLL("pdh"), ctypes.c_void_p()
        for name in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterArrayW"):
            getattr(self.pdh, name).restype = ctypes.c_uint32
        self.pdh.PdhAddEnglishCounterW.argtypes = (
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_size_t, ctypes.c_void_p)
        self.pdh.PdhCollectQueryData.argtypes = (ctypes.c_void_p,)
        self.pdh.PdhGetFormattedCounterArrayW.argtypes = (
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        if self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.query)):
            raise OSError("no performance counters")
        self.counters = {kind: self._add(kind) for kind in ("Dedicated", "Shared")}

        class Item(ctypes.Structure):   # PDH_FMT_COUNTERVALUE_ITEM_W
            _fields_ = [("name", ctypes.c_wchar_p), ("status", ctypes.c_uint32), ("value", ctypes.c_longlong)]

        self.item = Item

    def _add(self, kind: str) -> Any:
        counter = self.c.c_void_p()
        if self.pdh.PdhAddEnglishCounterW(self.query, rf"\GPU Adapter Memory(*)\{kind} Usage", 0,
                                          self.c.byref(counter)):
            raise OSError("no counter for graphics memory")
        return counter

    def _read(self, counter: Any) -> dict[str, int]:
        size, count = self.c.c_uint32(0), self.c.c_uint32(0)
        ask = self.pdh.PdhGetFormattedCounterArrayW
        if ask(counter, self.LARGE, self.c.byref(size), self.c.byref(count), None) != self.MORE:
            return {}
        space = self.c.create_string_buffer(size.value)
        if ask(counter, self.LARGE, self.c.byref(size), self.c.byref(count), space):
            return {}
        items = self.c.cast(space, self.c.POINTER(self.item))
        return {str(items[i].name): int(items[i].value) for i in range(count.value)}

    def now(self) -> dict[str, dict[str, int]]:
        if self.pdh.PdhCollectQueryData(self.query):
            return {}
        return {kind: self._read(counter) for kind, counter in self.counters.items()}


_counters: Any = None
_counting = threading.Lock()


def graphics() -> dict[str, int]:
    """Bytes in use on the graphics card ("dedicated") and in normal memory for it ("shared", which is slow).
    Of the card that holds the most, where there are two. Empty when Windows doesn't say."""
    global _counters
    if not WINDOWS or _counters is False:
        return {}
    with _counting:
        try:
            _counters = _counters or _Counters()
            found = _counters.now()
        except (OSError, AttributeError):
            _counters = False
            return {}
    dedicated, shared = found.get("Dedicated") or {}, found.get("Shared") or {}
    if not dedicated:
        return {}
    name = max(dedicated, key=lambda n: dedicated[n])
    return {"dedicated": dedicated[name], "shared": shared.get(name, 0)}


def graphics_words() -> str:
    g = graphics()
    return f"{g['dedicated'] / GB:.1f} GB on the graphics card, {g['shared'] / GB:.1f} GB shared" if g else ""


def card_line(voice: int, reserve: int, by: str) -> str:
    """Where the graphics memory is with no model loaded; "" without an NVIDIA card. `voice` is what PyTorch
    holds, so the rest also has what the driver itself needs."""
    c = card()
    if not c:
        return ""
    rest = max(0, c["total"] - c["free"] - voice)
    kept = f"{reserve / GB:.1f} GB of that kept free, set by {by}" if reserve else "nothing kept free for the voice"
    return (f"[Engines] graphics card: {c['free'] / GB:.1f} of {c['total'] / GB:.1f} GB free ({kept}); "
            f"the voice holds {voice / GB:.1f} GB; Windows, other programs and the driver {rest / GB:.1f} GB")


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


def after_line(when: str, limit: str, target: int, holds: dict[str, int] | None = None) -> str:
    """`limit` says what Magnitude may use and who set it, `target` is what other apps were to have and `holds` is
    where the model is by Magnitude's own account."""
    parts = [f"the model has {split(holds)}"] if holds else []
    with contextlib.suppress(Exception):
        parts.append(f"{available() / GB:.1f} of {total() / GB:.1f} GB RAM free ({target} GB wanted for other apps)")
    parts.append(f"Magnitude's RAM limit: {limit}")
    with contextlib.suppress(Exception):
        parts.append(f"Magnitude uses {_held_by_magnitude() / GB:.1f} GB")
    with contextlib.suppress(Exception):
        parts.append(f"JARVIS uses {psutil.Process().memory_info().rss / GB:.1f} GB")
    return f"[Engines] memory {when}: " + ", ".join(parts)


def split(holds: dict[str, int]) -> str:
    return f"{holds['card'] / GB:.1f} GB on the graphics card and {holds['ram'] / GB:.1f} GB in RAM"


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
