"""CPU, memory and network figures for the HUD's bottom line, sent once a second."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import psutil

from .bus import Bus


def sample(prev: tuple[float, int] | None) -> tuple[dict[str, Any], tuple[float, int]]:
    now = time.monotonic()
    io = psutil.net_io_counters()
    total = io.bytes_sent + io.bytes_recv
    rate = 0.0
    if prev is not None:
        dt = max(1e-3, now - prev[0])
        rate = max(0, total - prev[1]) / dt / 1_000_000
    stats = {
        "cpu": psutil.cpu_percent(interval=None),
        "mem": psutil.virtual_memory().percent,
        "net": round(rate, 1),
    }
    try:
        stats["disk"] = psutil.disk_usage("/").percent
    except OSError:
        pass
    return stats, (now, total)


async def run(bus: Bus, every: float = 1.0) -> None:
    psutil.cpu_percent(interval=None)  # prime the counter
    prev: tuple[float, int] | None = None
    while True:
        stats, prev = sample(prev)
        bus.emit("system", stats)
        await asyncio.sleep(every)
