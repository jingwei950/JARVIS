"""
Qwen3-TTS — a voice described in words, running on this computer's NVIDIA GPU.

WHY IT IS HERE
    Piper is fast and small but has one voice per language and none of them
    sound like a butler. Qwen3-TTS (Alibaba Qwen, Apache-2.0) builds a voice
    from a plain description — "calm, dry-witted British butler" — and that one
    voice speaks English, Chinese and eight other languages.

    It runs through `faster-qwen3-tts` (MIT), not the official `qwen-tts`
    package, because the official one returns a whole clip at once. The faster
    package streams: the first audio arrives in roughly 0.2-0.5 s on a recent
    GeForce card instead of after the whole sentence is made.

ONE VOICE, NOT A NEW ONE EVERY SENTENCE
    The VoiceDesign model invents the voice again on every call, so sentence two
    can sound like a cousin of sentence one. So by default this file uses the
    VoiceDesign model ONCE to record a short reference line in the described
    voice, saves it, unloads that model, and then speaks everything with the
    Base model cloning that reference. Same "person" every time, and only one
    model on the GPU while talking.

    Changing the description records a new reference (the file is named after
    the description), so editing the voice in the ENGINE tab just works.

    The voice is designed from words. It is an original voice, not a copy of
    any real actor's.

INTERRUPTING
    Generation runs on one worker thread. When the pipeline stops listening to
    `speak()` (the user talked over it, or the turn was cancelled) a flag is set
    and the worker stops at the next chunk, so the GPU is free for the next turn
    instead of finishing a sentence nobody will hear.

INSTALL (Windows, NVIDIA)
    50-series cards need the CUDA 12.8 build of PyTorch, and a plain
    `pip install faster-qwen3-tts` pulls the CPU build on Windows. So there is
    no one-click INSTALL button; `probe()` prints the two commands instead.
"""
from __future__ import annotations

import asyncio
import gc
import hashlib
import os
import platform
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from typing import AsyncIterator

from jarvis.engines import memory, route

from . import audio
from .base import DEFAULT_CAPS, Field

BASE_MODELS = (
    "Qwen/Qwen3-TTS-12Hz-1.7B-Base",    # best quality, about 4-6 GB of VRAM
    "Qwen/Qwen3-TTS-12Hz-0.6B-Base",    # lighter, leaves more room for the LLM
)
BASE_LABELS = ("1.7B, best voice", "0.6B, lighter")
DESIGN_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"

BUTLER = (
    "Male, mid-forties, smooth baritone. Refined Received Pronunciation British "
    "accent. Calm, measured and unhurried, with crisp, precise diction. Warm but "
    "reserved, like an impeccably trained English butler: polite, composed, "
    "quietly confident, with a faint dry, understated wit. Even pitch with gentle "
    "falling endings. Close-mic, clean studio sound, no reverb."
)

# What the reference recording says. Long enough (about 8 s) for the clone to
# pick up the voice's timbre and pacing, short enough to make in a few seconds.
REF_LINE = (
    "Good evening. Your calendar is clear, the coffee is fresh, and I have taken "
    "the liberty of muting your notifications. Shall I begin the briefing?"
)

# Whisper's language codes -> the names Qwen3-TTS takes. Anything else is left
# to the model ("Auto"), which reads the language from the text.
_LANGUAGES = {
    "en": "English", "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
    "de": "German", "fr": "French", "ru": "Russian", "pt": "Portuguese",
    "es": "Spanish", "it": "Italian",
}

# Qwen's code (qwen-tts-hf, released with transformers 5.15/5.16) breaks on
# newer transformers, and faster-qwen3-tts allows any 5.x, so pip picks one:
#   5.17+  weight init takes "default" RoPE from the registry, where Qwen's
#          patch put a function that reads config.rope_theta, which MimiConfig
#          lacks: AttributeError 'MimiConfig' object has no attribute 'rope_theta'
#   5.21+  MimiModel.upsample becomes a read-only property and Qwen's encoder
#          sets it to None: "property 'upsample' ... has no setter"
# Both seen on the first real run (Windows, RTX 5070 Ti).
TRANSFORMERS_PIN = "transformers>=5.15.1,<5.17"
_TRANSFORMERS_BROKEN_FROM = (5, 17)

INSTALL_HINT = (
    "pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128"
    f'  then  pip install faster-qwen3-tts "{TRANSFORMERS_PIN}"'
)

