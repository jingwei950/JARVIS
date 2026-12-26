"""LOCAL ENGINES: Magnitude through its CLI (a fake one here), and the card's set-up, model choice and shutdown."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jarvis.core.bus import Bus
from jarvis.core.config import _merge
from jarvis.engines import hermes, local, magnitude, process, route

posix_only = pytest.mark.skipif(os.name == "nt", reason="the fake CLI is a shebang script")

# A stand-in for the magnitude program. Its state is one JSON file, and every call moves a download on.
# Like the real one it holds a single model: loading one puts the other out. "slow" makes a load take that
# many looks, and a model named in "short" doesn't get its memory. "card" is a graphics card in GB: a load
# gets what is free of it at that moment less the reserve, as in Magnitude 0.3.47.
FAKE = """#!{python}
import fcntl, http.server, json, os, sys
here = {state!r}
if sys.argv[1] != "serve":          # one call at a time, as the real server would answer them
    turn = open(here + ".lock", "w")
    fcntl.flock(turn, fcntl.LOCK_EX)
state = json.load(open(here))
args = [a for a in sys.argv[1:] if a != "--json"]
if args[0] != "serve":
    state["calls"].append(" ".join(args))

def think(*efforts):
    return {{"supported_efforts": list(efforts), "default_effort": "high", "mandatory": False}}

SERVED = [{{"id": "quick", "reasoning": think("none", "high"),
            "architecture": {{"input_modalities": ["text", "image"]}}}},
          {{"id": "clever", "reasoning": think("none", "low", "high", "max"),
            "architecture": {{"input_modalities": ["text"]}}}},
          {{"id": "huge", "architecture": {{"input_modalities": ["text"]}}}}]

def model(id, size, smart, tps, disk=0, host=0):
    host = state.get("host", {{}}).get(id, host)
    most = (state.get("limits", {{}}).get("host") or {{}}).get("maxBytes")
    s = state["models"].get(id, {{"_tag": "NotInstalled"}})
    if id in state.get("experts", []):
        kind = {{"_tag": "MixtureOfExperts", "totalParameters": 26 * 10**9, "activeParameters": 5 * 10**9}}
    else:
        kind = {{}}
    return {{"modelId": id, "presentation": {{"displayName": id.upper(), "variantLabel": "Q4", "license": "MIT"}},
            "explore": {{"intelligence": state.get("smart", {{}}).get(id, smart), "parameterization": kind}},
            "storageBytes": size, "acquisitionState": s,
            "servingState": {{"_tag": "Assessed", "assessment": {{"_tag": "DoesNotFit", "memoryDomains": [
                {{"memoryDomainId": "system", "requiredBytes": host, "remainingBytes": most - host}},
                {{"memoryDomainId": "cuda:0", "requiredBytes": 1, "remainingBytes": 8}}]}}
                if most and host > most else {{"_tag": "Fits",
                "served": {{"contextLength": state.get("pinned", {{}}).get(id) or 65536}},
                "placement": {{"deviceBytes": state.get("device", {{}}).get(id, 1),
                              "hostBytes": host, "diskBytes": disk}},
                "residency": {{"performance": {{"_tag": "Estimated",
                    "samples": [{{"contextTokens": 1, "estimatedTokensPerSecond": tps}}]}}}}}}}}}}

ALL = [model("quick", 8_000_000, 21, 70), model("clever", 9_000_000, 43, 35, host=5 * 10**9),
       model("huge", 9_000_000, 60, 6, disk=9), model("nospace", 10**17, 70, 90)]
