"""A stand-in engine that plays the HUD's demo loop from Python.

It walks the same sequence as the HUD design board (standby, listening, thinking,
speaking, working, report, clearing) and sends the same events the real engine will, so
the HUD can be built and checked end to end before the voice loop exists.
"""

from __future__ import annotations

import asyncio
import math
import random
import time
from typing import Any

from .base import Engine

SAY = "Jarvis, give me a report on home energy this week."

# Stage lengths from the design board, in seconds.
DUR = {"standby": 3.6, "listening": 3.8, "thinking": 1.5, "speaking": 1.7, "working": 4.8,
       "report": 10.5, "clearing": 0.45}


def voice_env(t: float) -> float:
    """A speech-like level between 0 and 1 (same curve as the design board)."""
    s = math.sin(t * 7.3 + 0.4) * 0.5 + math.sin(t * 11.9 + 0.84) * 0.35 + math.sin(t * 3.1 + 0.4) * 0.3
    phrase = 1.0 if math.sin(t * 0.9 + 0.4) > -0.55 else 0.06
    return max(0.0, min(1.0, s * phrase + 0.12 * phrase))


def energy_report() -> list[dict[str, Any]]:
    days = [("MON", 11.2), ("TUE", 12.6), ("WED", 10.4), ("THU", 13.8), ("FRI", 12.1), ("SAT", 14.9), ("SUN", 11.0)]
    devices = [("AIRCON", 46.4), ("PC", 18.9), ("3D PRINTER", 9.5), ("LIGHTS", 4.3), ("OTHER", 6.9)]
    by_hour = [0.92, 0.9, 0.88, 0.86, 0.84, 0.8, 0.62, 0.38, 0.3, 0.28, 0.26, 0.25, 0.3, 0.28, 0.26, 0.27,
               0.3, 0.36, 0.5, 0.66, 0.78, 0.92, 1.08, 1.0]
    return [
        {"id": "daily", "slot": 2, "kind": "bars", "label": "DAILY USE // KWH",
         "items": [{"label": d, "value": v} for d, v in days], "peak": "SAT", "max": 15},
        {"id": "cost", "slot": 7, "kind": "stat", "label": "COST // ESTIMATE", "value": "≈S$26",
         "body": "At S$0.30 per kWh, a sample rate."},
        {"id": "summary", "slot": 1, "kind": "headline", "label": "REPORT // HOME ENERGY", "title": "LAST 7 DAYS",
         "body": "86.0 kWh used, 6% more than the week before. The aircon is over half of it. "
                 "Saturday was the peak day."},
        {"id": "image", "slot": 6, "kind": "image", "label": "IMAGE // PLACEHOLDER",
         "body": "Pictures in a report show here"},
        {"id": "devices", "slot": 4, "kind": "hbars", "label": "BY DEVICE // KWH",
         "items": [{"label": n, "value": v} for n, v in devices], "peak": "AIRCON"},
        {"id": "hourly", "slot": 8, "kind": "line", "label": "BY HOUR // AVERAGE KW", "points": by_hour, "max": 1.2,
         "ticks": ["00", "06", "12", "18", "23"]},
        {"id": "total", "slot": 3, "kind": "stat", "label": "TOTAL // THIS WEEK", "value": "≈86",
         "body": "kWh this week. 81.1 kWh the week before."},
        {"id": "aircon", "slot": 5, "kind": "headline", "label": "AIRCON // BEDROOM", "title": "41 HOURS ON",
         "body": "46.4 kWh, 54% of the week. Average set point 24°C. Longest day: Saturday, 9 hours."},
    ]


