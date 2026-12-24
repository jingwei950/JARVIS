"""From the voice's sound to the speaker, with a fake sound card."""

from __future__ import annotations

import asyncio
import contextlib
import time
from types import ModuleType, SimpleNamespace
from typing import Any

import numpy as np
import pytest

from jarvis import compat

RATE = 24000
MAPPER, REALTEK, HEADSET = 0, 1, 2


def _output(name: str) -> dict[str, Any]:
    return {"name": name, "hostapi": 0, "max_output_channels": 2, "max_input_channels": 0}


class Card:
    """sounddevice. Each stream takes sound at the speed it is played unless told otherwise."""

    def __init__(self) -> None:
        self.devices = [
            _output("Microsoft Sound Mapper - Output"),
            _output("Speakers (Realtek(R) Audio)"),
            _output("Headphones (HyperX Cloud)")]
        self.opened: list[int | None] = []
        self.heard: list[bytes] = []
        self.refuses: set[int | None] = set()
        self.fails = 0              # writes that raise
        self.instant = False        # takes everything at once, plays nothing
        self.speed = 20             # times faster than real, to keep the tests short

    def query_devices(self, idx: int | None = None, kind: str = "") -> Any:
        if idx is None and not kind:
            return self.devices
        return self.devices[REALTEK if idx is None else idx]

    def query_hostapis(self, idx: int | None = None) -> Any:
        return [{"name": "MME"}] if idx is None else {"name": "MME"}

    def RawOutputStream(self, device: int | None = None, **_: Any) -> Any:  # noqa: N802 - sounddevice's name
        if device in self.refuses:
            raise OSError("Invalid device")
        card = self

        class Stream:
            closed, active, latency = False, True, 0.2

            def start(self) -> None:
                pass

            def stop(self) -> None:
                self.active = False

            def close(self) -> None:
                self.closed = True

            def write(self, pcm: bytes) -> None:
                if card.fails:
                    card.fails -= 1
                    raise OSError("Unanticipated host error")
                if not card.instant:
                    time.sleep(len(pcm) / 2 / RATE / card.speed)
                card.heard.append(pcm)

        self.opened.append(device)
        return Stream()


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch, capsys):
    compat.activate()
    import sys

    ui = ModuleType("ui")
    ui.JarvisUI = object
    if "ui" not in sys.modules:
        monkeypatch.setitem(sys.modules, "ui", ui)
    import jarvis_live
    from core import audio_devices, reply_sound
    from core.echo import EchoGuard
    from core.kept_stream import KeptStream
    from core.viseme import VisemeStream

    card = Card()
    monkeypatch.setitem(sys.modules, "sounddevice", card)
    monkeypatch.setattr(jarvis_live, "sd", card)
    monkeypatch.setattr(audio_devices, "_platform_is", lambda: "Windows")
    monkeypatch.setattr(audio_devices, "_usable", lambda idx, kind: idx not in card.refuses)
    monkeypatch.setattr(audio_devices, "_cache", {"input": [], "output": []})
    monkeypatch.setattr(reply_sound, "FASTEST", 0.5 / card.speed)
    saved = {"name": ""}
    monkeypatch.setattr(jarvis_live, "get_output_device", lambda: saved["name"])

    import threading

    logs: list[str] = []
    j = jarvis_live.JarvisLive.__new__(jarvis_live.JarvisLive)
    j.ui = SimpleNamespace(write_log=logs.append, set_state=lambda *a: None, muted=False, push_visemes=lambda *a: None,
                           set_audio_level=lambda *a: None)
    j._speaking_lock, j._is_speaking = threading.Lock(), False
    j._spk_kept, j._spk_where, j._spk_used = KeptStream("spk"), "", None
    j._sound = reply_sound.ReplySound(RATE)
    j._visemes, j._echo = VisemeStream(), EchoGuard()
    j._out_latency, j._play_cursor, j._out_level, j._tail_until = 0.2, 0.0, 0.0, 0.0
    j._engine, j._interrupted, j._loop, j._searched = None, False, None, {}

    async def reply(pcm: bytes, whole: Any = None) -> None:
        """What the receive loop does with one reply, then time to play it."""
        for i in range(0, len(pcm), 2400):
            j._sound.made += len(pcm[i:i + 2400])
            j.audio_in_queue.put_nowait(pcm[i:i + 2400])
        j._turn_done_event.set()
        for _ in range(400):
            await asyncio.sleep(0.01)
            if not j._sound.made and j.audio_in_queue.empty():
                return

    def run(talk: Any) -> str:
        async def go() -> None:
            j._loop = asyncio.get_running_loop()
            j.audio_in_queue, j._turn_done_event = asyncio.Queue(), asyncio.Event()
            task = asyncio.create_task(j._keep_playing())
            await asyncio.sleep(0.05)
            try:
                await talk()
            finally:
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task

        capsys.readouterr()
        asyncio.run(go())
        return capsys.readouterr().out

    return SimpleNamespace(j=j, card=card, saved=saved, logs=logs, reply=reply, run=run)


def sound(seconds: float, level: int = 8000) -> bytes:
    return np.full(int(RATE * seconds), level, dtype=np.int16).tobytes()


async def nothing() -> None:
    pass


def test_a_reply_is_played_and_measured(live) -> None:
    out = live.run(lambda: live.reply(sound(1.0)))
    assert b"".join(live.card.heard) == sound(1.0)
    assert "[Audio] output device: the Windows default speaker via MME, 24000 Hz" in out
    assert "[Audio] reply: 1.0 s made, 1.0 s sent to the Windows default speaker via MME, loudest 24%" in out
    assert "no sound" not in out and not live.logs


def test_without_a_choice_the_speaker_windows_uses_now_is_opened(live) -> None:
    """PortAudio's own default is the one from when JARVIS started."""
    live.run(nothing)
    assert live.card.opened == [MAPPER]