# Every GPU call goes through this one thread: CUDA graphs are captured on it,
# two sentences never fight for the card, and nothing here blocks the event loop.
_EXEC = ThreadPoolExecutor(max_workers=1, thread_name_prefix="qwen3-tts")
_models: dict[str, object] = {}
_END = object()
# Spoken once in silence after loading, to see how much more the card has to hold while the voice speaks.
# Longer than the 25 frames (2 s) after which the decoder's work stops growing.
REHEARSAL = "Good evening. All systems are ready, and I am at your service whenever you need me."


def language_name(code: str) -> str:
    """"en" / "en-US" / "zh_CN" -> "English" / "Chinese"; unknown -> "Auto"."""
    short = (code or "").replace("_", "-").split("-")[0].lower()
    return _LANGUAGES.get(short, "Auto")


def _voice_dir() -> Path:
    """Where reference recordings live: next to this file when it is writable,
    else the user's data folder (same rule as Piper's voices)."""
    here = Path(__file__).resolve().parent / "voices" / "qwen3"
    try:
        here.mkdir(parents=True, exist_ok=True)
        probe = here / ".writable"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return here
    except Exception:
        pass
    system = platform.system()
    if system == "Windows":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif system == "Darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    out = root / "MarkAssistant" / "qwen3-voices"
    out.mkdir(parents=True, exist_ok=True)
    return out


def reference_path(description: str) -> Path:
    """The reference recording for one description. Named by a hash of the
    words, so a new description means a new recording and an old one is reused."""
    digest = hashlib.sha1((description or "").strip().encode("utf-8")).hexdigest()[:12]
    return _voice_dir() / f"voice-{digest}.wav"


def _write_wav(path: Path, samples, rate: int) -> None:
    tmp = path.with_suffix(".partial")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(audio.to_pcm16(samples))
    os.replace(tmp, path)


def transformers_problem(version: str) -> str:
    """Why this transformers version cannot load Qwen3-TTS, or "" when it can."""
    try:
        major, minor = (int(p) for p in version.split(".")[:2])
    except ValueError:
        return ""
    if (major, minor) >= _TRANSFORMERS_BROKEN_FROM:
        return (f"transformers {version} cannot load Qwen3-TTS. "
                f'Fix: pip install "{TRANSFORMERS_PIN}", then restart JARVIS.')
    return ""


def _check_transformers() -> None:
    try:
        from importlib.metadata import version
        problem = transformers_problem(version("transformers"))
    except Exception:
        return
    if problem:
        raise RuntimeError(problem)


def _from_disk(cls, name: str):
    """The voice from the files that were downloaded before, or None. By its name, huggingface.co is asked about
    every file first, on every start: 8 s on the PC, and longer without internet."""
    try:
        from huggingface_hub import snapshot_download
        folder = snapshot_download(name, local_files_only=True)
    except Exception:       # not downloaded yet
        return None
    try:
        return cls.from_pretrained(folder)
    except Exception as e:
        if _card_is_full(e):
            raise
        print(f"[Pipeline] the voice on disk is not complete ({str(e)[:120]}): asking huggingface.co", flush=True)
        return None


def _load(name: str):
    """Load (once) and warm a model. Runs on the worker thread only."""
    if name in _models:
        return _models[name]
    _check_transformers()
    from faster_qwen3_tts import FasterQwen3TTS

    model = _from_disk(FasterQwen3TTS, name) or FasterQwen3TTS.from_pretrained(name)
    model.warmup()
    _models[name] = model
    return model


def _unload(name: str) -> None:
    """Drop a model and give its VRAM back, so the LLM keeps the room."""
    if _models.pop(name, None) is None:
        return
    _release()


def _release() -> None:
    """Give back the graphics memory PyTorch keeps for later. Safe beside captured CUDA graphs: PyTorch frees
    only blocks nothing uses, and never the private pool of a graph that still exists."""
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass


def release() -> None:
    """Another voice was chosen: give the card back. After the sentence being spoken."""
    def drop() -> None:
        for name in list(_models):
            _unload(name)

    _EXEC.submit(drop).result(30)


def _card_is_full(e: BaseException) -> bool:
    return type(e).__name__ == "OutOfMemoryError" or "out of memory" in str(e).lower()


def wanted_model(cfg: dict) -> str:
    """The one model these settings keep on the card."""
    tts = Qwen3TTS(cfg)
    return tts.model_name if tts.consistent else DESIGN_MODEL


def _say_memory(when: str) -> None:
    try:
        import torch
        print(memory.voice_line(when, torch.cuda.memory_allocated(), torch.cuda.memory_reserved()), flush=True)
    except Exception:
        pass