out = {{}}
if args[0] == "serve":
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({{"data": SERVED}}).encode())
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked = here + ".asked"
            open(asked, "a").write(body["model"] + "\\n")
            if os.path.exists(here + ".stopped"):
                os.remove(here + ".stopped")
                self.send_response(409); self.end_headers()
                self.wfile.write(json.dumps({{"error": {{"code": "model_instance_stopped",
                                                        "message": "model instance was stopped"}}}}).encode())
                return
            json.dump(body, open(here + ".body", "w"))
            said = body["model"] + "/" + body.get("reasoning_effort", "-")
            self.send_response(200); self.end_headers()
            if body["stream"]:
                event = json.dumps({{"choices": [{{"delta": {{"content": said}}}}]}})
                self.wfile.write(b"data: " + event.encode() + b"\\n\\n")
                if os.path.exists(here + ".end"):       # what the server says about the reply's cost
                    self.wfile.write(b"data: " + open(here + ".end", "rb").read() + b"\\n\\n")
            else:
                self.wfile.write(json.dumps({{"choices": [{{"message": {{"content": said}}}}]}}).encode())
        def log_message(self, *a): pass
    http.server.ThreadingHTTPServer(("127.0.0.1", {port}), H).serve_forever()
elif args[0] == "--version":
    print("1.2.3"); sys.exit()
elif args[:2] == ["memory", "show"]:
    out = {{"mode": state["mode"], "limits": state.get("limits", {{}})}}
elif args[:2] == ["memory", "set"]:
    state["mode"], limits = "custom", state.setdefault("limits", {{}})
    for flag, size in zip(args[2::2], args[3::2]):
        home, field = {{"--vram-reserve": ("vram", "reserveBytes"), "--ram-max": ("host", "maxBytes")}}[flag]
        if size == "auto":
            limits.pop(home, None)
        else:
            limits.setdefault(home, {{}})[field] = int(size) if size.isdigit() else int(size[:-1]) * 1024**3
    for id, s in state["models"].items():
        if (s.get("residencyState") or {{}}).get("_tag") in ("Loading", "Ready"):
            state.setdefault("killed", []).append(id)
            s["residencyState"] = {{"_tag": "Stopped", "reason": "user_stop"}}
elif args[:2] == ["memory", "reset"]:
    state["mode"], state["limits"] = "automatic", {{}}
elif args[:2] == ["models", "context"]:
    pinned, sizes = state.setdefault("pinned", {{}}), state.get("rungs", {{}}).get(args[2], {{}})
    if len(args) > 3:
        pinned[args[2]] = 0 if args[3] == "auto" else int(args[3])
        s = state["models"][args[2]]
        if (s.get("residencyState") or {{}}).get("_tag") == "Ready":
            s["residencyState"] = {{"_tag": "Unloaded"}}
    now = pinned.get(args[2])
    out = {{"modelId": args[2], "current": {{"_tag": "Fixed", "tokens": now}} if now else {{"_tag": "Auto"}},
           "nativeLimit": 262144, "rungs": [{{"tokens": int(t), "memoryBytes": n}} for t, n in sizes.items()]}}
    if sizes:
        out["autoRung"] = 65536
elif args[:2] == ["models", "recommend"]:
    out = {{"models": [{{"model": m}} for m in ALL]}}
elif args[:2] == ["models", "list"]:
    out = {{"models": ALL}}
    for s in state["models"].values():
        home = s.get("residencyState") or {{}}
        if home.get("_tag") == "Loading":
            home["left"] -= 1
            stages = state.get("stages") or []
            if 0 <= home["left"] < len(stages):
                home["stage"], home["fraction"] = stages[-1 - home["left"]]
            if home["left"] < 0:
                s["residencyState"] = {{"_tag": "Ready", "allocation": state.get("allocation") or {{}}}}
        p = s.get("progress")
        if p:
            p["completedBytes"] += 4_000_000
            if p["completedBytes"] >= p["totalBytes"]:
                s.clear()
                s.update({{"_tag": "Installed", "installation": {{}}, "residencyState": {{"_tag": "Unloaded"}}}})
elif args[:2] == ["models", "pull"]:
    if args[2] == "gated":
        print(json.dumps({{"error": {{"message": "You need to accept the licence", "code": "x"}}}}, indent=1),
              file=sys.stderr)
        sys.exit(1)
    state["models"][args[2]] = {{"_tag": "Installing",
        "progress": {{"stage": "x", "completedBytes": 0, "totalBytes": 9_000_000, "bytesPerSecond": 5}}}}
