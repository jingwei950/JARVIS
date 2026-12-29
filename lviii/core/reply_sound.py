"""Did the last reply reach the speaker? Counts the audio made and the audio the speaker took."""

from __future__ import annotations

import time

FASTEST = 0.5       # a speaker that takes audio in under half its length only pretends to play it
LONG_ENOUGH = 2.0   # seconds of audio before that can be told from an empty buffer filling up
SILENT = 0.005      # of full scale


class ReplySound:
    def __init__(self, rate: int) -> None:
        self._per_second = rate * 2     # 16-bit mono
        self.reset()

    def reset(self) -> None:
        self.made = self.played = 0
        self.peak = 0.0
        self._why = ""
        self._first = self._last = 0.0

    def lost(self, count: int, why: str) -> None:
        """Made, and thrown away before the speaker."""
        self.made += count
        self._why = why

    def wrote(self, pcm: bytes, began: float) -> None:
        import numpy as np

        self.played += len(pcm)
        self._first, self._last = self._first or began, time.monotonic()
        samples = np.frombuffer(pcm, dtype=np.int16)
        if samples.size:
            self.peak = max(self.peak, float(np.abs(samples.astype(np.int32)).max()) / 32768)

    def finish(self, where: str) -> tuple[str, str]:
        """The console's line, and why the reply was not heard ("" when it should have been). Starts over."""
        made, played = self.made / self._per_second, self.played / self._per_second
        took, peak, why = self._last - self._first, self.peak, ""
        if made:
            if played < made / 2:
                why = self._why or "the sound was thrown away before the speaker"
            elif peak < SILENT:
                why = "the voice made only silence"
            elif played >= LONG_ENOUGH and took < played * FASTEST:
                why = f"{where} took the sound without playing it. Choose another speaker in VOICE & AUDIO"
        self.reset()
        line = f"[Audio] reply: {made:.1f} s made, {played:.1f} s sent to {where}, loudest {peak:.0%}" if made else ""
        return line, why
