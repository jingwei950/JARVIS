"""Magnitude: the local model server (magnitude.dev). It splits models too big for the graphics card
across GPU, RAM and SSD, and answers on an OpenAI-style address like Ollama does.

JARVIS runs the official installer (no administrator rights), starts `magnitude serve` as its own
helper, and asks everything else through the CLI's `--json` output.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

import httpx

from .process import WINDOWS, EngineError, Helper, run

ROOT_URL = "http://127.0.0.1:10100"
BASE_URL = f"{ROOT_URL}/inference/v1"
DATA = Path.home() / ".magnitude"

# Magnitude takes its reserve off the memory that is free at that moment. So it is what the voice still needs:
# all of Whisper and Qwen3-TTS before they are loaded, a small margin once they are (or don't use the card).
VRAM_FOR_VOICE = 5 * 1024**3
VRAM_MARGIN = 1024**3        # without such a voice
VOICE_MARGIN = 500 * 10**6   # on top of what the voice was measured to need
VOICE_SPEAKS = 2 * 10**9     # what a voice needs to speak, until it has been measured
# A voice reply waits on the model, so an idle one stays loaded longer than Magnitude's default hour.
IDLE_MINUTES = 240
# Never fill the disk to the brim: Windows and the page file need room.
DISK_HEADROOM = 15_000_000_000
# Below this many tokens a second, speech runs out of text to say.
VOICE_TOKENS_PER_S = 20.0

helper = Helper("Magnitude", f"{ROOT_URL}/health")


def find() -> str | None:
    env = os.environ.get("JARVIS_MAGNITUDE_BIN", "").strip()
    if env:
        return env if Path(env).is_file() else None
    if WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        installed = local / "Programs" / "Magnitude CLI" / "magnitude.exe"
    else:
        installed = DATA / "bin" / "magnitude"
    # The installer changes PATH only for programs started after it, so its own folder comes first.
    return str(installed) if installed.is_file() else shutil.which("magnitude")


def require() -> str:
    exe = find()
    if not exe:
        raise EngineError("Magnitude is not installed yet.")
    return exe


def version() -> str:
    exe = find()
    return run([exe, "--version"], 30).strip() if exe else ""


def install() -> None:
    """The official CLI-only installer: it checks the download's signature and needs no admin rights."""
    if WINDOWS:
        ps = shutil.which("powershell") or "powershell"
        cmd = [ps, "-NoProfile", "-NonInteractive", "-Command",
               "$ErrorActionPreference='Stop'; irm https://magnitude.dev/install.ps1 | iex"]
    else:
        cmd = ["sh", "-c", "curl -fsSL https://magnitude.dev/install.sh | sh"]
    run(cmd, 30 * 60)
    require()