class DemoEngine(Engine):
    def __init__(self, assistant: Any) -> None:
        super().__init__(assistant)
        self._stage = "standby"
        self._t0 = time.monotonic()
        self._loop_task: asyncio.Task[None] | None = None
        self._level_task: asyncio.Task[None] | None = None
        self._paused_until = 0.0
        self._camera = False

    # --- the loop --------------------------------------------------------------------

    async def run(self) -> None:
        await asyncio.sleep(0.6)
        self._level_task = asyncio.create_task(self._levels())
        self._loop_task = asyncio.create_task(self._cycle())
        try:
            await asyncio.gather(self._level_task, self._loop_task)
        except asyncio.CancelledError:
            pass

    async def stop(self) -> None:
        for t in (self._loop_task, self._level_task):
            if t:
                t.cancel()

    def _enter(self, stage: str, state: str | None = None) -> None:
        self._stage = stage
        if self.a.asleep and stage != "standby":
            return
        self.a.set_state(state or stage)

    async def _cycle(self) -> None:
        while True:
            self._enter("standby")
            self.bus.emit("hud.clear", {})
            await asyncio.sleep(DUR["standby"])
            if self.a.muted or self.a.asleep or self._camera:
                continue
            await self._turn()

    async def _turn(self) -> None:
        self._enter("listening")
        words = SAY.split(" ")
        for k in range(1, len(words) + 1):
            self.heard(" ".join(words[:k]), final=k == len(words))
            await asyncio.sleep(0.24)
        await asyncio.sleep(max(0.0, DUR["listening"] - 0.24 * len(words)))

        self._enter("thinking")
        await asyncio.sleep(DUR["thinking"])

        self._enter("speaking")
        self.say("Right away, sir.")
        await asyncio.sleep(DUR["speaking"])

        self._enter("working")
        await self.a.run_tool("system_status", {})  # shows a real tool call on the bus
        for k in range(1, 12):
            prog = min(1.0, k * 0.09)
            if prog < 0.4:
                step = "Reading Chu Lai logs"
            else:
                step = "Totalling by device" if prog < 0.75 else "Writing the summary"
            self.bus.emit("hud.task", {"title": "HOME ENERGY", "step": step, "progress": prog,
                                       "sources": min(3, 1 + int(prog * 100) // 40), "source": "CHU LAI CORE",
                                       "elapsed": int(k * 0.4)})
            await asyncio.sleep(0.4)
        await asyncio.sleep(max(0.0, DUR["working"] - 11 * 0.4))
        self.bus.emit("hud.task", {"title": "", "progress": 0, "done": True})

        self._enter("report", "speaking")
        self.bus.emit("hud.report", {"cards": energy_report(), "append": False})
        self.say("Your home used 86 kWh this week, sir. The aircon is over half of it.")
        await asyncio.sleep(4.8)
        self._enter("report")
        await self._hold(DUR["report"] - 4.8)

        self._enter("clearing", "report")
        self.bus.emit("hud.clear", {})
        await asyncio.sleep(DUR["clearing"])

    async def _hold(self, seconds: float) -> None:
        """Wait, but keep waiting while the user is arranging cards."""
        end = time.monotonic() + seconds
        while time.monotonic() < max(end, self._paused_until):
            await asyncio.sleep(0.1)

    async def _levels(self) -> None:
        while True:
            t = time.monotonic() - self._t0
            env = voice_env(t)
            mic = env if self._stage == "listening" and not self.a.muted else 0.0
            out = env if self.a.state == "speaking" else 0.0
            db = -24 + mic * 12 if mic else -48 + random.random() * 3
            self.level(mic, out, db)
            await asyncio.sleep(1 / 30)

    # --- HUD commands ----------------------------------------------------------------

    async def handle(self, m: dict[str, Any]) -> None:
        kind = m.get("type")
        if kind == "input.text":
            text = str(m.get("text", "")).strip()
            if text:
                self.heard(text, final=True)
                self.say("Demo mode, sir. I'll answer properly once the voice engine is in.")
        elif kind == "hud.hold":
            self._paused_until = time.monotonic() + 12
        elif kind == "sleep":
            self.a.asleep = True
            self.a.set_state("sleeping")
        elif kind == "wake":
            self.a.asleep = False
            self.a.set_state("standby")
        elif kind == "camera.toggle":
            self._camera = not self._camera
            self.bus.emit("hud.media", {"kind": "camera", "open": self._camera, "source": "DESK CAMERA"})
            self.a.set_state("camera" if self._camera else "standby")
