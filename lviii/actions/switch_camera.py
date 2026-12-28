# Which camera JARVIS looks through, by voice: "use my iPhone camera", "switch to the MacBook
# camera", "which cameras do you have?". The choice is remembered by the device's name
# (core/cameras.py) and an open live view moves to it at once.
#
# The HUD's camera card has the same list (jarvis/engine/lviii.py, HudUI.select_camera).

from __future__ import annotations

from core import cameras, outcome


def _listing(cams: list[dict]) -> str:
    now = cameras.current(cams)
    return "; ".join(f"{c['name']} ({cameras.kind(c)})" + (" - in use" if now and now["index"] == c["index"] else "")
                     for c in cams)


def switch_camera(parameters: dict, player=None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "switch").lower().strip()
    said = str(params.get("camera") or "").strip()
    cams = cameras.list_cameras()
    if not cams:
        return outcome.failed("switch_camera", "no camera is connected")
    if action == "list":
        return outcome.done("switch_camera", cameras=_listing(cams))

    if said:
        cam = cameras.find(said, cams)
    else:                               # "switch camera": the next real one
        real = [c for c in cams if cameras.kind(c) != "virtual"] or cams
        now = cameras.current(cams)
        at = next((i for i, c in enumerate(real) if now and c["index"] == now["index"]), -1)
        cam = real[(at + 1) % len(real)]
    if cam is None:
        return outcome.ask("switch_camera", "Which camera, sir?", connected=_listing(cams), said=said)
    if player is not None and hasattr(player, "select_camera"):
        player.select_camera(cam["name"])
    else:
        cameras.use(cam)
    open_now = bool(getattr(player, "camera_open", False))
    return outcome.done("switch_camera", camera=cam["name"], kind=cameras.kind(cam),
                        note=("the live view now shows this camera" if open_now
                              else "the next 'look at me' uses this camera"))


TOOL = {
    "name": "switch_camera",
    "description": (
        "Chooses which camera JARVIS looks through, or lists the cameras. Use when the user says "
        "'use my iPhone camera', 'switch to the phone', 'use the MacBook camera', 'switch camera', "
        "'which cameras are there'. With no camera named it moves to the next one. The choice is remembered, and an open camera view switches at once. "
        "camera: 'iphone', 'macbook', or a camera's own name. action: 'switch' (default) or 'list'. "
        "This does not open the camera; to look through it use screen_process with angle 'camera'."
    ),
    "brief": ("Changes which camera is used ('use my iPhone camera', 'switch camera') or lists them. "
              "camera: a name, or empty for the next one. Doesn't open the camera."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "camera": {"type": "STRING", "description": "'iphone', 'macbook', or the camera's name"},
            "action": {"type": "STRING", "description": "'switch' (default) or 'list'"},
        },
    },
    "handler": switch_camera,
}