def configure() -> None:
    """Keep a voice model loaded between questions, unless the user chose their own time."""
    path = DATA / "config.json"
    try:
        conf = json.loads(path.read_text("utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return  # not ours to repair
    if not isinstance(conf, dict) or "modelIdleTimeoutMinutes" in conf:
        return
    conf["modelIdleTimeoutMinutes"] = IDLE_MINUTES
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("config.json.jarvis-tmp")
    tmp.write_text(json.dumps(conf, indent=2), "utf-8")
    os.replace(tmp, path)


def start(cancelled=lambda: False) -> None:
    if helper.healthy():
        return      # the user's own, or already ours: its settings are not touched
    configure()
    helper.start([require(), "serve"], env={**os.environ, "MAGNITUDE_PORT": "10100"}, timeout=120,
                 cancelled=cancelled)


def pin() -> None:
    """Stay on the installed release: an update restarts the server, which would cut JARVIS off."""
    run([require(), "update", "pin"], 60)


def cli(*args: str, timeout: float = 60) -> dict[str, Any]:
    """A CLI command's JSON answer. Its errors are JSON too, with a message written for people."""
    try:
        return json.loads(run([require(), *args, "--json"], timeout))
    except ValueError as e:
        raise EngineError(f"Magnitude's answer to '{args[0]}' could not be read") from e
    except EngineError as e:
        try:
            message = json.loads(e.output[e.output.index("{"):])["error"]["message"]
        except (ValueError, KeyError, TypeError):
            raise e from None
        raise EngineError(f"Magnitude: {message}") from e


def limits() -> tuple[int | None, int]:
    """(bytes kept free on the graphics card, the most RAM Magnitude may hold), 0 for no limit. The first is None
    when there are limits of another kind, which only the user can have set."""
    said = cli("memory", "show")
    found = {k: v for k, v in (said.get("limits") or {}).items() if v}
    host, vram = found.pop("host", {}), found.pop("vram", {})
    ram = int(host.get("maxBytes") or 0)
    if found or set(host) - {"maxBytes"} or set(vram) - {"reserveBytes"}:
        return None, ram
    return int(vram.get("reserveBytes") or 0), ram


def is_size(count: int | None, size: str) -> bool:
    """Whether a number of bytes is this "5G", counted in thousands or in 1024s."""
    n = int(size[:-1] or 0) if size else 0
    return bool(n) and count in (n * 1000**3, n * 1024**3)


GIB = 1024**3
STEP = 64 * 1024**2
# Added to every limit JARVIS sets. Nobody types such a number, so a limit without it is the user's.
MARK = 7411


def marked(size: int) -> str:
    """This many bytes, rounded up, as a limit of JARVIS's own."""
    return str(-(-size // STEP) * STEP + MARK)


def set_by_jarvis(size: int | None) -> bool:
    return bool(size) and size % STEP == MARK


def set_limits(vram: str = "", ram: str = "") -> None:
    """Magnitude stops the model in memory for this, along with any reply it is giving."""
    flags = [x for flag, size in (("--vram-reserve", vram), ("--ram-max", ram)) if size for x in (flag, size)]
    cli("memory", "set", *flags, timeout=120)


def reset_limits() -> None:
    """Every memory limit back to Magnitude's own. It stops the model in memory for this."""
    cli("memory", "reset", timeout=120)


# --- models ------------------------------------------------------------------------------------


def _tag(d: Any) -> str:
    return str(d.get("_tag") or "") if isinstance(d, dict) else ""


def _speed(assessment: dict[str, Any]) -> float | None:
    perf = (assessment.get("residency") or {}).get("performance") or {}
    samples = perf.get("samples") or []
    return round(float(samples[0]["estimatedTokensPerSecond"]), 1) if _tag(perf) == "Estimated" and samples else None


def _smart(explore: dict[str, Any]) -> float | None:
    """A plain percentage in Magnitude 0.3.45; other shapes wrap it in {"percent": n}."""
    score = explore.get("intelligence")
    return score.get("percent") if isinstance(score, dict) else score


def _ram_need(assessment: dict[str, Any]) -> int:
    """RAM a model must have: its weights there, the conversation and the rest. Not the spare RAM that Magnitude
    fills with more of the model when it may."""
    memory = assessment.get("memory") or {}
    place = assessment.get("placement") or {}
    return int(memory.get("requiredSystemMemoryBytes") or place.get("hostBytes") or 0)


def _short_of_ram_only(assessment: dict[str, Any]) -> int:
    """For a model that doesn't fit: the RAM it needs when nothing else is short, else 0."""
    needs = 0
    for d in assessment.get("memoryDomains") or []:
        if d.get("memoryDomainId") == "system":
            needs = int(d.get("requiredBytes") or 0)
        elif int(d.get("remainingBytes") or 0) < 0:
            return 0
    return needs


def _failure(f: dict[str, Any]) -> str:
    known = {
        "Interrupted": "the download was interrupted", "NetworkUnavailable": "there was no network",
        "InsufficientDiskSpace": "there is not enough disk space", "CorruptDownload": "the download was damaged",
        "HuggingFaceAccessRequired": "Hugging Face needs you to sign in for this model",
    }
    if _tag(f) == "MemoryShortage":
        return _shortage(f)
    return known.get(_tag(f)) or str(f.get("message") or _tag(f) or "unknown reason")


def _lack(f: dict[str, Any]) -> dict[str, Any] | None:
    """The numbers of a memory shortage in GB, from its fields or else from the sentence."""
    said, lack = str(f.get("message") or ""), f.get("shortage") or {}
    if lack.get("requiredBytes"):
        needs, free = lack["requiredBytes"] / 1e9, (lack.get("availableBytes") or 0) / 1e9
    else:
        found = re.search(r"needs ([\d.]+) ?GB.*?([\d.]+) ?GB[^.]* is available", said)
        if not found:
            return None
        needs, free = float(found[1]), float(found[2])
    return {"needs": round(needs, 1), "free": round(free, 1),
            "card": lack.get("domain") == "gpu_memory" or "VRAM" in said,
            "ram": lack.get("domain") == "system_memory" or "system memory" in said,
            "disk": lack.get("domain") == "storage" or "enough storage" in said}


def _shortage(f: dict[str, Any]) -> str:
    """Magnitude's own words, with its numbers: some versions keep those apart from the sentence."""
    said = str(f.get("message") or "Not enough memory right now.").strip()
    lack = f.get("shortage") or {}
    if any(c.isdigit() for c in said) or not lack.get("requiredBytes"):
        return said
    return (f"{said} This model needs {lack['requiredBytes'] / 1e9:.1f} GB and "
            f"{(lack.get('availableBytes') or 0) / 1e9:.1f} GB is available.")


def row(model: dict[str, Any]) -> dict[str, Any]:
    """One model, as the HUD shows it, from Magnitude's own description."""
    look, explore = model.get("presentation") or {}, model.get("explore") or {}
    serving, state = model.get("servingState") or {}, model.get("acquisitionState") or {}
    assessment = serving.get("assessment") or {}
    place = assessment.get("placement") or {}
    fits = _tag(assessment) == "Fits"
    if not fits:
        where = ""
    elif place.get("diskBytes") or place.get("lookupDiskBytes"):
        where = "ssd"
    else:
        where = "ram" if place.get("hostBytes") else "gpu"
    out = {
        "id": str(model.get("modelId") or ""), "name": str(look.get("displayName") or model.get("modelId") or ""),
        "quant": str(look.get("variantLabel") or ""), "license": str(look.get("license") or ""),
        "size": int(model.get("storageBytes") or 0),
        "ram": _ram_need(assessment) if fits else int(model.get("storageBytes") or 0),
        "card": int(place.get("deviceBytes") or 0) if fits else 0,
        "ram_only": 0 if fits else _short_of_ram_only(assessment), "smart": _smart(explore),
        "fits": fits, "checking": _tag(serving) == "Assessing", "where": where,
        "tps": _speed(assessment) if fits else None,
        "context": int((assessment.get("served") or {}).get("contextLength") or 0),
        "experts": "activeParameters" in (explore.get("parameterization") or {}),
        "params": int((explore.get("parameterization") or {}).get("totalParameters") or 0),
        "installed": "installation" in state and _tag(state) != "Unavailable",
        "loaded": _tag(state.get("residencyState")) == "Ready",
        "in_memory": _tag(state.get("residencyState")) in ("Requested", "Loading", "Ready", "Stopping"),
        "holds": _holds(state.get("residencyState") or {}),
        "progress": None, "error": "", "load_error": "", "lack": None, "stage": "", "fraction": None,
        "state": " ".join(filter(None, (_tag(state.get("residencyState")),
                                        str((state.get("residencyState") or {}).get("reason") or "")))),
        "from_ollama": _tag((model.get("origin") or {}).get("source")) == "Ollama",
    }
    if _tag(state) in ("Installing", "Updating"):
        p = state.get("progress") or {}
        out["progress"] = {"done": int(p.get("completedBytes") or 0), "total": int(p.get("totalBytes") or 0),
                           "speed": int(p.get("bytesPerSecond") or 0)}
    if _tag(state.get("residencyState")) in ("Requested", "Loading"):
        out["stage"] = str(state["residencyState"].get("stage") or "queued")
        out["fraction"] = state["residencyState"].get("fraction")
    if _tag(state.get("residencyState")) == "Failed":
        failure = state["residencyState"].get("failure") or {}
        out["load_error"] = _failure(failure)
        out["lack"] = _lack(failure) if _tag(failure) == "MemoryShortage" else None
    elif (state.get("residencyState") or {}).get("reason") == "memory_pressure":
        out["load_error"] = "it was stopped because the computer ran low on memory"
    if _tag(state) in ("InstallFailed", "UpdateFailed"):
        out["error"] = _failure(state.get("failure") or {})
    return out


def _holds(residency: dict[str, Any]) -> dict[str, int] | None:
    """What the loaded model really has: bytes on the graphics card and in RAM. None when Magnitude doesn't say."""
    allocation = residency.get("allocation") or {}
    parts = [(d.get("memoryDomainId"), sum(int(d.get(k) or 0) for k in (
        "modelBytes", "contextBytes", "computeBytes", "auxiliaryBytes")))
        for d in allocation.get("memoryDomains") or []]
    if _tag(residency) != "Ready" or not parts:
        return None
    ram = sum(n for where, n in parts if where == "system")
    # A mixture of experts keeps the rest of itself in RAM, which grows after the load.
    tier = int(((allocation.get("streaming") or {}).get("host") or {}).get("bytes") or 0)
    return {"card": sum(n for where, n in parts if where != "system"), "ram": max(ram, tier)}


def on_disk() -> list[dict[str, Any]]:
    """Models already here, or on their way (Ollama's own files included)."""
    return [row(m) for m in cli("models", "list").get("models") or []]


def _worth(m: dict[str, Any], spare: int | None, room: int | None) -> float | None:
    """How good a talking model this is here, beside the voice and the other apps. None when it doesn't go: all of
    it must be on the card, or in RAM the other apps can do without. Each GB off the card costs a point."""
    over = 0 if room is None else max(0, m["card"] - room)
    if (spare is not None and m["ram"] + over > spare) or (over > 10**9 and not m["experts"]):
        return None
    return (m["smart"] or 0) - over / 1e9


def models(limit: int = 6, spare: int | None = None, most: int = 0, room: int | None = None) -> list[dict[str, Any]]:
    """What is on this computer first, then what Magnitude suggests for it. One is marked `best`: when it can be,
    one that leaves the other apps and the voice their room, `spare` being the RAM and `room` the graphics memory
    that is there to use.

    `most` is the computer's RAM while JARVIS limits what Magnitude may hold. That limit is raised for a model
    that needs it, so the model isn't "too big for this computer", as Magnitude then says."""
    here = [m for m in on_disk() if m["installed"] or m["progress"] or m["error"]]
    known = {m["id"] for m in here}
    suggested = [row(r["model"]) for r in cli("models", "recommend", "--limit", str(limit)).get("models") or []]
    rows = here + [m for m in suggested if m["id"] not in known]
    free = free_disk()
    for m in rows:
        m["room"] = m["installed"] or m["size"] <= free - DISK_HEADROOM
        if 0 < m["ram_only"] <= most:
            m.update(fits=True, ram=m["ram_only"], where="ram")
    # The voice model must be quick, so nothing read from the SSD; of those, the cleverest.
    quick = [m for m in rows if m["fits"] and m["room"] and m["where"] != "ssd"
             and (m["tps"] or 0) >= VOICE_TOKENS_PER_S]
    worth = {m["id"]: w for m in quick if (w := _worth(m, spare, room)) is not None}
    best = max([m for m in quick if m["id"] in worth] or quick,
               key=lambda m: (worth.get(m["id"], m["smart"] or 0), m["tps"]), default=None)
    for m in rows:
        m["best"] = m is best
    return rows


SMALLER_CONTEXTS = (65_536, 32_768, 24_576, 16_384)     # below that the instructions and tools hardly fit
USUAL_LEAST = 32_768        # Magnitude never goes below this by itself


def set_context(model_id: str, tokens: int) -> None:
    """How much context a model gets; 0 leaves it to Magnitude, which never goes below 32K by itself."""
    cli("models", "context", model_id, str(tokens) if tokens else "auto", timeout=120)


def pinned_context(model_id: str) -> int:
    """The context chosen for this model in Magnitude, by the user or by JARVIS; 0 when Magnitude chooses it."""
    return int((cli("models", "context", model_id, timeout=20).get("current") or {}).get("tokens") or 0)


def context_for(model_id: str, room: int, ours: bool = False, least: int = 0) -> tuple[int, int] | None:
    """(the context this model does best with in this much graphics memory, the one Magnitude would give it). None
    when Magnitude doesn't say, or has a choice of the user's (one that isn't `ours`). Never under `least`.

    A mixture of experts loads anyway, with the rest of it in RAM, and is slower for every GB there. So it gets
    less context when that keeps it on the card, or, down to 32K, when that keeps a third of the rest there."""
    said = cli("models", "context", model_id, timeout=20)
    auto = int(said.get("autoRung") or 0)
    over = {int(r["tokens"]): max(0, int(r["memoryBytes"]) - room) for r in said.get("rungs") or []}
    if auto not in over or ((said.get("current") or {}).get("tokens") and not ours):
        return None
    steps = [t for t in SMALLER_CONTEXTS if least <= t < auto and t in over]
    small = 500 * 10**6
    if over[auto] <= small:
        return auto, auto
    fits = next((t for t in steps if over[t] <= small), 0)
    if fits:
        return fits, auto
    down = USUAL_LEAST
    return (down if down in steps and over[down] <= over[auto] * 2 / 3 else auto), auto


def smaller_contexts(model_id: str, lack: dict[str, Any]) -> tuple[list[int], int]:
    """(the contexts to try, largest first, for a model that was short of graphics memory; the size chosen in
    Magnitude, or 0). Those that would save far too little by Magnitude's own figures are left out."""
    said = cli("models", "context", model_id)
    sizes = {int(r["tokens"]): int(r["memoryBytes"]) for r in said.get("rungs") or []}
    chosen = int((said.get("current") or {}).get("tokens") or 0)
    now = chosen or int(said.get("autoRung") or USUAL_LEAST)
    steps = [t for t in SMALLER_CONTEXTS if t < now]
    if now not in sizes or not all(t in sizes for t in steps):
        return steps, chosen
    spare = (lack["needs"] - lack["free"]) * 1e9
    # The figures are estimates, so the smallest is tried even when it seems to be a little short.
    return [t for t in steps if sizes[now] - sizes[t] >= (spare if t != steps[-1] else spare / 2)], chosen


def models_dir() -> Path:
    """Where the models are: the folder chosen in Magnitude, which may be on another drive, or its own. A choice
    Magnitude would ignore is ignored here too."""
    try:
        config = json.loads((DATA / "config.json").read_text("utf-8-sig"))
        chosen = Path(str(config.get("modelsDirectory") or "").strip())
        if chosen.is_absolute() and Path(chosen.anchor).exists() and (chosen.is_dir() or not chosen.exists()):
            return chosen.resolve()
    except (OSError, ValueError, AttributeError):
        pass
    return DATA / "models"


def models_drive() -> str:
    """"D:" on Windows, "the disk" elsewhere."""
    return models_dir().drive or "the disk"


def free_disk() -> int:
    """On the drive the models are on. Their folder may not be there yet."""
    folder = models_dir()
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return shutil.disk_usage(folder).free


def find_model(model_id: str) -> dict[str, Any] | None:
    return next((m for m in on_disk() if m["id"] == model_id), None)


def pull(model_id: str) -> None:
    """Start the download. It runs inside the server; `find_model` shows how far it is."""
    cli("models", "pull", model_id, timeout=180)


def cancel_pull(model_id: str) -> None:
    cli("models", "cancel", model_id)


def load(model_id: str) -> None:
    cli("models", "load", model_id, timeout=300)


def unload(*model_ids: str) -> None:
    """Take these models (all, when none are named) out of memory, and return once the memory is free.
    Magnitude itself keeps running."""
    here = {m["id"] for m in on_disk() if m["in_memory"]}
    ours = here.intersection(model_ids) if model_ids else here
    for model_id in ours:
        cli("models", "stop", model_id, timeout=120)
    end = time.monotonic() + 30
    while ours and time.monotonic() < end and any(m["in_memory"] for m in on_disk() if m["id"] in ours):
        time.sleep(0.5)


def abilities() -> dict[str, dict[str, Any]]:
    """What each model can do, from the server: the thinking efforts it takes, its default, and pictures."""
    try:
        with httpx.Client(trust_env=False, timeout=10) as c:
            r = c.get(f"{BASE_URL}/models")
            r.raise_for_status()
            rows = r.json().get("data") or []
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        raise EngineError(f"Magnitude's model list could not be read: {e}") from e
    out = {}
    for m in rows:
        think = m.get("reasoning") or {}
        efforts = [str(e) for e in think.get("supported_efforts") or []]
        if think.get("mandatory"):
            efforts = [e for e in efforts if e != "none"]
        out[str(m.get("id") or "")] = {
            "efforts": efforts, "default": str(think.get("default_effort") or ""),
            "sees": "image" in ((m.get("architecture") or {}).get("input_modalities") or [])}
    return out