def test_a_chosen_speaker_is_opened_and_named(live) -> None:
    live.saved["name"] = "Headphones (HyperX Cloud)"
    out = live.run(nothing)
    assert live.card.opened == [HEADSET] and "output device: Headphones (HyperX Cloud) via MME" in out
    assert "Headphones" in live.run(nothing) and live.card.opened == [HEADSET]      # a reconnect keeps it open


def test_a_speaker_that_is_gone_gives_way_to_the_default_and_comes_back(live) -> None:
    live.saved["name"] = "Headphones (HyperX Cloud)"
    headset = live.card.devices.pop()
    out = live.run(nothing)
    assert live.card.opened == [MAPPER] and "the Windows default speaker" in out
    assert any("is not there" in x for x in live.logs)
    live.card.devices.append(headset)
    live.run(nothing)
    assert live.card.opened == [MAPPER, HEADSET]


def test_a_speaker_that_will_not_open_gives_way_too(live, monkeypatch) -> None:
    from core import audio_devices

    live.saved["name"] = "Headphones (HyperX Cloud)"
    monkeypatch.setattr(audio_devices, "_usable", lambda idx, kind: True)
    live.card.refuses = {HEADSET}
    out = live.run(nothing)
    assert live.card.opened == [MAPPER] and "output device: the Windows default speaker" in out
    assert "output device: the Windows default speaker" in live.run(nothing)        # still said right later


def test_a_speaker_that_fails_is_opened_again(live) -> None:
    live.card.fails = 1

    async def talk() -> None:
        await live.reply(sound(0.2))
        await asyncio.sleep(0.6)
        await live.reply(sound(1.0))

    out = live.run(talk)
    assert "[Audio] the speaker stopped: Unanticipated host error. Opening it again" in out
    assert len(live.card.opened) == 2 and len(b"".join(live.card.heard)) >= len(sound(1.0))


def test_a_speaker_that_keeps_failing_ends_the_session(live) -> None:
    live.card.fails = 99

    async def talk() -> None:
        for _ in range(6):
            live.j.audio_in_queue.put_nowait(sound(0.05))
            await asyncio.sleep(0.6)

    live.run(talk)
    assert len(live.card.opened) == 4


def test_a_speaker_that_only_pretends_to_play_is_named(live) -> None:
    live.card.instant = True
    out = live.run(lambda: live.reply(sound(6.5)))
    assert "[Pipeline] no sound for this reply: the Windows default speaker via MME took the sound without" in out
    assert any(x.startswith("ERR: No sound for this reply") for x in live.logs)


def test_a_voice_that_makes_silence_is_named(live) -> None:
    assert "no sound for this reply: the voice made only silence" in live.run(lambda: live.reply(sound(1.0, 0)))


def test_sound_thrown_away_before_the_speaker_is_named(live) -> None:
    async def talk() -> None:
        live.j._sound.lost(len(sound(3)), "the interruption before it was still in effect")
        live.j._turn_done_event.set()
        await asyncio.sleep(0.4)

    out = live.run(talk)
    assert "3.0 s made, 0.0 s sent" in out
    assert "no sound for this reply: the interruption before it was still in effect" in out


def test_a_reply_the_user_cut_off_is_no_fault(live) -> None:
    async def talk() -> None:
        live.j._sound.made += len(sound(9))
        live.j.audio_in_queue.put_nowait(sound(0.1))
        await asyncio.sleep(0.05)
        live.j.interrupt()
        live.j._turn_done_event.set()
        await asyncio.sleep(0.4)

    assert "no sound" not in live.run(talk)


def test_the_test_sound_goes_the_way_of_the_replies(live) -> None:
    from core import audio_devices

    where = []

    async def talk() -> None:
        where.append(live.j.test_speaker())
        await asyncio.sleep(0.5)

    assert "no sound" not in live.run(talk)
    assert where == ["the Windows default speaker via MME"]
    assert b"".join(live.card.heard) == audio_devices.tone()


def test_the_panels_test_sound_names_the_speaker(monkeypatch: pytest.MonkeyPatch) -> None:
    compat.activate()
    from core import audio_devices
    from memory import config_manager as cm

    from jarvis.engine import lviii

    cls = next(c for c in vars(lviii).values() if isinstance(c, type) and "publish_voice" in vars(c))
    panel = cls.__new__(cls)
    shown: list[Any] = []
    monkeypatch.setattr(cls, "publish_voice", lambda self, note="", test=None, refresh=False: shown.append(test))
    monkeypatch.setattr(cm, "get_output_device", lambda: "")
    monkeypatch.setattr(audio_devices, "play_tone", lambda name: {"ok": True, "verdict": f"direct to {name}"})
    panel.live = SimpleNamespace(ui=None, test_speaker=lambda: "Speakers via MME")
    panel.voice({"type": "voice.test", "what": "output", "device": ""})
    panel.voice({"type": "voice.test", "what": "output", "device": "Headphones"})      # picked, not saved yet
    assert [t["verdict"] for t in shown] == ["Tone sent to Speakers via MME. Did you hear it?", "direct to Headphones"]


def test_devices_are_looked_up_once_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    compat.activate()
    import threading

    from core import audio_devices

    looks = []

    def look() -> dict[str, list[str]]:
        looks.append(1)
        time.sleep(0.1)
        return {"input": ["mic"], "output": ["speaker"]}

    monkeypatch.setattr(audio_devices, "_query", look)
    monkeypatch.setattr(audio_devices, "_cache", None)
    asks = [threading.Thread(target=audio_devices.list_devices, args=("output",)) for _ in range(3)]
    for t in asks:
        t.start()
    for t in asks:
        t.join()
    assert looks == [1]
