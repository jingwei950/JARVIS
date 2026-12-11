"""Smart home widgets: one card per Chu Lai device, a home summary and a temperature chart.

Built from the Home service's GET /devices answer:
    {"rooms": [{"id", "name", "devices": [{"id", "name", "kind", "line", "reading"?, "remembered"?, "problem"?}]}]}

`line` is the service's own short status ("on, cool, set to 24°, fan auto, room 29°"); `reading`,
when present, holds the same facts as values and wins over what the line says. Cards carry facts
only, never JARVIS's voice.
"""

from __future__ import annotations

import re
from typing import Any

# Every device in Chu Lai gets a widget, so a home can take more than a search's eight spots.
MAX_HOME_CARDS = 14

KINDS = ("aircon", "purifier", "fan", "light")
_NAMES = {"aircon": "AIRCON", "purifier": "AIR PURIFIER", "fan": "FAN", "light": "LIGHT"}


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _deg(v: float | None) -> str:
    return "" if v is None else f"{round(v)}°"


def _word(v: Any) -> str:
    if isinstance(v, bool):
        return "ON" if v else "OFF"
    return str(v).strip().upper()


def _find(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text, re.I)
    return m.group(1) if m else None


def facts(d: dict[str, Any]) -> dict[str, Any]:
    """What a device reports, from its line, overridden by its reading."""
    line = str(d.get("line") or "").strip()
    low = line.lower()
    f: dict[str, Any] = {}
    status = re.sub(r"^i last set it to\s+", "", low)
    if re.match(r"on\b", status):
        f["power"] = True
    elif re.match(r"off\b", status):
        f["power"] = False
    f["target"] = _num(_find(r"set to (\d+(?:\.\d+)?)\s*°", low))
    f["room_temp"] = _num(_find(r"room (\d+(?:\.\d+)?)\s*°", low))
    kind = str(d.get("kind") or "").lower()
    if kind == "aircon":
        f["mode"] = _find(r"^on,\s*(auto|cool|dry|fan|heat)\b", status)
        f["fan"] = _find(r"fan (auto|quiet|\d)", low)
        f["swing"] = _find(r"swing (off|vertical|horizontal|both)", low)
    elif kind == "purifier":
        f["mode"] = _find(r"\b(auto|low|medium|high)\b", status)
        night = _find(r"night(?: mode)? (on|off)", low)
        f["night"] = None if night is None else night == "on"
        if "night mode" in low and night is None:
            f["night"] = True
        f["light"] = _find(r"light (on|off)", low)
    elif kind == "fan":
        f["speed"] = _num(_find(r"speed (\d)", low))
        f["light"] = _find(r"light (off|low|medium|high|on)", low)
        y = _find(r"yuragi (on|off)", low)
        f["yuragi"] = None if y is None else y == "on"
    elif kind == "light":
        f["brightness"] = _num(_find(r"(\d{1,3})\s*%", low))
        f["white"] = _num(_find(r"(\d{4})\s*k\b", low))
        f["colour"] = _find(r"colou?r ([\w' ]+?)(?:,|$)", line)
    r = d.get("reading")
    if isinstance(r, dict):
        for k_in, k_out in (("power", "power"), ("mode", "mode"), ("target", "target"), ("fan", "fan"),
                            ("swing", "swing"), ("night", "night"), ("light", "light"), ("speed", "speed"),
                            ("yuragi", "yuragi"), ("brightness", "brightness"), ("colour", "colour"),
                            ("white", "white"), ("room", "room_temp"), ("roomTemp", "room_temp"),
                            ("indoor", "room_temp"), ("temperature", "room_temp")):
            v = r.get(k_in)
            if v is not None and not (k_in == "room" and isinstance(v, str) and _num(v) is None):
                f[k_out] = _num(v) if k_out in ("target", "speed", "brightness", "white", "room_temp") else v
    if isinstance(f.get("white"), str):
        f["white"] = _num(f["white"])
    f["remembered"] = bool(d.get("remembered"))
    p = d.get("problem")
    f["problem"] = (str(p.get("message") or p.get("reason") or "not answering") if isinstance(p, dict)
                    else (str(p) if p else None))
    if not f["problem"] and re.search(r"not answering|can't reach|unreachable", low):
        f["problem"] = "not answering"
    return {k: v for k, v in f.items() if v is not None}


def _row(*pairs: tuple[str, Any]) -> list[list[str]]:
    return [[k, _word(v)] for k, v in pairs if v is not None and v != ""]


