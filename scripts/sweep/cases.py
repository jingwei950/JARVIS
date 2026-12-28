"""One or more smoke cases for every tool JARVIS offers the model.

``tests/test_module_sweep.py`` fails when a tool is declared and has no case here, so a
new tool, action or plugin cannot ship without being exercised at least once through the
real dispatch (``JarvisLive._execute_tool``).

Each case runs with no network, no programs started, fake audio and fake mouse/keyboard
(see ``guards.py``), inside a throwaway copy of the repo. So a case proves:

- the call reaches the tool and the tool returns (no crash, no hang, no traceback);
- it fails *politely* when the network, a model or a device is missing, which is what
  happens on the Air when Wi-Fi drops or a quota runs out;
- where a case says so, it did the right thing: the text it answered, the HUD events it
  emitted, the command it tried to run, or the file it saved.

What it cannot prove is that the real service answers (Gemini, Ollama, a website, the
aircon cloud). That part is the on-Air check, ``scripts/verify_air.py``.

Add a case: append ``Case(tool, args, ...)`` to ``CASES``. Keep args realistic (what the
model would really send). Use ``expect`` for words the answer must contain (any one of the
alternatives in a tuple), ``events`` for HUD events, ``check`` for anything else.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# A result that says one of these did not run the tool, it crashed or was never reached.
CRASH_MARKERS = ("Traceback (most recent call last)", "' failed: ", "plugin failed:", "Unknown tool:",
                 "is not available.", "is currently disabled.", "NameError", "AttributeError",
                 "TypeError", "KeyError", "ImportError", "ModuleNotFoundError")


class Context:
    """What a case's hooks get: the copy of the repo and the live voice-loop object.

    ``scratch`` is inside the sandbox home folder (HOME points into the copy), so tools that
    only work under ~ (file_controller, desktop_control) accept it."""

    def __init__(self, root: Path, live: Any) -> None:
        self.root, self.live = root, live
        self.home = Path.home()
        self.scratch = self.home / "Documents" / "sweep"
        self.scratch.mkdir(parents=True, exist_ok=True)

    def file(self, name: str, content: str | bytes = "") -> Path:
        p = self.scratch / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return p

    def ui(self) -> Any:
        return self.live.ui


@dataclass
class Case:
    tool: str
    args: dict[str, Any] | Callable[[Context], dict[str, Any]] = field(default_factory=dict)
    label: str = ""
    expect: tuple[str | tuple[str, ...], ...] = ()      # every item must match; a tuple = any of
    events: tuple[str, ...] = ()                        # HUD event types that must be emitted
    effects: tuple[str, ...] = ()                       # guard channels that must be non-empty
    no_effects: tuple[str, ...] = ()                    # guard channels that must stay empty
    allow: tuple[str, ...] = ()                         # crash markers this case may legitimately show
    # A machine without that hardware (the cloud has no screen): if the result says one of
    # these, the failure is the machine's, not the tool's, and tracebacks are tolerated.
    no_hardware: tuple[str, ...] = ()
    forbid: tuple[str, ...] = ()                        # words the answer must NOT contain
    before: Callable[[Context], None] | None = None
    after: Callable[[Context], None] | None = None
    check: Callable[[dict[str, Any], Context], str | None] | None = None
    model_reply: str = ""
    succeed: bool = False   # a local job: an answer that says it did NOT happen is a failure
    timeout: float = 25.0


def judge(case: Case, rec: dict[str, Any], ctx: Context) -> list[str]:
    out: list[str] = []
    text = rec["result"]
    if case.no_hardware and any(h.lower() in text.lower() for h in case.no_hardware):
        rec["note"] = "no such hardware here: " + text[:120]
        return out
    if rec["error"]:
        out.append(rec["error"])
    for t in rec["traces"]:
        out.append("traceback: " + t.strip().splitlines()[-1])
    if not text.strip() and not rec["error"]:
        out.append("empty result")
    for marker in CRASH_MARKERS:
        if marker in text and marker not in case.allow:
            out.append(f"result looks like a crash ({marker.strip()!r}): {text[:160]}")
            break
    low = text.lower()
    if case.succeed and ("status=failed" in low or "did not happen" in low):
        out.append(f"a local job that should work said it failed: {text[:200]}")
    for want in case.expect:
        alts = want if isinstance(want, tuple) else (want,)
        if not any(a.lower() in low for a in alts):
            out.append(f"result lacks {' / '.join(alts)!r}: {text[:200]}")
    for bad in case.forbid:
        if bad.lower() in low:
            out.append(f"result says {bad!r}: {text[:200]}")
    for ev in case.events:
        if ev not in rec["events"]:
            out.append(f"no {ev!r} HUD event (got {rec['events']})")
    for ch in case.effects:
        if not rec["effects"].get(ch):
            out.append(f"expected a {ch} side effect, none was attempted")
    for ch in case.no_effects:
        if rec["effects"].get(ch):
            out.append(f"unexpected {ch} side effect: {rec['effects'][ch][:3]}")
    if case.check and not out:
        msg = case.check(rec, ctx)
        if msg:
            out.append(msg)
    return out


# --- helpers for cases ---------------------------------------------------------------


def _tomorrow() -> str:
    return (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")


def _pdf_bytes(line: str) -> bytes:
    """A one-page PDF with real text, built without extra packages."""
    body = b"BT /F1 24 Tf 72 720 Td (" + line.encode() + b") Tj ET"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    pdf, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return pdf


def _png_bytes() -> bytes:
    import struct
    import zlib

    raw = b"".join(b"\x00" + b"\x20\x80\xff" * 8 for _ in range(8))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _with_file(name: str, content: str | bytes, **args: Any) -> Callable[[Context], dict[str, Any]]:
    def make(ctx: Context) -> dict[str, Any]:
        return {"file_path": str(ctx.file(name, content)), **args}

    return make


def _in_scratch(**args: Any) -> Callable[[Context], dict[str, Any]]:
    """file_controller args; {s} in a value is the sandbox's scratch folder."""

    def make(ctx: Context) -> dict[str, Any]:
        ctx.file("a.txt", "alpha")
        ctx.file("big.bin", b"0" * 4096)
        (ctx.scratch / "box").mkdir(exist_ok=True)
        return {k: (v.format(s=ctx.scratch) if isinstance(v, str) else v) for k, v in args.items()}

    return make


