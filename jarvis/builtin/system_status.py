"""system_status: how the computer is doing right now."""

from __future__ import annotations

import platform
import time

import psutil

from jarvis.sdk import Ctx, Plugin, Result, tool


class SystemStatus(Plugin):
    id = "system_status"
    title = "System status"
    description = "CPU, memory, disk, battery and uptime."

    @tool("Report CPU, memory, disk, battery and uptime of this computer.", brief="computer health")
    def system_status(self, ctx: Ctx) -> Result:
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        up_h = (time.time() - psutil.boot_time()) / 3600
        parts = [
            f"CPU {psutil.cpu_percent(interval=0.2):.0f}%",
            f"memory {mem.percent:.0f}% of {mem.total / 2**30:.0f} GB",
            f"disk {disk.percent:.0f}% full",
            f"up {up_h:.1f} hours",
        ]
        battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if battery is not None:
            parts.append(f"battery {battery.percent:.0f}%{' charging' if battery.power_plugged else ''}")
        return Result.done(", ".join(parts) + ".", action="status", os=platform.system())