def device_card(room: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    kind = str(d.get("kind") or "").lower()
    room_name = str(room.get("name") or "")
    f = facts(d)
    on = f.get("power")
    card: dict[str, Any] = {
        "id": f"home-{room.get('id') or room_name}-{d.get('id') or d.get('name')}".replace(" ", "_"),
        "kind": "home", "device": kind,
        "label": f"{_NAMES.get(kind, str(d.get('name') or 'DEVICE').upper())} // {room_name.upper()}",
        "room": room_name, "name": str(d.get("name") or ""), "power": on,
        "remembered": f["remembered"],
    }
    if kind == "fan" and str(d.get("name") or "").strip().lower() not in ("fan", ""):
        card["label"] = f"{str(d.get('name')).upper()} // {room_name.upper()}"
    if f.get("problem"):
        card.update(state="problem", title="NO REPLY", note=f"Device {f['problem'].rstrip('.')}.",
                    w=288, h=150, power=None)
        return card
    if on is False:
        rows = _row(("ROOM", _deg(f.get("room_temp")) or None))
        if kind == "aircon" and f.get("target") is not None:
            rows += _row(("LAST", f"{(f.get('mode') or '').upper()} {_deg(f.get('target'))}".strip()))
        if kind == "fan" and f.get("speed") is not None:
            rows += _row(("LAST SPEED", int(f["speed"])))
        if kind == "light" and f.get("brightness") is not None:
            rows += _row(("LAST", f"{int(f['brightness'])}%"))
        card.update(state="off", title="OFF", rows=rows, w=264, h=124 + (20 if f["remembered"] else 0))
        if f["remembered"]:
            card["tag"] = "REMEMBERED"
        return card
    card["state"] = "on" if on else "unknown"
    if kind == "aircon":
        t, room_t = f.get("target"), f.get("room_temp")
        card.update(big=_deg(t) or _word(f.get("mode") or "ON"),
                    caption=["SET POINT" if t is not None else "MODE",
                             f"ROOM {_deg(room_t)}" if room_t is not None else ""],
                    rows=_row(("MODE", f.get("mode")), ("FAN", f.get("fan")), ("SWING", f.get("swing"))),
                    target=t, w=420, h=200)
        if t is not None:
            card["meter"] = {"type": "track", "min": 18, "max": 32, "value": t, "mark": room_t,
                             "ticks": ["18°", "25°", "32°"]}
            card["h"] = 212
    elif kind == "light":
        b = f.get("brightness")
        card.update(big=str(int(b)) if b is not None else "ON", caption=["%", "BRIGHT"] if b is not None else ["", ""],
                    rows=_row(("WHITE", f"{int(f['white'])} K" if f.get("white") else None),
                              ("COLOUR", f.get("colour"))),
                    w=300, h=164)
        if b is not None:
            card["meter"] = {"type": "dashes", "min": 0, "max": 100, "value": b}
            card["h"] = 184
        if f.get("white"):
            card["meter2"] = {"type": "track", "min": 2700, "max": 6500, "value": f["white"],
                              "ticks": ["WARM 2700", "COLD 6500"]}
            card["h"] += 36
    elif kind == "fan":
        s = f.get("speed")
        card.update(big=str(int(s)) if s is not None else "ON",
                    caption=["OF 9", "SPEED"] if s is not None else ["", ""],
                    rows=_row(("LIGHT", f.get("light")), ("YURAGI", f.get("yuragi"))), w=324, h=160)
        if s is not None:
            card["meter"] = {"type": "blocks", "min": 0, "max": 9, "value": s}
            card["h"] += 20
    elif kind == "purifier":
        mode = f.get("mode")
        card.update(title=_word(mode or "ON"), rows=_row(("NIGHT", f.get("night")), ("LIGHT", f.get("light"))),
                    w=288, h=124)
        if mode in ("low", "medium", "high", "auto"):
            card["steps"] = {"options": ["LOW", "MEDIUM", "HIGH", "AUTO"], "value": mode.upper()}
            card["h"] = 160
    else:
        card.update(title=_word("ON" if on else "?"), w=264, h=124)
    if f["remembered"]:
        card["tag"] = "REMEMBERED"
        card["note"] = "Shows the last setting. No read-back."
        card["h"] += 28
    return card


def _picked(data: dict[str, Any], room: str = "", kind: str = "", device: str = "",
            same=lambda a, b: str(a or "").strip().casefold() == str(b or "").strip().casefold()):
    for r in data.get("rooms") or []:
        if room and not (same(r.get("name"), room) or same(r.get("id"), room)):
            continue
        for d in r.get("devices") or []:
            if kind and not same(d.get("kind"), kind):
                continue
            if device and not same(d.get("name"), device):
                continue
            yield r, d


def home_cards(data: dict[str, Any], room: str = "", kind: str = "", device: str = "",
               outside: float | None = None, same=None) -> list[dict[str, Any]]:
    """The widgets for one read: every device in Chu Lai, so the rest of the home's statuses show
    beside the one asked about. The devices asked about come first. A read of the whole home adds
    a summary and a temperature chart. Nothing asked about that exists means no widgets."""
    whole = not (room or kind or device)
    asked = list(_picked(data, room, kind, device, same) if same else _picked(data, room, kind, device))
    if not asked:
        return []
    ids = {id(d) for _, d in asked}
    picked = asked + [(r, d) for r, d in _picked(data) if id(d) not in ids]
    devices = [device_card(r, d) for r, d in picked]
    out: list[dict[str, Any]] = []
    if whole:
        temps: dict[str, float] = {}
        for r, d in picked:
            t = facts(d).get("room_temp")
            if t is not None:
                temps.setdefault(str(r.get("name") or ""), t)
        on = sum(1 for c in devices if c.get("power"))
        bits = [f"{n} {round(t)}°" for n, t in temps.items()]
        if outside is not None:
            bits.append(f"Outside {round(outside)}°")
        rooms = len({str(r.get("name")) for r, _ in picked})
        out.append({"id": "home-summary", "kind": "home", "device": "summary", "label": "HOME // RIGHT NOW",
                    "big": str(on), "caption": [f"OF {len(devices)}", "DEVICES ON"],
                    "note": (". ".join(bits) + ".") if bits else f"{rooms} rooms.", "w": 264, "h": 180})
        items = [{"label": n.upper()[:11], "value": float(t)} for n, t in temps.items()]
        if outside is not None:
            items.append({"label": "OUTSIDE", "value": float(round(outside, 1))})
        if items:
            peak = max(items, key=lambda i: i["value"])["label"]
            out.append({"id": "home-temp", "kind": "hbars", "label": "TEMP // °C", "items": items[:6],
                        "peak": peak, "max": max(32.0, max(i["value"] for i in items)),
                        "w": 352, "h": 64 + 26 * len(items[:6])})
    if not out:
        return devices[:MAX_HOME_CARDS]
    return [out[0], *devices[: MAX_HOME_CARDS - len(out)], *out[1:]]