def _saved_memory(rec: dict[str, Any], ctx: Context) -> str | None:
    from memory.memory_manager import load_memory

    return None if "sweep-coffee" in json.dumps(load_memory()) else "save_memory returned but nothing was stored"


def _recalled(rec: dict[str, Any], ctx: Context) -> str | None:
    return None if "sweep-coffee" in rec["result"] else "recall_memory did not find what save_memory stored"


def _routine_saved(rec: dict[str, Any], ctx: Context) -> str | None:
    from core.routines import desktop as routines

    eng = routines.engine()
    names = [r.get("name", "") for r in (eng.list() if eng else [])]
    return None if any("sweep stretch" in n.lower() for n in names) else f"routine not in the list: {names}"


def _routine_id(ctx: Context) -> str:
    from core.routines import desktop as routines

    eng = routines.engine()
    for r in eng.list() if eng else []:
        if "sweep stretch" in r.get("name", "").lower():
            return str(r["id"])
    return "missing"


def _reminder_scheduled(rec: dict[str, Any], ctx: Context) -> str | None:
    procs = json.dumps(rec["effects"].get("proc", []))
    if not any(w in procs for w in ("launchctl", "schtasks", "systemd-run", "\"at\"", "crontab")):
        return f"no scheduler command was attempted: {procs[:200]}"
    return None