class Qwen3TTS:
    def __init__(self, cfg: dict):
        self.description = (cfg.get("voice") or "").strip() or BUTLER
        self.model_name = (cfg.get("model") or BASE_MODELS[0]).strip()
        self.consistent = str(cfg.get("consistent", "1")) not in ("", "0", "False", "false")
        self.chunk_size = max(1, int(_num(cfg.get("chunk_size"), 4)))
        self.caps = dict(DEFAULT_CAPS)
        self.caps["audio_out"] = True
        self._log = cfg.get("log") or (lambda m: None)

    # -- worker-thread side ---------------------------------------------------
    def _reference(self) -> Path:
        """Record the described voice once, then reuse the file."""
        ref = reference_path(self.description)
        if ref.exists():
            return ref
        self._log("SYS: designing the voice from its description (once)")
        t0 = time.monotonic()
        model = _load(DESIGN_MODEL)
        wavs, rate = model.generate_voice_design(
            text=REF_LINE, instruct=self.description, language="English")
        _write_wav(ref, wavs[0], rate)
        del model                       # or it outlives the unloading
        _unload(DESIGN_MODEL)
        self._log(f"SYS: voice designed in {time.monotonic() - t0:.1f}s ({ref.name})")
        return ref

    def _prepare(self) -> None:
        if self.consistent:
            self._reference()
            _load(self.model_name)
        else:
            _load(DESIGN_MODEL)

    def _prepare_alone(self) -> None:
        """For the voice in use: a model from another choice or a TEST would only hold memory, and so would
        what loading and warming up left behind. Windows counts both towards the commit limit."""
        wanted = self.model_name if self.consistent else DESIGN_MODEL
        fresh = wanted not in _models
        for name in set(_models) - {wanted}:        # first, or both have to fit
            _unload(name)
        self._prepare()
        if fresh:
            _say_memory("before clean-up")
            _release()
            self._rehearse()
            self._note_what_it_holds()
            _say_memory("ready")

    @staticmethod
    def _note_what_it_holds() -> None:
        try:
            import torch
            route.voice_holds["qwen3_tts"] = torch.cuda.memory_reserved()
        except Exception:
            pass

    def _rehearse(self) -> None:
        """Measure what speaking takes on top, so that the language model leaves it free."""
        try:
            import torch
            idle = torch.cuda.memory_reserved()
            torch.cuda.reset_peak_memory_stats()
        except Exception:
            return
        out: list = []
        self._generate(REHEARSAL, "English", out.append, threading.Event())
        needs = max(0, torch.cuda.max_memory_reserved() - idle)
        _release()
        if any(isinstance(x, BaseException) for x in out) or not any(isinstance(x, bytes) for x in out):
            return                      # not measured: more is kept free instead
        route.voice_needs["qwen3_tts"] = needs
        print(f"[Engines] voice: speaking takes {needs / 1e9:.1f} GB more on the graphics card", flush=True)

    def _stream(self, text: str, language: str):
        """The model's chunk generator for one sentence."""
        if self.consistent:
            ref = self._reference()
            model = _load(self.model_name)
            return model.generate_voice_clone_streaming(
                text=text, language=language, ref_audio=str(ref), ref_text=REF_LINE,
                chunk_size=self.chunk_size)
        model = _load(DESIGN_MODEL)
        return model.generate_voice_design_streaming(
            text=text, instruct=self.description, language=language,
            chunk_size=self.chunk_size)

    def _say(self, text: str, language: str, put, stop: threading.Event) -> None:
        gen = self._stream(text, language)
        try:
            for samples, rate, _timing in gen:
                if stop.is_set():
                    break
                pcm = audio.resample(audio.to_pcm16(samples), int(rate), audio.SPEAKER_RATE)
                if pcm:
                    put(pcm)
        finally:
            close = getattr(gen, "close", None)
            if close:
                close()

    def _generate(self, text: str, language: str, put, stop: threading.Event) -> None:
        heard = []

        def sound(pcm) -> None:
            heard.append(True)
            put(pcm)

        try:
            again = False
            try:
                self._say(text, language, sound, stop)
            except Exception as e:
                # Once more with the room this process can free itself, unless half the sentence was heard.
                if not _card_is_full(e) or heard or stop.is_set():
                    raise
                again = True
            if again:                   # outside the handler, which keeps the failed try's tensors alive
                print("[Pipeline] the graphics card is full: trying the sentence once more", flush=True)
                _release()
                self._say(text, language, sound, stop)
        except BaseException as e:  # noqa: BLE001 - handed to the event loop, re-raised there
            put(e)
        finally:
            put(_END)

    # -- the contract ---------------------------------------------------------
    async def warmup(self, log=None) -> None:
        """Download, design the voice and capture CUDA graphs before anyone speaks."""
        if log:
            self._log = log
        try:
            t0 = time.monotonic()
            route.voice.setdefault("qwen3_tts", "loading")
            await asyncio.get_running_loop().run_in_executor(_EXEC, self._prepare_alone)
            route.voice["qwen3_tts"] = "ready"
            self._log(f"SYS: Qwen3 voice ready in {time.monotonic() - t0:.1f}s")
        except Exception as e:
            route.voice["qwen3_tts"] = "failed"
            self._log(f"SYS: Qwen3 voice not ready - {type(e).__name__}: {str(e)[:120]}")

    async def speak(self, text: str, voice: str = "",
                    language: str = "") -> AsyncIterator[bytes]:
        """24 kHz mono PCM, streamed while each sentence is generated."""
        lang = language_name(language)
        loop = asyncio.get_running_loop()
        for sentence in _split(text):
            queue: asyncio.Queue = asyncio.Queue()
            stop = threading.Event()

            def put(item, _q=queue):
                loop.call_soon_threadsafe(_q.put_nowait, item)

            loop.run_in_executor(_EXEC, self._generate, sentence, lang, put, stop)
            try:
                while True:
                    item = await queue.get()
                    if item is _END:
                        break
                    if isinstance(item, BaseException):
                        raise RuntimeError(f"{type(item).__name__}: {item}") from item
                    for piece in audio.chunk(item):
                        yield piece
            finally:
                # Normal end, an error, or the listener went away (interrupt):
                # either way the worker should stop making sound.
                stop.set()

    # -- for the panel --------------------------------------------------------
    def probe(self) -> tuple[bool, str]:
        if not _installed():
            return False, f"Not installed. Run: {INSTALL_HINT}"
        try:
            import torch
            if not torch.cuda.is_available():
                return False, ("PyTorch cannot see an NVIDIA GPU. Install the CUDA build: "
                               f"{INSTALL_HINT}, and update the NVIDIA driver.")
            gpu = torch.cuda.get_device_name(0)
        except Exception as e:
            return False, f"{type(e).__name__}: {str(e)[:120]}"
        try:
            t0 = time.monotonic()
            _EXEC.submit(self._prepare).result()
            items: list = []
            _EXEC.submit(self._generate, "Test.", "English", items.append, threading.Event()).result()
            errors = [i for i in items if isinstance(i, BaseException)]
            if errors:
                raise errors[0]
            pieces = [i for i in items if isinstance(i, bytes)]
            took = time.monotonic() - t0
        except Exception as e:
            return False, f"{type(e).__name__}: {str(e)[:120]}"
        secs = sum(len(p) for p in pieces) / float(audio.SPEAKER_RATE * audio.SAMPLE_WIDTH)
        return True, f"Ready on {gpu} in {took:.1f}s, {secs:.1f}s of test audio"


