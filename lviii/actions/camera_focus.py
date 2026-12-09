# Pointing at things on the desk through the live camera: "highlight the pumpkin", "focus on the
# keyboard and the mug", "zoom in on the cup", "what does that label say?", "clear the highlights".
#
# Gemini finds the objects in a frame (open vocabulary: any name, colour or "the thing left of the
# keyboard"), and the HUD draws a labelled red box on each, over the live picture
# (hud/src/components/CameraFocus.tsx). With zoom the view moves in until the chosen objects fill it.
# For a minute after, the objects are looked for again every few seconds, so a box follows a mug that
# is moved. That following is cheap on purpose: it stops at the first look that fails or when the
# vision model is out of quota, because once the text model's quota ran out every look fell through
# to a throwaway Live session, which competed with the conversation itself and left "Hey Jarvis"
# unanswered for minutes. Reading uses the camera's full-resolution frame, cut down to the object, so small print
# that the live view can't show is still legible to the model.

from __future__ import annotations

import threading
import time
from typing import Any

from core import outcome

# Gemini's detection format: box_2d = [ymin, xmin, ymax, xmax], each 0-1000 of the image.
_SCALE = 1000.0
_MAX_OBJECTS = 12
_REFRESH_S = 8.0         # how often the boxes are looked for again while they are up
_FOLLOW_FOR_S = 60.0     # and for how long, before they stay where they were last seen
_MODEL = "gemini-3.5-flash"  # tried first; the SMART ladder is behind it (core/gemini.py)

_lock = threading.Lock()
_gen = 0                 # bumped by every new request; a follow loop for an older one stops


def parse_boxes(reply: Any, wanted: list[str] | None = None) -> list[dict]:
    """Gemini's detection reply -> [{"label", "box": [x0, y0, x1, y1]}] in 0..1 of the image.
    Tolerates a dict wrapper, [x, y] swapped corners and values outside 0-1000; skips what
    isn't a box. `wanted` (the names asked for) orders the result and fills in a missing label."""
    if isinstance(reply, dict):
        reply = reply.get("objects") or reply.get("boxes") or reply.get("items") or []
    if not isinstance(reply, list):
        return []
    out: list[dict] = []
    for item in reply:
        if not isinstance(item, dict):
            continue
        raw = item.get("box_2d") or item.get("box") or item.get("bbox")
        if not isinstance(raw, (list, tuple)) or len(raw) != 4:
            continue
        try:
            y0, x0, y1, x1 = (min(max(float(v) / _SCALE, 0.0), 1.0) for v in raw)
        except (TypeError, ValueError):
            continue
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        if x1 - x0 < 0.005 or y1 - y0 < 0.005:
            continue
        label = str(item.get("label") or item.get("name") or "").strip()
        if not label and wanted and len(wanted) == 1:
            label = wanted[0]
        out.append({"label": (label or "object").upper()[:40],
                    "box": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]})
    if wanted:
        order = {w.lower(): i for i, w in enumerate(wanted)}
        out.sort(key=lambda b: next((i for w, i in order.items() if w in b["label"].lower()), len(order)))
    return out[:_MAX_OBJECTS]


def union(boxes: list[dict]) -> list[float] | None:
    """The smallest box around all of them, in 0..1, for zooming to several objects at once."""
    if not boxes:
        return None
    xs0, ys0, xs1, ys1 = zip(*(b["box"] for b in boxes), strict=True)
    return [min(xs0), min(ys0), max(xs1), max(ys1)]


def _prompt(objects: list[str]) -> str:
    what = ("every distinct object on the desk or in view (up to 12, the most notable first)"
            if not objects else "only these: " + "; ".join(objects))
    return (
        f"Detect {what}. Return ONLY a JSON list, no prose: "
        '[{"label": "<short name, 1-3 words>", "box_2d": [ymin, xmin, ymax, xmax]}] with each '
        "coordinate an integer 0-1000 of the image height/width. One entry per object asked for; "
        "if several match a name (\"the mugs\"), give each. Use the name the user said as the label. "
        "Leave out anything that is not visible. Boxes must be tight around the object."
    )