def _flight_url_matches(rec: dict[str, Any], ctx: Context) -> str | None:
    """The page opened must be for the route and date asked, not a leftover one."""
    import base64
    import re
    from urllib.parse import parse_qs, urlparse

    urls = [u for cmd in rec["effects"].get("proc", []) for u in (cmd if isinstance(cmd, list) else [cmd])
            if "google.com/travel/flights" in str(u)]
    if not urls:
        return None  # nothing opened: the polite failure is judged elsewhere
    want = rec["args"]["date"]
    for url in urls:
        q = parse_qs(urlparse(url).query)
        for tfs in q.get("tfs", []):
            decoded = base64.urlsafe_b64decode(tfs + "=" * (-len(tfs) % 4)).decode("latin-1")
            dates = set(re.findall(r"\d{4}-\d{2}-\d{2}", decoded))
            if dates and want not in dates:
                return f"flight page pre-filled with {sorted(dates)}, not {want}: {url[:160]}"
    return None


def _clear_widgets(ctx: Context) -> None:
    ctx.ui().clear_cards()


def _news_on_screen(ctx: Context) -> None:
    ui = ctx.ui()
    ui.clear_cards()
    ui._report([{"kind": "news", "title": "Sweep headline about rockets", "body": "A rocket flew.",
                 "url": "https://example.com/rocket", "source": "Example"}], append=False)


def _file_written(rec: dict[str, Any], ctx: Context) -> str | None:
    p = ctx.scratch / "notes.txt"
    return None if p.exists() and "sweep was here" in p.read_text() else "file_controller did not write the file"


def _desktop_files(ctx: Context) -> None:
    desk = ctx.home / "Desktop"
    for n in ("photo.png", "report.pdf", "notes.txt", "song.mp3"):
        (desk / n).write_bytes(b"x")


def _desktop_organized(rec: dict[str, Any], ctx: Context) -> str | None:
    loose = [p.name for p in (ctx.home / "Desktop").iterdir() if p.is_file()]
    return f"files still loose on the Desktop: {loose}" if loose else None


def _a(tool: str, action: str, timeout: float = 25.0, **kw: Any) -> Case:
    """One case per action of a tool, with whatever extra args that action needs."""
    args = kw.pop("args", {})
    return Case(tool, {"action": action, **args}, label=action, timeout=timeout, **kw)


def _computer_settings_cases() -> list[Case]:
    """Every computer_settings action, generated from the module's own table."""
    try:
        from actions import computer_settings as cs
    except Exception:  # noqa: BLE001
        return [Case("computer_settings", {"action": "volume_up"}, label="volume_up")]
    names = sorted(set(cs.ACTION_MAP) | set(cs._VALUE_ACTIONS))
    values = {"volume_set": "30", "brightness_set": "60", "type_text": "hello", "press_key": "escape",
              "reload_n": "2", "scroll_up": "2", "scroll_down": "2", "seek_forward": "10", "seek_backward": "10"}
    gated = set(getattr(cs, "_IRREVERSIBLE", {}))
    return [Case("computer_settings", {"action": n, **({"value": values[n]} if n in values else {})}, label=n,
                 # Irreversible: must only put a confirmation on the HUD, and must not run.
                 **({"expect": ("confirm",), "events": ("confirm.request",), "no_effects": ("proc",),
                     "after": _decline} if n in gated else {}))
            for n in names]


def _decline(ctx: Context) -> None:
    from core import confirm

    confirm.resolve(False)


def all_cases() -> list[Case]:
    return CASES + _computer_settings_cases()


B = "browser_control"
CC = "computer_control"
FC = "file_controller"
FP = "file_processor"