def _num(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _split(text: str, max_chars: int = 300) -> list[str]:
    from .tts_system import _split as _shared
    return _shared(text, max_chars)


def _make(cfg: dict) -> Qwen3TTS:
    return Qwen3TTS(cfg)


PROVIDER = {
    "id": "qwen3_tts",
    "kind": "tts",
    "label": "Qwen3-TTS",
    "hint": "A voice designed from a description, on this computer's NVIDIA GPU",
    "requires": ("faster_qwen3_tts",),
    "catalog": (
        {"id": "qwen3_tts", "label": "Qwen3-TTS (on this computer)",
         "note": "free - private - NVIDIA GPU - English, Chinese and 8 more",
         "local": True, "values": {}},
    ),
    "needs": (
        Field("voice", "Voice description", default=BUTLER, required=False,
              hint="Describe the voice in words; changing it designs a new one"),
        Field("model", "Model", kind="choice", choices=BASE_MODELS, labels=BASE_LABELS,
              default=BASE_MODELS[0], required=False,
              hint="0.6B uses less VRAM, leaving more for the language model. The voice stays the same"),
        Field("consistent", "Keep one consistent voice", kind="bool", default="1",
              required=False, advanced=True,
              hint="Off = design the voice fresh each sentence (it will drift)"),
        Field("chunk_size", "Chunk size", kind="number", default=4, required=False,
              advanced=True, hint="Smaller = first sound sooner, more GPU overhead"),
    ),
    "caps": {"audio_out": True},
    "factory": _make,
}


def available() -> bool:
    return _installed()


def _installed() -> bool:
    try:
        return find_spec("faster_qwen3_tts") is not None
    except (ImportError, ValueError):
        return False


def choices_for(field_key: str) -> tuple:
    return BASE_MODELS if field_key == "model" else ()

