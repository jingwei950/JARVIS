"""Check the parts of JARVIS only a real machine has: run on the MacBook Air.

    cd ~/side-project/JARVIS && source .venv/bin/activate
    python scripts/verify_air.py              # everything except the camera
    python scripts/verify_air.py --camera     # also grab one camera frame (the light blinks)

The cloud checks (pytest, the module sweep, Live fault injection, HUD tour) run every
module against fakes. This one talks to the real things, briefly and without changing
anything: the microphone and speaker open, the Live model answers one text turn with your
key, a background model answers, Ollama is up with the model you chose, the Claude CLI
runs, the wake word model is on disk, and (with --camera) a camera gives a frame.

Nothing is spoken out loud (the speaker gets silence), nothing is saved, and your key is
never printed. Close the running JARVIS first if it holds the microphone exclusively.
Exit code 1 when a check that is set up fails; things you have not set up are SKIP.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis import compat  # noqa: E402

compat.activate()

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
results: list[tuple[str, str, str]] = []


def check(name: str) -> Callable[[Callable[[], tuple[str, str]]], Callable[[], None]]:
    def wrap(fn: Callable[[], tuple[str, str]]) -> Callable[[], None]:
        def run() -> None:
            t0 = time.monotonic()
            try:
                status, detail = fn()
            except Exception as e:  # noqa: BLE001
                status, detail = FAIL, f"{type(e).__name__}: {e}"
            results.append((name, status, f"{detail} ({time.monotonic() - t0:.1f}s)"))
            print(f"  {status}  {name:<22} {results[-1][2]}", flush=True)

        return run

    return wrap


@check("microphone")
def mic() -> tuple[str, str]:
    import numpy as np
    import sounddevice as sd
    from core import audio_devices
    from memory.config_manager import get_input_device

    name = get_input_device()
    dev = audio_devices.resolve(name, "input")
    frames: list[float] = []
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", device=dev,
                        callback=lambda d, *_: frames.append(float(np.abs(d).mean()))):
        time.sleep(1.5)
    if not frames:
        return FAIL, f"'{name or 'default'}' opened but sent no audio"
    return PASS, f"'{name or 'default'}', {len(frames)} blocks, level {max(frames):.0f}"


@check("speaker")
def speaker() -> tuple[str, str]:
    import sounddevice as sd
    from core import audio_devices
    from memory.config_manager import get_output_device

    name = get_output_device()
    dev = audio_devices.resolve(name, "output")
    with sd.RawOutputStream(samplerate=24000, channels=1, dtype="int16", device=dev) as st:
        st.write(b"\x00\x00" * 2400)  # 0.1 s of silence
        latency = st.latency
    return PASS, f"'{name or 'default'}', latency {latency * 1000:.0f} ms"


@check("gemini live")
def live() -> tuple[str, str]:
    from core import gemini
    from google import genai
    from google.genai import types

    key = gemini.api_key()
    if not key:
        return SKIP, "no Gemini key"
    model = gemini.live_model()

    async def turn() -> str:
        client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
        cfg = types.LiveConnectConfig(response_modalities=["AUDIO"],
                                      output_audio_transcription=types.AudioTranscriptionConfig())
        async with client.aio.live.connect(model=model, config=cfg) as s:
            await s.send_client_content(turns={"role": "user", "parts": [{"text": "Reply with one word: ready."}]},
                                        turn_complete=True)
            got = 0
            async for r in s.receive():
                got += len(r.data or b"")
                sc = r.server_content
                if sc is not None and sc.turn_complete:
                    break
            return f"{got:,} bytes of audio"

    out = asyncio.run(asyncio.wait_for(turn(), 25))
    return PASS, f"{model.split('/')[-1]} answered, {out}"


@check("background model")
def background() -> tuple[str, str]:
    from core import gemini

    policy = gemini.background_policy()
    if policy == "gemini" and not gemini.api_key():
        return SKIP, "no Gemini key and no background service"
    reply = gemini.text("Reply with the single word OK.", default="")
    if not reply:
        return FAIL, f"no model on the ladder answered (policy: {policy})"
    return PASS, f"answered ({policy}): {reply.strip()[:30]!r}"


@check("ollama")
def ollama() -> tuple[str, str]:
    from memory.config_manager import get_provider_config, get_sidecar_provider

    pid = get_sidecar_provider() or ""
    cfg = get_provider_config(pid) if pid else {}
    base = str(cfg.get("base_url") or "")
    if "ollama" not in pid and "11434" not in base:
        return SKIP, "no Ollama background service set"
    root = base.split("/v1")[0] or "http://127.0.0.1:11434"
    with urllib.request.urlopen(f"{root}/api/tags", timeout=5) as r:
        names = [m["name"] for m in json.load(r).get("models", [])]
    want = str(cfg.get("model") or "")
    if want and want not in names:
        return FAIL, f"Ollama is up but has no {want!r} (has {', '.join(names) or 'nothing'})"
    return PASS, f"up at {root}, {want or 'no model chosen'} present"


@check("claude cli")
def claude() -> tuple[str, str]:
    from actions import ask_claude

    exe = ask_claude.find_claude()
    if not exe:
        return SKIP, "Claude Code CLI not found (ask_claude needs it)"
    out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
    if out.returncode:
        return FAIL, (out.stderr or out.stdout).strip()[:120]
    return PASS, f"{exe} {out.stdout.strip()[:40]}"


@check("wake word")
def wake() -> tuple[str, str]:
    from core import wake_word
    from memory.config_manager import get_wake_word_enabled

    if not get_wake_word_enabled():
        return SKIP, "wake word is off"
    return (PASS, "model ready") if wake_word.is_ready() else (FAIL, "on, but the model is not downloaded")


@check("camera")
def camera() -> tuple[str, str]:
    if "--camera" not in sys.argv:
        return SKIP, "pass --camera to grab one frame"
    from core import cameras

    cams = cameras.list_cameras()
    if not cams:
        return FAIL, "no camera found"
    cap = cameras.open_index(cams[0]["index"])
    try:
        ok, frame = cap.read()
    finally:
        cap.release()
    if not ok or frame is None:
        return FAIL, f"{cams[0]['name']} opened but gave no picture (camera permission?)"
    return PASS, f"{cams[0]['name']}: {frame.shape[1]}x{frame.shape[0]}"


@check("tools")
def tools() -> tuple[str, str]:
    for exe in ("osascript", "open"):
        if not shutil.which(exe):
            return FAIL, f"{exe} missing (macOS tools drive apps and settings with it)"
    return PASS, "osascript and open present"


def main() -> int:
    print("JARVIS on this machine: real devices and services")
    for fn in (mic, speaker, live, background, ollama, claude, wake, camera, tools):
        fn()
    bad = [r for r in results if r[1] == FAIL]
    print(f"{sum(r[1] == PASS for r in results)} passed, {len(bad)} failed, "
          f"{sum(r[1] == SKIP for r in results)} skipped")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