CASES: list[Case] = [
    # --- inline tools (jarvis_live.TOOL_DECLARATIONS) -------------------------------
    Case("system_status", {}, expect=(("cpu", "memory", "ram", "battery"),), succeed=True),
    Case("save_memory", {"category": "preferences", "key": "drink", "value": "sweep-coffee"},
         check=_saved_memory),
    Case("recall_memory", {"query": "drink"}, check=_recalled),
    Case("undo", {}),
    Case("manage_monitor", {"action": "list"}, label="list"),
    Case("manage_monitor", {"action": "add", "topic": "rocket launches"}, label="add", succeed=True,
         expect=("rocket",)),
    Case("manage_monitor", {"action": "remove", "topic": "rocket launches"}, label="remove"),
    Case("set_language", {"language": "en"}),
    Case("screen_process", {"angle": "screen", "text": "what is on my screen?"},
         no_hardware=("could not capture the screen", "no screen"), timeout=30),
    # Straight after a screen capture that failed: must try, not answer "still processing".
    Case("screen_process", {"angle": "camera", "text": "what do you see?"}, label="camera",
         forbid=("still processing",), no_hardware=("could not capture",), timeout=30),
    Case("close_camera", {}),
    Case("go_to_sleep", {}, events=("state",)),
    # --- ask_claude --------------------------------------------------------------------
    _a("ask_claude", "status"),
    _a("ask_claude", "cancel"),
    _a("ask_claude", "ask", args={"brief": "Say hello"}),
    # --- ask_hermes --------------------------------------------------------------------
    _a("ask_hermes", "status"),
    _a("ask_hermes", "cancel"),
    # Not set up in here: must say where to set it up, not hang or crash.
    _a("ask_hermes", "ask", args={"brief": "Say hello"}, expect=(("LOCAL ENGINES", "local engines"),)),
    # --- background_tasks ------------------------------------------------------------
    _a("background_tasks", "start", args={"task": "List three fruits", "deliver": "silent"}),
    _a("background_tasks", "list", succeed=True),
    _a("background_tasks", "status", args={"task_id": "t-none"}),
    _a("background_tasks", "result", args={"task_id": "t-none"}),
    _a("background_tasks", "finish", args={"task_id": "t-none"}),
    _a("background_tasks", "cancel", args={"task_id": "t-none"}),
    _a("background_tasks", "steer", args={"task_id": "t-none", "note": "shorter"}),
    _a("background_tasks", "agents", succeed=True),
    # --- browser_control (no browser can start in the sweep) --------------------------
    _a(B, "go_to", args={"url": "https://example.com"}),
    _a(B, "search", args={"query": "weather"}),
    _a(B, "click", args={"selector": "#go"}),
    _a(B, "type", args={"selector": "#q", "text": "hi"}),
    _a(B, "scroll", args={"direction": "down"}),
    _a(B, "fill_form", args={"description": "name: Ann"}),
    _a(B, "smart_click", args={"description": "the login button"}),
    _a(B, "smart_type", args={"description": "search box", "text": "hi"}),
    _a(B, "get_text"),
    _a(B, "get_url"),
    _a(B, "press", args={"key": "Enter"}),
    _a(B, "new_tab", args={"url": "https://example.com"}),
    _a(B, "close_tab"),
    _a(B, "screenshot"),
    _a(B, "back"),
    _a(B, "forward"),
    _a(B, "reload"),
    _a(B, "switch", args={"browser": "chrome"}),
    _a(B, "list_browsers"),
    _a(B, "close"),
    _a(B, "close_all"),
    # --- camera_focus (no camera) ----------------------------------------------------
    _a("camera_focus", "clear"),
    _a("camera_focus", "highlight", args={"objects": ["cup"]}, no_hardware=("camera",)),
    _a("camera_focus", "zoom", args={"objects": ["cup"]}, no_hardware=("camera",)),
    _a("camera_focus", "read", args={"question": "what does it say?"}, no_hardware=("camera",)),
    # --- code_helper -----------------------------------------------------------------
    Case("code_helper", _with_file("hello.py", "print('hi')\n", action="explain"), label="explain",
         model_reply="It prints hi."),
    Case("code_helper", _with_file("hello.py", "print('hi')\n", action="run"), label="run"),
    Case("code_helper", _with_file("hello.py", "print('hi')\n", action="edit", description="say bye"),
         label="edit", model_reply="print('bye')\n"),
    _a("code_helper", "write", args={"description": "a function that adds two numbers", "language": "python"},
       model_reply="def add(a, b):\n    return a + b\n"),
    _a("code_helper", "build", args={"description": "a tiny CLI that prints the date"}),
    _a("code_helper", "auto", args={"description": "print hello"}),
    # --- computer_control (mouse and keyboard are fakes) -----------------------------
    _a(CC, "type", args={"text": "hello"}, effects=("gui",)),
    _a(CC, "smart_type", args={"text": "hello", "description": "search box"}),
    _a(CC, "click", args={"x": 10, "y": 10}),
    _a(CC, "double_click", args={"x": 10, "y": 10}),
    _a(CC, "right_click", args={"x": 10, "y": 10}),
    _a(CC, "hotkey", args={"keys": "ctrl+c"}),
    _a(CC, "press", args={"key": "enter"}),
    _a(CC, "scroll", args={"direction": "down", "amount": 3}),
    _a(CC, "move", args={"x": 20, "y": 20}),
    _a(CC, "copy"),
    _a(CC, "paste"),
    _a(CC, "screenshot", no_hardware=("screen",)),
    _a(CC, "wait", args={"seconds": 0.1}),
    _a(CC, "clear_field"),
    _a(CC, "focus_window", args={"title": "Notes"}),
    _a(CC, "close_app", args={"app_name": "Calculator"}),
    _a(CC, "screen_find", args={"description": "the OK button"}, no_hardware=("screen",)),
    _a(CC, "screen_click", args={"description": "the OK button"}, no_hardware=("screen",)),
    _a(CC, "random_data", args={"type": "email"}),
    _a(CC, "user_data", args={"field": "name"}),
    # --- desktop_control (on the sandbox's Desktop) ----------------------------------
    Case("desktop_control", lambda c: {"action": "wallpaper", "path": str(c.file("wall.png", _png_bytes()))},
         label="wallpaper"),
    _a("desktop_control", "wallpaper_url", args={"url": "https://example.com/w.jpg"}),
    _a("desktop_control", "wallpaper_search", args={"query": "mountains"}),
    _a("desktop_control", "current_wallpaper"),
    _a("desktop_control", "organize", before=_desktop_files, check=_desktop_organized, succeed=True),
    _a("desktop_control", "clean"),
    _a("desktop_control", "list", succeed=True),
    _a("desktop_control", "stats", succeed=True),
    # --- dev_agent -------------------------------------------------------------------
    Case("dev_agent", {"description": "status", "mode": "status"}),
    # --- file_controller (inside the sandbox's home folder) --------------------------
    Case(FC, _in_scratch(action="list", path="{s}"), label="list", expect=("a.txt",), succeed=True),
    Case(FC, _in_scratch(action="create_file", path="{s}", name="new", extension="md"), label="create_file",
         succeed=True),
    Case(FC, _in_scratch(action="create_folder", path="{s}", name="made"), label="create_folder", succeed=True),
    Case(FC, _in_scratch(action="write", path="{s}/notes.txt", content="sweep was here"), label="write",
         check=_file_written, succeed=True),
    Case(FC, _in_scratch(action="read", path="{s}/a.txt"), label="read", expect=("alpha",), succeed=True),
    Case(FC, _in_scratch(action="copy", path="{s}/a.txt", destination="{s}/box"), label="copy", succeed=True),
    Case(FC, _in_scratch(action="rename", path="{s}/box/a.txt", new_name="b.txt"), label="rename",
         succeed=True),
    Case(FC, _in_scratch(action="move", path="{s}/box/b.txt", destination="{s}"), label="move", succeed=True),
    Case(FC, _in_scratch(action="find", path="{s}", name="a.txt"), label="find", expect=("a.txt",)),
    Case(FC, _in_scratch(action="largest", path="{s}", count=3), label="largest", expect=("big.bin",)),
    Case(FC, _in_scratch(action="disk_usage", path="{s}"), label="disk_usage", succeed=True),
    Case(FC, _in_scratch(action="info", path="{s}/a.txt"), label="info", succeed=True),
    Case(FC, _in_scratch(action="delete", path="{s}/b.txt"), label="delete"),
    Case(FC, _in_scratch(action="organize_desktop"), label="organize_desktop", before=_desktop_files),
    Case(FC, {"action": "read", "path": "/etc/passwd"}, label="outside home is refused",
         expect=(("denied", "outside", "not allowed"),)),
    # --- file_processor: one case per kind of file -----------------------------------
    Case(FP, _with_file("invoice.pdf", _pdf_bytes("Invoice 4417 total 88 dollars"), action="extract_text"),
         label="pdf extract_text", check=lambda rec, ctx: None if "4417" in (
             ctx.scratch / "invoice_text.txt").read_text(errors="replace") else "extracted text lacks 4417"),
    Case(FP, _with_file("invoice.pdf", _pdf_bytes("Invoice 4417"), action="summarize"),
         label="pdf summarize", model_reply="An invoice, number 4417."),
    Case(FP, _with_file("invoice.pdf", _pdf_bytes("Invoice 4417"), action="info"), label="pdf info"),
    Case(FP, _with_file("dot.png", _png_bytes(), action="info"), label="image info"),
    Case(FP, _with_file("dot.png", _png_bytes(), action="describe"), label="image describe",
         model_reply="A small blue square."),
    Case(FP, _with_file("dot.png", _png_bytes(), action="resize", width=4, height=4), label="image resize"),
    Case(FP, _with_file("note.txt", "one two three", action="word_count"), label="txt word_count",
         expect=("3",)),
    Case(FP, _with_file("note.txt", "one two three", action="summarize"), label="txt summarize",
         model_reply="Counting to three."),
    # pandas is an optional install (requirements.txt): without it the answer says how to get it.
    Case(FP, _with_file("scores.csv", "name,score\nann,3\nbob,9\n", action="stats"), label="csv stats",
         expect=(("score", "pip install pandas"),)),
    Case(FP, _with_file("data.json", '{"a": [1, 2]}', action="validate"), label="json validate",
         expect=("valid",)),
    Case(FP, _with_file("hello.py", "print('hi')\n", action="explain"), label="code explain",
         model_reply="It prints hi."),
    Case(FP, lambda c: {"file_path": str(c.scratch / "missing.pdf"), "action": "summarize"},
         label="missing file", expect=(("not found", "does not exist", "no such", "could not find"),)),
    # --- flight_finder ---------------------------------------------------------------
    Case("flight_finder", {"origin": "SIN", "destination": "NRT", "date": _tomorrow()}, check=_flight_url_matches,
         timeout=40),
    # --- game_updater ----------------------------------------------------------------
    _a("game_updater", "list"),
    _a("game_updater", "update", args={"game_name": "Portal"}),
    _a("game_updater", "install", args={"app_id": "400"}),
    _a("game_updater", "download_status"),
    _a("game_updater", "schedule", args={"hour": 3, "minute": 0}),
    _a("game_updater", "schedule_status"),
    _a("game_updater", "cancel_schedule"),
    # --- news_widget -----------------------------------------------------------------
    _a("news_widget", "dismiss", before=_clear_widgets),
    _a("news_widget", "clear", before=_news_on_screen),
    _a("news_widget", "expand", args={"which": "rockets"}, before=_news_on_screen, events=("hud.report",),
       expect=("rocket",)),
    _a("news_widget", "open", args={"which": "rockets"}, before=_news_on_screen),
    _a("news_widget", "close", before=_news_on_screen),
    # --- open_app --------------------------------------------------------------------
    Case("open_app", {"app_name": "Calculator"}, expect=("calculator",)),
    # --- reminder --------------------------------------------------------------------
    Case("reminder", {"date": _tomorrow(), "time": "09:30", "message": "sweep: water the plants"},
         check=_reminder_scheduled, expect=("reminder set",)),
    # --- routines --------------------------------------------------------------------
    _a("routines", "add", args={"name": "sweep stretch", "kind": "say", "text": "Stretch, sir.", "time": "10:00",
                                "days": [1, 3, 5]}, check=_routine_saved, succeed=True),
    _a("routines", "list", expect=("sweep stretch",), succeed=True),
    Case("routines", lambda c: {"action": "update", "id": _routine_id(c), "enabled": False}, label="update",
         succeed=True),
    _a("routines", "run_now", args={"builtin": "checkin"}),
    _a("routines", "quiet_hours", args={"between": "22:00-07:00"}, succeed=True),
    Case("routines", lambda c: {"action": "remove", "id": _routine_id(c)}, label="remove", succeed=True),
    # --- send_message ----------------------------------------------------------------
    Case("send_message", {"receiver": "Mum", "message_text": "hi", "platform": "whatsapp"}),
    # --- switch_camera ---------------------------------------------------------------
    _a("switch_camera", "list"),
    _a("switch_camera", "switch", args={"camera": "phone"}),
    # --- video_player (nothing is playing) -------------------------------------------
    Case("video_player", lambda c: {"action": "play", "source": str(c.file("clip.mp4", b"\x00" * 64))},
         label="play"),
    _a("video_player", "stop"),
    _a("video_player", "mute"),
    _a("video_player", "unmute"),
    _a("video_player", "forward", args={"seconds": 10}),
    _a("video_player", "back", args={"seconds": 10}),
    _a("video_player", "seek_to", args={"position": "1:00"}),
    _a("video_player", "pause"),
    _a("video_player", "resume"),
    # --- network tools: offline, each must say it could not get the answer -----------
    Case("weather_report", {"city": "Singapore"}, timeout=40),
    Case("web_search", {"query": "rocket launch today"}, timeout=40),
    Case("web_search", {"query": "AI", "mode": "news"}, label="news", timeout=40),
    # --- window_control --------------------------------------------------------------
    _a("window_control", "list"),
    _a("window_control", "focus", args={"app": "Safari"}),
    _a("window_control", "minimize", args={"app": "Safari"}),
    _a("window_control", "maximize", args={"app": "Safari"}),
    _a("window_control", "restore", args={"app": "Safari"}),
    _a("window_control", "snap_left", args={"app": "Safari"}),
    _a("window_control", "snap_right", args={"app": "Safari"}),
    _a("window_control", "move_to_monitor", args={"app": "Safari", "monitor": "2"}),
    _a("window_control", "volume", args={"app": "Safari", "value": "30"}),
    _a("window_control", "close_others", args={"keep": ["JARVIS"]}),
    # --- youtube_video ---------------------------------------------------------------
    _a("youtube_video", "play", args={"query": "lofi"}, timeout=40),
    _a("youtube_video", "summarize", args={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}, timeout=40,
       forbid=("no url provided", "which video")),
    _a("youtube_video", "get_info", args={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}, timeout=40),
    _a("youtube_video", "trending", args={"region": "SG"}, timeout=40),
    # --- plugins (lviii/plugins/*.py), not set up in the sandbox ---------------------
    _a("chu_lai", "read", args={"room": "bedroom", "kind": "aircon"}),
    _a("chu_lai", "change", args={"room": "bedroom", "kind": "aircon", "power": True}),
    _a("obsidian_vault", "search", args={"query": "groceries"}),
    _a("obsidian_vault", "read", args={"note": "Groceries"}),
    _a("obsidian_vault", "list"),
    _a("obsidian_vault", "recent"),
    _a("obsidian_vault", "write", args={"note": "Sweep", "content": "hello"}),
    _a("obsidian_vault", "log", args={"content": "swept"}),
    _a("stock_quote", "quote", args={"symbols": "AAPL"}, timeout=40),
    _a("stock_quote", "watchlist", timeout=40),
    _a("stock_quote", "add", args={"symbols": "MSFT"}),
    _a("stock_quote", "list"),
    _a("stock_quote", "remove", args={"symbols": "MSFT"}),
    _a("telegram_account", "send", args={"to": "Ann", "text": "hi"}),
    _a("telegram_account", "reply", args={"text": "ok"}),
    _a("telegram_account", "cancel"),
    _a("telegram_account", "unread"),
    _a("telegram_account", "read", args={"to": "Ann"}),
    _a("telegram_account", "chats"),
    _a("telegram_account", "mark_read", args={"to": "Ann"}),
]

# Declared tools a sweep must not call, with the reason.
SKIP: dict[str, str] = {
    "shutdown_jarvis": "ends the process",
}

# Actions with no case, with the reason. The sweep fails on any other uncovered action.
SKIP_ACTIONS: dict[tuple[str, str], str] = {}

__all__ = ["CASES", "SKIP", "SKIP_ACTIONS", "Case", "Context", "all_cases", "judge", "time"]
