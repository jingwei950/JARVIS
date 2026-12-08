"""Microphone and speaker on top of sounddevice.

Mic: 16 kHz mono int16, delivered as blocks to an asyncio queue.
Speaker: 24 kHz mono int16 (what Gemini Live returns), played from a byte buffer that can
be cleared at once when JARVIS is interrupted.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from .dsp import rms

log = logging.getLogger("jarvis.audio")

MIC_RATE = 16000
SPK_RATE = 24000
MIC_BLOCK = 1280  # 80 ms, also the wake-word frame size


def _sd() -> Any:
    import sounddevice  # imported late: it needs PortAudio, which tests don't

    return sounddevice


def list_devices() -> dict[str, list[dict[str, Any]]]:
    sd = _sd()
    ins, outs = [], []
    for i, d in enumerate(sd.query_devices()):
        item = {"index": i, "name": d["name"]}
        if d["max_input_channels"] > 0:
            ins.append(item)
        if d["max_output_channels"] > 0:
            outs.append(item)
    return {"input": ins, "output": outs}


def _resolve(device: Any, kind: str) -> Any:
    """Accept an index, an exact name or part of a name; None means the system default."""
    if device in (None, "", "default"):
        return None
    if isinstance(device, int):
        return device
    sd = _sd()
    for i, d in enumerate(sd.query_devices()):
        channels = d["max_input_channels"] if kind == "input" else d["max_output_channels"]
        if channels > 0 and str(device).lower() in d["name"].lower():
            return i
    log.warning("%s device %r not found; using the default", kind, device)
    return None


class Microphone:
    def __init__(self, loop: asyncio.AbstractEventLoop, device: Any = None) -> None:
        self.loop = loop
        self.device = device
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=64)
        self._stream: Any = None
        self.level = 0.0

    def start(self) -> None:
        sd = _sd()

        def callback(indata: Any, frames: int, t: Any, status: Any) -> None:
            data = bytes(indata)
            self.level = rms(data)
            self.loop.call_soon_threadsafe(self._put, data)

        self._stream = sd.RawInputStream(samplerate=MIC_RATE, blocksize=MIC_BLOCK, channels=1, dtype="int16",
                                         device=_resolve(self.device, "input"), callback=callback)
        self._stream.start()

    def _put(self, data: bytes) -> None:
        if self.queue.full():
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self.queue.put_nowait(data)

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None


class Speaker:
    """Plays queued PCM. ``speaking`` is true from the first sample until the buffer runs dry."""

    def __init__(self, device: Any = None, on_level: Callable[[float], None] | None = None) -> None:
        self.device = device
        self.on_level = on_level
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._stream: Any = None
        self.level = 0.0
        self.last_audio = 0.0  # monotonic time the speaker last played sound

    @property
    def speaking(self) -> bool:
        with self._lock:
            return len(self._buf) > 0

    def start(self) -> None:
        sd = _sd()

        def callback(outdata: Any, frames: int, t: Any, status: Any) -> None:
            need = frames * 2
            with self._lock:
                chunk = bytes(self._buf[:need])
                del self._buf[:need]
            if len(chunk) < need:
                chunk += b"\x00" * (need - len(chunk))
            else:
                self.last_audio = time.monotonic()
            outdata[:] = chunk
            self.level = rms(chunk)
            if self.on_level:
                self.on_level(self.level)

        self._stream = sd.RawOutputStream(samplerate=SPK_RATE, blocksize=480, channels=1, dtype="int16",
                                          device=_resolve(self.device, "output"), callback=callback)
        self._stream.start()

    def play(self, pcm: bytes) -> None:
        with self._lock:
            self._buf.extend(pcm)

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None


class WakeWord:
    """"Hey Jarvis" via openwakeword (installed on first use, as before)."""

    def __init__(self, model: str = "hey_jarvis", threshold: float = 0.5) -> None:
        self.model_name = model
        self.threshold = threshold
        self._model: Any = None
        self.available = False

    def load(self) -> bool:
        try:
            import openwakeword  # type: ignore[import-not-found]
            from openwakeword.model import Model  # type: ignore[import-not-found]
        except ImportError:
            log.warning("openwakeword isn't installed; run `pip install openwakeword` to wake by voice")
            return False
        try:
            openwakeword.utils.download_models([self.model_name])
            self._model = Model(wakeword_models=[self.model_name], inference_framework="onnx")
            self.available = True
        except Exception as exc:  # noqa: BLE001
            log.warning("wake word model failed to load: %s", exc)
        return self.available

    def heard(self, block: bytes) -> bool:
        if not self._model:
            return False
        import numpy as np

        scores = self._model.predict(np.frombuffer(block, dtype=np.int16))
        hit = any(v >= self.threshold for v in scores.values())
        if hit:
            self._model.reset()
        return hit
