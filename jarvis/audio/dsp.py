"""Small audio helpers: levels, the echo guard and visemes. numpy only."""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np


def rms(pcm: bytes | np.ndarray) -> float:
    """Root mean square of int16 PCM, 0..1."""
    a = np.frombuffer(pcm, dtype=np.int16) if isinstance(pcm, (bytes, bytearray, memoryview)) else pcm
    if a.size == 0:
        return 0.0
    x = a.astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(x * x)))


def to_db(level: float) -> float:
    return max(-60.0, 20.0 * math.log10(max(level, 1e-6)))


def meter(level: float) -> float:
    """Map an RMS level to 0..1 for the HUD (about -50 dB to -10 dB)."""
    return max(0.0, min(1.0, (to_db(level) + 50.0) / 40.0))


@dataclass
class EchoGuard:
    """Decides whether mic audio right after JARVIS speaks is the user or the room echo.

    There is no acoustic echo canceller. For ``tail`` seconds after playback stops, a block
    counts as speech only if it is clearly louder than what the speaker was playing and has
    stayed loud for a few blocks in a row.
    """

    tail: float = 0.6
    ratio: float = 2.2
    floor: float = 0.02
    need_blocks: int = 3
    _played_until: float = 0.0
    _recent_out: deque[float] = field(default_factory=lambda: deque(maxlen=50))
    _loud_run: int = 0

    def note_output(self, level: float, now: float | None = None) -> None:
        self._recent_out.append(level)
        self._played_until = (now or time.monotonic())

    def in_tail(self, now: float | None = None) -> bool:
        return (now or time.monotonic()) - self._played_until < self.tail

    def is_speech(self, mic_level: float) -> bool:
        ref = max(self._recent_out) if self._recent_out else 0.0
        loud = mic_level > max(self.floor, ref * self.ratio)
        self._loud_run = self._loud_run + 1 if loud else 0
        return self._loud_run >= self.need_blocks

    def reset(self) -> None:
        self._loud_run = 0


def visemes(pcm: bytes, rate: int = 24000, hop_ms: int = 20) -> list[list[float]]:
    """Mouth shapes from speech audio: per hop, [open, wide, round] in 0..1.

    open follows loudness; wide follows high-frequency energy (ee, s); round follows
    low-frequency energy (oo, o). Good enough to drive a lip-sync look.
    """
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    hop = max(1, int(rate * hop_ms / 1000))
    out: list[list[float]] = []
    win = np.hanning(hop) if hop > 1 else np.ones(1)
    freqs = np.fft.rfftfreq(hop, 1 / rate)
    low = (freqs >= 250) & (freqs < 900)
    mid = (freqs >= 900) & (freqs < 2500)
    high = freqs >= 2500
    for i in range(0, len(a) - hop + 1, hop):
        frame = a[i:i + hop]
        level = float(np.sqrt(np.mean(frame * frame)))
        spec = np.abs(np.fft.rfft(frame * win))
        total = float(spec.sum()) or 1.0
        o = meter(level)
        out.append([round(o, 3),
                    round(min(1.0, float(spec[high].sum() + spec[mid].sum() * 0.5) / total * 1.6) * o, 3),
                    round(min(1.0, float(spec[low].sum()) / total * 1.4) * o, 3)])
    return out