def _jpeg(img, max_w: int = 1280, quality: int = 85) -> bytes | None:
    import cv2
    h, w = img.shape[:2]
    if w > max_w:
        img = cv2.resize(img, (max_w, int(h * max_w / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else None


def _detect(img, objects: list[str]) -> list[dict] | None:
    """The boxes Gemini finds, or None when no model answered."""
    from core import gemini
    from google.genai import types

    data = _jpeg(img) if img is not None else None
    if data is None:
        return None
    reply = gemini.as_json([types.Part.from_bytes(data=data, mime_type="image/jpeg"), _prompt(objects)],
                           tier=_MODEL, timeout_ms=25_000, default=None)
    if reply is None:
        return None
    return parse_boxes(reply, objects)


def _read(img, box: list[float] | None, question: str) -> str:
    """The text in that part of the full-resolution frame (or the whole of it)."""
    from core import gemini
    from google.genai import types

    if img is None:
        return ""
    if box:
        h, w = img.shape[:2]
        pad = 0.04
        x0, y0 = int(max(box[0] - pad, 0) * w), int(max(box[1] - pad, 0) * h)
        x1, y1 = int(min(box[2] + pad, 1) * w), int(min(box[3] + pad, 1) * h)
        if x1 - x0 > 8 and y1 - y0 > 8:
            img = img[y0:y1, x0:x1]
    data = _jpeg(img, max_w=2048, quality=92)
    if data is None:
        return ""
    ask = question or "Read out all the text you can see, exactly as written."
    return gemini.text([types.Part.from_bytes(data=data, mime_type="image/jpeg"),
                        ask + " If some text is too small or blurry to read, say which part."],
                       tier=_MODEL, timeout_ms=30_000, default="")


def _emit(player, payload: dict) -> None:
    bus = getattr(player, "bus", None)
    if bus is not None:
        bus.emit("hud.media", {"kind": "focus", **payload})


def _frame(player, full: bool = False):
    from core import camera_feed

    if not getattr(player, "camera_open", False) and hasattr(player, "start_camera_stream"):
        player.start_camera_stream()
    return camera_feed.grab(timeout=8.0, full=full)


def _follow(player, gen: int, objects: list[str], zoom: bool) -> None:
    """Look again every few seconds so the boxes stay on objects that move."""
    end = time.monotonic() + _FOLLOW_FOR_S
    while time.monotonic() < end:
        time.sleep(_REFRESH_S)
        with _lock:
            if gen != _gen:
                return
        if not getattr(player, "camera_open", False):
            return
        from core import camera_feed

        from core import gemini

        if gemini._cooling(_MODEL):
            return         # out of quota: the rest of the ladder (Live first) is for the user's own asks
        img = camera_feed.latest(1.0)
        if img is None:
            continue
        boxes = _detect(img, objects)
        with _lock:
            if gen != _gen:
                return
        if boxes is None:
            return         # no model answered: stop rather than keep asking every few seconds
        if boxes:          # a missed look keeps the last boxes rather than blinking them off
            _emit(player, {"boxes": boxes, "zoom": union(boxes) if zoom else None, "follow": True})


def camera_focus(parameters: dict, player=None) -> str:
    global _gen
    params = parameters or {}
    action = str(params.get("action") or "highlight").lower().strip()
    objects = [str(o).strip() for o in (params.get("objects") or []) if str(o).strip()]
    if not objects and params.get("object"):
        objects = [str(params["object"]).strip()]
    if any(o.lower() in ("everything", "all", "all objects", "everything on my desk") for o in objects):
        objects = []
    zoom = bool(params.get("zoom")) or action == "zoom"

    with _lock:
        _gen += 1
        gen = _gen

    if action in ("clear", "stop", "unzoom", "reset"):
        _emit(player, {"boxes": [], "zoom": None})
        return outcome.done("camera_focus", note="highlights cleared, full view back")

    if action == "read":
        img = _frame(player, full=True)
        if img is None:
            return outcome.failed("camera_focus", "the camera gave no picture")
        box = None
        if objects:
            found = _detect(img, objects) or []
            if found:
                box = union(found)
                _emit(player, {"boxes": found, "zoom": box})
        text = _read(img, box, str(params.get("question") or "").strip())
        if not text:
            return outcome.failed("camera_focus", "nothing came back from the reading model")
        return outcome.done("camera_focus", read=text, zoomed=bool(box))

    img = _frame(player)
    if img is None:
        return outcome.failed("camera_focus", "the camera gave no picture")
    boxes = _detect(img, objects)
    if boxes is None:
        return outcome.failed("camera_focus", "the vision model did not answer")
    if not boxes:
        _emit(player, {"boxes": [], "zoom": None})
        return outcome.done("camera_focus", found="nothing", note="none of those objects is in view",
                            looked_for=", ".join(objects) or "everything")
    _emit(player, {"boxes": boxes, "zoom": union(boxes) if zoom else None})
    threading.Thread(target=_follow, args=(player, gen, objects or [b["label"].lower() for b in boxes], zoom),
                     name="camera-focus", daemon=True).start()
    missing = [o for o in objects if not any(o.lower() in b["label"].lower() or b["label"].lower() in o.lower()
                                             for b in boxes)]
    return outcome.done("camera_focus", highlighted=", ".join(b["label"].lower() for b in boxes),
                        zoomed=zoom, **({"not_found": ", ".join(missing)} if missing else {}))


TOOL = {
    "name": "camera_focus",
    "description": (
        "Highlights, zooms into or reads objects in the live camera view (the desk camera). Draws a labelled "
        "box on each object. Use when the user says 'highlight the pumpkin', 'focus on the keyboard and the mug', "
        "'show me what's on my desk' (objects empty = everything), 'zoom in on the cup', 'what does that label / "
        "note / screen say', 'read the small text on the box', 'clear the highlights', 'zoom out'. "
        "Opens the camera if it is closed. action: 'highlight' (default), 'zoom' (highlight and fill the view "
        "with them), 'read' (zoom in and read the text on the named object, or the whole view), 'clear'. "
        "objects: the things the user named, in their words. For a plain 'look at me' use screen_process instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "'highlight' (default), 'zoom', 'read' or 'clear'"},
            "objects": {"type": "ARRAY", "items": {"type": "STRING"},
                        "description": "what to find, in the user's words; empty for everything in view"},
            "zoom": {"type": "BOOLEAN", "description": "also zoom so they fill the view"},
            "question": {"type": "STRING", "description": "for 'read': what the user wants to know about the text"},
        },
    },
    "handler": camera_focus,
}