elif args[:2] == ["models", "load"]:
    for s in state["models"].values():
        if "residencyState" in s:
            s["residencyState"] = {{"_tag": "Unloaded"}}
    needs = {{"quick": 8, "clever": 9, "huge": 9}}[args[2]]
    sizes = state.get("rungs", {{}}).get(args[2], {{}})
    now = str(state.get("pinned", {{}}).get(args[2]) or 65536)
    needs = state.get("needs", {{}}).get(args[2], {{}}).get(now, sizes[now] / 1e9 if now in sizes else needs)
    card = state.get("card")
    reserve = state.get("limits", {{}}).get("vram", {{}}).get("reserveBytes", 0) / 1e9
    free = card and card["total"] - card["voice"] - reserve
    state["models"][args[2]]["residencyState"] = (
        {{"_tag": "Failed", "failure": {{"_tag": "MemoryShortage", "message": "Not enough GPU memory (VRAM) right now.",
          "shortage": {{"_tag": "Blocked", "domain": "gpu_memory", "requiredBytes": int(needs * 10**9),
                        "availableBytes": int(free * 10**9)}}}}}}
        if card and needs > free and args[2] not in state.get("experts", []) else
        {{"_tag": "Stopped", "reason": "replacement"}} if state.get("lost") else
        {{"_tag": "Loading", "stage": "queued", "fraction": 0, "left": 10**9}} if state.get("stuck") else
        {{"_tag": "Failed", "failure": {{"_tag": "MemoryShortage", "message": "Not enough system memory right now.",
          "shortage": {{"requiredBytes": int(state.get("short_gb", 61) * 10**9), "availableBytes": 20_500_000_000}}}}}}
        if args[2] in state.get("short", []) else {{"_tag": "Loading", "left": state.get("slow", 0)}})
    refuse = state.get("ram_refusal", 0)        # a limit under this many bytes makes the load fail
    most = (state.get("limits", {{}}).get("host") or {{}}).get("maxBytes") or refuse
    if most < refuse:
        state["models"][args[2]]["residencyState"] = {{"_tag": "Failed", "failure": {{"_tag": "MemoryShortage",
            "message": "Not enough system memory right now.",
            "shortage": {{"requiredBytes": refuse, "availableBytes": most}}}}}}
    state["lost"] = max(0, state.get("lost", 0) - 1)
elif args[:2] == ["models", "stop"]:
    state["models"][args[2]]["residencyState"] = {{"_tag": "Unloaded"}}
elif args[:2] == ["models", "cancel"]:
    state["models"].pop(args[2], None)
json.dump(state, open(here, "w"))
print(json.dumps(out))
"""


class Settings:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def update(self, patch: dict[str, Any]) -> None:
        self.data = _merge(self.data, patch)        # as the real settings do


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unused_port: int):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"calls": [], "models": {}, "mode": "automatic"}))
    exe = tmp_path / "magnitude"
    exe.write_text(FAKE.format(python=sys.executable, state=str(state), port=unused_port))
    exe.chmod(0o755)
    monkeypatch.setenv("JARVIS_MAGNITUDE_BIN", str(exe))
    monkeypatch.setenv("JARVIS_LOCAL_ENGINES", "1")
    monkeypatch.setattr(magnitude, "DATA", tmp_path / "data")
    monkeypatch.setattr(magnitude, "DISK_HEADROOM", 0)
    monkeypatch.setattr(process, "HOME", tmp_path / "home")
    base = f"http://127.0.0.1:{unused_port}/inference/v1"
    monkeypatch.setattr(magnitude, "BASE_URL", base)    # never the Magnitude this computer may be running
    monkeypatch.setattr(route, "BASE_URL", base)
    for name, value in (("stand_in", ""), ("efforts", {}), ("known", {}), ("on_ignored", None), ("_loading", 0),
                        ("moved", {}), ("blocked", ""), ("_logged", False), ("_said", False),
                        ("voice", {}), ("voice_needs", {}), ("voice_holds", {}), ("_running", 0)):
        monkeypatch.setattr(route, name, value)
    monkeypatch.setattr(magnitude, "helper", process.Helper("Magnitude", f"http://127.0.0.1:{unused_port}/health"))

    def turn(**patch: Any) -> dict[str, Any]:
        """Read or change the state between the CLI's calls, never during one."""
        import fcntl

        with open(f"{state}.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            now = {**json.loads(state.read_text()), **patch}
            if patch:
                state.write_text(json.dumps(now))
            return now

    yield SimpleNamespace(read=turn, write=turn, dir=tmp_path)
    magnitude.helper.stop()


@pytest.fixture
def unused_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def providers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from jarvis import compat

    compat.activate()
    import memory.config_manager as cm

    monkeypatch.setattr(cm, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cm, "CONFIG_FILE", tmp_path / "api_keys.json")
    return cm


@pytest.fixture
def card(fake, providers, monkeypatch: pytest.MonkeyPatch):
    """The card with Magnitude faked by the CLI above and Hermes by a list of what was asked of it."""
    asked: list[Any] = []
    monkeypatch.setattr(hermes, "installed", lambda: "install" in asked)
    monkeypatch.setattr(hermes, "install", lambda: asked.append("install"))
    monkeypatch.setattr(hermes, "configure", lambda model, context=0, effort="":
                        asked.append((model, context, effort)) or True)
    monkeypatch.setattr(hermes, "start", lambda cancelled=None: asked.append("start"))
    monkeypatch.setattr(hermes, "lacks_shell", lambda: False)
    monkeypatch.setattr(hermes, "ready", lambda: "start" in asked)
    monkeypatch.setattr(hermes, "helper", SimpleNamespace(stop=lambda: asked.append("stop"), ours=True))
    monkeypatch.setattr(local.LocalEngines, "_unload_ollama", lambda self: asked.append("ollama unloaded") or False)
    monkeypatch.setattr(local.LocalEngines, "_load_ollama", lambda self: asked.append("ollama loaded"))
    monkeypatch.setattr(local, "LOAD_GRACE_S", 0.0)
    monkeypatch.setattr(local, "COMMIT_WAIT_S", 0.0)
    monkeypatch.setattr(local.memory, "available", lambda: 64 * 10**9)
    monkeypatch.setattr(local.memory, "total", lambda: 96 * 10**9)
    monkeypatch.setattr(local, "current", None)
    bus, seen = Bus(), []
    bus.subscribe(lambda e: seen.append(e) if e["type"] == "engines" else None)
    made: list[local.LocalEngines] = []
    real_init = local.LocalEngines.__init__

    def init(self: local.LocalEngines, *args: Any) -> None:
        real_init(self, *args)
        made.append(self)

    monkeypatch.setattr(local.LocalEngines, "__init__", init)
    engines = local.LocalEngines(SimpleNamespace(bus=bus, settings=Settings(), engine=None))
    wired: list[str] = []
    real_wire = engines._wire
    monkeypatch.setattr(engines, "_wire", wired.append)

    def press(**command: Any) -> dict[str, Any]:
        asyncio.run(engines.handle(command))
        end = time.monotonic() + 30
        while engines._worker is not None and time.monotonic() < end:
            time.sleep(0.05)
        return seen[-1]

    yield SimpleNamespace(engines=engines, press=press, asked=asked, wired=wired, seen=seen, fake=fake,
                          wire=real_wire)
    # A watcher that outlives its test writes its next line, a minute later, into another one.
    monkeypatch.setattr(local.LocalEngines, "_watch_memory", lambda self, title: None)
    for one in made:
        one._closing = True
        for thread in (one._worker, one._ahead):
            if thread:
                thread.join(10)
        one._stop_watching()


def states(event: dict[str, Any]) -> dict[str, str]:
    return {s["id"]: s["state"] for s in event["steps"]}


# --- Magnitude's own answers --------------------------------------------------------------------


@posix_only
def test_models_say_where_they_run_and_the_quick_clever_one_is_best(fake) -> None:
    rows = {m["id"]: m for m in magnitude.models()}
    assert [rows[i]["where"] for i in ("quick", "clever", "huge", "nospace")] == ["gpu", "ram", "ssd", "gpu"]
    assert [i for i, m in rows.items() if m["best"]] == ["clever"]  # huge reads from the SSD, nospace doesn't fit it
    assert rows["nospace"]["room"] is False and rows["quick"]["context"] == 65536 and rows["quick"]["tps"] == 70


@pytest.mark.parametrize("score", [29, {"percent": 29}])
def test_a_models_score_is_read_plain_or_wrapped(score: Any) -> None:
    assert magnitude.row({"modelId": "m", "explore": {"intelligence": score}})["smart"] == 29


@posix_only
def test_the_clis_own_error_message_reaches_the_user(fake) -> None:
    with pytest.raises(process.EngineError, match="Magnitude: You need to accept the licence"):
        magnitude.pull("gated")


@posix_only
def test_limits_the_user_chose_are_left_alone(fake) -> None:
    (fake.dir / "data").mkdir()
    conf = fake.dir / "data" / "config.json"
    conf.write_text('{"modelIdleTimeoutMinutes": 5, "theme": "x"}')
    magnitude.configure()
    assert json.loads(conf.read_text()) == {"modelIdleTimeoutMinutes": 5, "theme": "x"}


# --- the card -------------------------------------------------------------------------------------


@posix_only
def test_set_up_then_choose_a_model(card) -> None:
    end = card.press(type="engines.setup")
    assert states(end) == {"magnitude": "done", "model": "todo", "hermes": "todo"}, end
    assert end["enabled"] and not end["busy"] and "install" in card.asked and "start" not in card.asked
    assert "update pin" in card.fake.read()["calls"]

    end = card.press(type="engines.use", id="clever")
    assert states(end) == {"magnitude": "done", "model": "done", "hermes": "done"}, end
    assert end["model"] == "clever" and card.wired == ["clever"]
    assert ("clever", 65536, "") in card.asked and card.asked[-1] == "start"
    downloads = [s["pct"] for e in card.seen for s in e["steps"] if s["id"] == "model" and s["pct"] is not None]
    assert downloads and downloads == sorted(downloads)
    # Pressing SET UP again repeats nothing.
    card.press(type="engines.setup")
    assert card.asked.count("install") == 1


@posix_only
def test_a_model_that_does_not_fit_the_disk_is_refused(card) -> None:
    card.press(type="engines.setup")
    end = card.press(type="engines.use", id="nospace")
    model = next(s for s in end["steps"] if s["id"] == "model")
    assert model["state"] == "failed" and "disk" in model["detail"]
    assert not card.wired and "models pull nospace" not in card.fake.read()["calls"]


@posix_only
def test_quitting_stops_only_what_jarvis_started(card) -> None:
    card.press(type="engines.setup")
    assert magnitude.helper.ours
    card.engines.shutdown()
    assert not magnitude.helper.healthy() and card.asked[-1] == "stop"

    import subprocess
    config = magnitude.DATA / "config.json"
    config.unlink(missing_ok=True)
    users_own = subprocess.Popen([os.environ["JARVIS_MAGNITUDE_BIN"], "serve"])
    try:
        end = time.monotonic() + 10
        while not magnitude.helper.healthy() and time.monotonic() < end:
            time.sleep(0.1)
        magnitude.start()
        assert not magnitude.helper.ours
        assert not config.exists()
        magnitude.helper.stop()
        assert magnitude.helper.healthy()
    finally:
        users_own.kill()
        users_own.wait()


def test_other_computers_get_a_note_and_nothing_runs(card, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_LOCAL_ENGINES", "0")
    end = card.press(type="engines.setup")
    assert end["supported"] is False and "Windows PC" in end["note"] and card.asked == []


def test_magnitude_takes_over_from_ollama_and_leaves_other_choices(card, providers) -> None:
    providers.save_providers(mode="gemini", pipeline={"stt": "whisper", "llm": "openai_compat@ollama"},
                             sidecar="openai_compat@ollama", coding="openai_compat@groq")
    card.wire("clever")
    assert providers.get_pipeline()["llm"] == local.SERVICE and providers.get_pipeline()["stt"] == "whisper"
    assert providers.get_sidecar_provider() == local.SERVICE
    assert providers.get_coding_provider() == "openai_compat@groq" and providers.get_provider_mode() == "gemini"
    conf = providers.get_provider_config(local.SERVICE)
    assert conf["model"] == "clever" and conf["base_url"] == magnitude.BASE_URL

    providers.save_providers(pipeline={"llm": "openai_compat@groq"}, sidecar="")
    card.wire("quick")
    assert providers.get_pipeline()["llm"] == "openai_compat@groq" and providers.get_sidecar_provider() == ""


# --- the rest of JARVIS ---------------------------------------------------------------------------


def test_spoken_answers_skip_thinking_until_a_model_cannot(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first request is refused by a model that must think; the answer still comes, and later ones don't ask."""
    import http.server
    import threading

    from jarvis import compat

    compat.activate()
    from providers import llm_openai

    asked: list[Any] = []

    class Server(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append(body.get("reasoning_effort"))
            ok = "reasoning_effort" not in body
            self.send_response(200 if ok else 400)
            self.end_headers()
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"Good evening."}}]}\n\ndata: [DONE]\n\n' if ok
                             else b'{"error":{"message":"this model cannot turn reasoning off"}}')

        def log_message(self, *a: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/inference/v1"
    monkeypatch.setattr(route, "BASE_URL", base)
    monkeypatch.setattr(route, "known", {})
    ignored: list[Any] = []
    monkeypatch.setattr(route, "on_ignored", lambda *pair: ignored.append(pair))

    async def say(llm: Any) -> str:
        return "".join([part.get("text", "") async for part in llm.chat([{"role": "user", "content": "hi"}])])

    try:
        llm = llm_openai.OpenAICompatLLM({"base_url": base, "model": "m"})
        assert asyncio.run(say(llm)) == "Good evening." and asked == ["none", None]
        assert asyncio.run(say(llm)) == "Good evening." and asked == ["none", None, None]
        # Ollama and the others are asked exactly as before.
        assert ignored == [("m", "none")]
        monkeypatch.setattr(route, "BASE_URL", "http://127.0.0.1:1/v1")
        assert asyncio.run(say(llm_openai.OpenAICompatLLM({"base_url": base, "model": "m"}))) == "Good evening."
        assert asked[-1] is None and len(asked) == 4
    finally:
        server.shutdown()


def test_the_preset_and_the_engine_agree_on_the_address() -> None:
    from jarvis import compat

    compat.activate()
    from providers import llm_openai, registry

    assert llm_openai.PRESETS["Magnitude"] == magnitude.BASE_URL == route.BASE_URL
    assert registry.catalog_entry(local.SERVICE)["label"] == "Magnitude"


def test_hermes_never_sees_saved_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "g-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "t-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS", "a-secret")
    env = hermes.environment()
    assert not [k for k, v in env.items() if v.endswith("-secret")] and env["PATH"]


def test_the_boards_buttons_reach_hermes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from jarvis.core.assistant import Assistant
    from jarvis.core.config import Settings as RealSettings
    from jarvis.engine import lviii

    got: list[Any] = []
    monkeypatch.setitem(sys.modules, "actions.ask_hermes",
                        SimpleNamespace(cancel=lambda: got.append("cancel"), answer=got.append))
    assistant = Assistant(settings=RealSettings(tmp_path / "settings.json"))
    assistant.engine = SimpleNamespace(ui=None, live=None, bus=assistant.bus)
    assistant.engine.handle = lambda m: lviii.LegacyEngine.handle(assistant.engine, m)
    for command in ({"type": "hermes.approve", "yes": True}, {"type": "hermes.approve", "yes": "yes"},
                    {"type": "hermes.cancel"}):
        assert asyncio.run(assistant.bus.dispatch(command))
    assert got == [True, False, "cancel"]


def test_starts_with_jarvis_only_once_set_up(card) -> None:
    async def start() -> None:
        card.engines.autostart(asyncio.get_running_loop())

    asyncio.run(start())
    assert card.engines._worker is None and card.asked == []
