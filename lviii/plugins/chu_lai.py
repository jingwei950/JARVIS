"""
Chu Lai home devices — read and change the aircons, air purifier, fan and
lights through Chu Lai's Home service.

The Home service runs at home and is reached over the tailnet, e.g.
http://100.x.y.z:7320. Every request carries `Authorization: Bearer <Home key>`.

    GET  /devices  -> {"rooms": [{"name", "devices": [{"name", "kind", "line", ...}]}]}
    POST /changes  {"room"?, "kind"?, "device"?, "command": {...}}
                   -> {"result": "done" | "whichRoom" | "whichDevice" | "notFound"
                                 | "refused" | "cantReach", "line": "..."}

The service writes the sentences: `line` is spoken as given. This plugin only
picks the request, maps the tool's settings to the service's command keys and
turns a missing key, a wrong key or an unreachable service into one sentence.

No confirmation step: every change it makes can be undone by another change.

Settings (⚙ PLUGIN SETTINGS → Chu Lai home), in plugin_config["chu_lai"]:
    address   the Home service, e.g. 100.x.y.z (http:// and :7320 are added)
    home_key  the Home key
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

NAMESPACE = "chu_lai"
DEFAULT_PORT = 7320
_TIMEOUT = 8          # a change waits ~1.2 s to read the device back

KINDS = ("aircon", "purifier", "fan", "light")

SAY_UNREACHABLE = ("The Home service isn't answering. If you're away from home, "
                   "check Tailscale is connected.")
SAY_BAD_KEY = ("The Home service turned down JARVIS's Home key. "
               "Paste the current one into JARVIS's settings.")
SAY_NO_ADDRESS = ("I don't know the Home service's address yet. Set it in "
                  "JARVIS's plugin settings, under Chu Lai home.")
SAY_NO_KEY = ("I don't have the Home key yet. Paste it into JARVIS's plugin "
              "settings, under Chu Lai home.")

PLUGIN = {
    "name": "chu_lai",
    "description": (
        "Read or change the user's home devices through Chu Lai: the aircons, "
        "the air purifier, the fan and the lights, by room and/or kind. Use it for "
        "'is the aircon on in my room?', 'what's on at home?', 'turn on the living "
        "room aircon, cool, 24', 'set the fan to 3', 'dim the light to 30', "
        "'purifier on night mode'. action='read' reports status; action='change' "
        "sets what is given. Give room and kind when the user says them; device only "
        "to tell two of the same kind in one room apart. Only pass the settings the "
        "user asked for. If the answer asks which room or device, ask the user and "
        "call again with their choice. Changes can be undone, so do not ask for "
        "confirmation."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["read", "change"],
                       "description": "read = report status; change = set the given settings"},
            "room": {"type": "STRING",
                     "description": "Room name as the user says it, e.g. \"Jw's room\", \"Living room\""},
            "kind": {"type": "STRING", "enum": list(KINDS),
                     "description": "Kind of device"},
            "device": {"type": "STRING",
                       "description": "Device name, only to tell two of one kind in a room apart"},
            "power": {"type": "BOOLEAN", "description": "On (true) or off (false), any kind"},
            # aircon
            "mode": {"type": "STRING", "enum": ["auto", "cool", "dry", "fan", "heat"],
                     "description": "Aircon mode"},
            "target": {"type": "NUMBER", "description": "Aircon set point in °C, 18 to 32"},
            "fan_speed": {"type": "STRING",
                          "description": "Aircon fan speed: auto, quiet, or 1 to 5"},
            "swing": {"type": "STRING", "enum": ["off", "vertical", "horizontal", "both"],
                      "description": "Aircon swing"},
            # purifier
            "purifier_mode": {"type": "STRING", "enum": ["auto", "low", "medium", "high"],
                              "description": "Air purifier mode"},
            "night_mode": {"type": "BOOLEAN", "description": "Air purifier night mode"},
            "light": {"type": "BOOLEAN", "description": "Air purifier's own light on/off"},
            # fan
            "speed": {"type": "INTEGER", "description": "Fan speed, 1 to 9"},
            "fan_light": {"type": "STRING", "enum": ["off", "low", "medium", "high"],
                          "description": "The fan's built-in light"},
            "yuragi": {"type": "BOOLEAN", "description": "Fan's 1/f Yuragi (natural breeze) mode"},
            # light
            "brightness": {"type": "INTEGER", "description": "Light brightness, 1 to 100"},
            "colour": {"type": "STRING", "description": "One of the user's saved Colour names"},
            "white": {"type": "STRING",
                      "description": "White tone: kelvin 2700 to 6500, or warm / white / cold"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    # Small local models get this instead of the description. They skipped
    # `action` and `power` with the bare one-liner, so it spells both out.
    "brief": ("Read or change home aircons, purifier, fan and lights. Always set "
              "action: 'read' for status, 'change' to set things. Turn on/off = "
              "action='change' with power=true/false. Settings: light brightness "
              "1-100, fan speed 1-9, the fan's own light = kind 'fan' with fan_light "
              "off/low/medium/high, aircon target in °C and mode. Pass room and "
              "kind when said."),
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "Chu Lai home",
    "fields": [
        {"key": "address", "label": "Home service address", "type": "text",
         "placeholder": "100.x.y.z  (http:// and :7320 are added)"},
        {"key": "home_key", "label": "Home key", "type": "password"},
    ],
    "action": {"label": "TEST CONNECTION", "run": lambda values: _test(values)},
}

# tool parameter -> (kind it belongs to, Home service command key)
_SETTING_KEYS = {
    "mode": ("aircon", "mode"), "target": ("aircon", "target"),
    "fan_speed": ("aircon", "fan"), "swing": ("aircon", "swing"),
    "purifier_mode": ("purifier", "mode"), "night_mode": ("purifier", "night"),
    "light": ("purifier", "light"),
    "speed": ("fan", "speed"), "fan_light": ("fan", "light"), "yuragi": ("fan", "yuragi"),
    "brightness": ("light", "brightness"), "colour": ("light", "colour"),
    "white": ("light", "white"),
}


class _Refused(Exception):
    """The Home service rejected the Home key (HTTP 401)."""


# ── Settings and transport ────────────────────────────────────────────────────

def _base_url(address: str) -> str:
    a = str(address or "").strip().rstrip("/")
    if "://" not in a:
        a = "http://" + a
    parts = urlsplit(a)
    host = parts.netloc
    if parts.port is None:
        host = f"{host}:{DEFAULT_PORT}"
    return f"{parts.scheme}://{host}"


def _settings() -> tuple[str, str]:
    from memory import config_manager
    cfg = config_manager.get_plugin_config(NAMESPACE)
    return str(cfg.get("address") or "").strip(), str(cfg.get("home_key") or "").strip()


def _request(method: str, base: str, key: str, path: str, body=None) -> dict:
    """One call. Raises _Refused on 401, requests' errors when unreachable."""
    import requests
    with requests.Session() as s:
        # The service is on the LAN or tailnet: never send it through a proxy.
        s.trust_env = False
        r = s.request(method, base + path, json=body, timeout=_TIMEOUT,
                      headers={"Authorization": f"Bearer {key}"})
    if r.status_code == 401:
        raise _Refused()
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError("the answer was not a JSON object")
    return data


# ── Read ──────────────────────────────────────────────────────────────────────

def _same(a, b) -> bool:
    return str(a or "").strip().casefold() == str(b or "").strip().casefold()


def _comparable(name) -> str:
    """A name as the Home service compares it (Chu Lai's find.ts): case,
    apostrophes and spaces between single letters ignored, so "J W's room",
    "jws room" and "Jw's room" are one."""
    words = re.sub(r"['\u2019\u2018`]", "", str(name or "").lower()).split()
    kept: list[str] = []
    after_letter = False
    for word in words:
        # "j w" -> "jw", and "j ws" (from "J W's") -> "jws".
        if after_letter and (len(word) == 1 or re.fullmatch(r"[^\W\d_]s", word)):
            kept[-1] += word
            after_letter = len(word) == 1
            continue
        kept.append(word)
        after_letter = bool(re.fullmatch(r"[^\W\d_]", word))
    return " ".join(kept)


def _same_name(a, b) -> bool:
    return _comparable(a) == _comparable(b)


def _sentence(text: str) -> str:
    text = str(text or "").strip()
    return text if text.endswith((".", "!", "?")) else text + "."


def _show(player, data: dict, room="", kind="", device="", whole=False) -> None:
    """Hand the devices to the HUD as widget cards, when the display has them."""
    show = getattr(player, "show_home", None) if player is not None else None
    if not callable(show):
        return
    try:
        show(data, room=str(room or ""), kind=str(kind or ""), device=str(device or ""),
             same=_same_name, whole=whole)
    except Exception as e:
        print(f"[chu_lai] cards failed: {e!r}")


def _read(base: str, key: str, p: dict, player=None) -> str:
    data = _request("GET", base, key, "/devices")
    room, kind, device = p.get("room"), p.get("kind"), p.get("device")
    lines = []
    for r in data.get("rooms") or []:
        if room and not (_same_name(r.get("name"), room) or _same(r.get("id"), room)):
            continue
        for d in r.get("devices") or []:
            if kind and not _same(d.get("kind"), kind):
                continue
            if device and not _same_name(d.get("name"), device):
                continue
            lines.append(_sentence(f"{d.get('name')} in {r.get('name')}: {d.get('line', '')}"))
    if lines:
        _show(player, data, room, kind, device, whole=not (room or kind or device))
        return " ".join(lines)
    what = f"{device or kind or 'device'}"
    where = f" in {room}" if room else " at home"
    article = "an" if what[:1].lower() in "aeiou" else "a"
    return f"I don't see {article} {what}{where}."


# ── Change ────────────────────────────────────────────────────────────────────

def _number_or_word(value):
    """'3' -> 3, '4000' -> 4000, 'quiet' -> 'quiet'."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else value
    text = str(value).strip().lower()
    return int(text) if text.isdigit() else text


def _check_range(name: str, value, lo: int, hi: int, what: str) -> str | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return f"The {what} has to be a number from {lo} to {hi}."
    if not lo <= v <= hi:
        return f"The {what} has to be from {lo} to {hi}; {v:g} is outside that."
    return None


def _build_change(p: dict) -> tuple[dict | None, str | None]:
    """(request body, None) or (None, sentence to say instead)."""
    kind = str(p.get("kind") or "").strip().lower() or None
    if kind and kind not in KINDS:
        return None, f"I can change aircons, the purifier, the fan and lights, not a {kind}."

    given = {k: p[k] for k in _SETTING_KEYS if p.get(k) is not None and p.get(k) != ""}
    kinds = {_SETTING_KEYS[k][0] for k in given}
    if not kind:
        if len(kinds) > 1:
            return None, "Which device should I change? Those settings belong to different kinds."
        kind = next(iter(kinds), None)
    # Only the settings that belong to this kind: a model may fill in extras.
    command = {}
    if p.get("power") is not None:
        command["power"] = bool(p["power"])
    for k, v in given.items():
        k_kind, key = _SETTING_KEYS[k]
        if k_kind != kind:
            continue
        if k == "target":
            bad = _check_range(k, v, 18, 32, "aircon set point")
            if bad:
                return None, bad
            v = _number_or_word(v)
        elif k == "speed":
            bad = _check_range(k, v, 1, 9, "fan speed")
            if bad:
                return None, bad
            v = int(float(v))
        elif k == "brightness":
            bad = _check_range(k, v, 1, 100, "brightness")
            if bad:
                return None, bad
            v = int(float(v))
        elif k in ("night_mode", "light", "yuragi"):
            v = bool(v)
        elif k in ("fan_speed", "white"):
            v = _number_or_word(v)
            if k == "white" and isinstance(v, int) and not 2700 <= v <= 6500:
                return None, "The white tone has to be from 2700 to 6500 kelvin, or warm, white or cold."
        elif k == "colour":
            v = str(v).strip()
        else:
            v = str(v).strip().lower()
        command[key] = v
    if not command:
        return None, "What should I change: power, or a setting such as mode or temperature?"

    body = {}
    for k in ("room", "kind", "device"):
        v = kind if k == "kind" else str(p.get(k) or "").strip()
        if v:
            body[k] = v
    body["command"] = command
    return body, None


_FALLBACK = {
    "done": "Done.",
    "whichRoom": "Which room?",
    "whichDevice": "Which device?",
    "notFound": "I couldn't find that device.",
    "refused": "The Home service wouldn't make that change.",
    "cantReach": "That device isn't answering.",
}


def _change(base: str, key: str, p: dict, player=None) -> str:
    body, say = _build_change(p)
    if say:
        return say
    data = _request("POST", base, key, "/changes", body)
    if data.get("result") == "done" and player is not None:
        try:  # the changed device's card shows its new state
            _show(player, _request("GET", base, key, "/devices"),
                  body.get("room", ""), body.get("kind", ""), body.get("device", ""))
        except Exception as e:
            print(f"[chu_lai] refresh after change failed: {e!r}")
    line = str(data.get("line") or "").strip()
    if line:
        return line
    return _FALLBACK.get(str(data.get("result")), "The Home service gave no answer I understand.")


# ── Entry point ───────────────────────────────────────────────────────────────

def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        text = _run(parameters or {}, player)
    except Exception as e:
        print(f"[chu_lai] failed: {e!r}")
        text = f"The Home service request failed: {e}"
    if player is not None:
        try:
            player.write_log(f"JARVIS: {text}")
        except Exception:
            pass
    return text


_OFF_WORDS = {"turn_off", "switch_off", "power_off", "off", "turnoff", "stop"}
_ON_WORDS = {"turn_on", "switch_on", "power_on", "on", "turnon", "start"}


# Other names small models give the settings, by the kind they belong to.
_ALIASES = {
    "level": "brightness", "value": "brightness", "percent": "brightness",
    "percentage": "brightness", "dim": "brightness", "dim_level": "brightness",
    "brightness_level": "brightness", "brightness_percent": "brightness",
    "temperature": "target", "temp": "target", "set_point": "target",
    "setpoint": "target", "target_temperature": "target",
    "color": "colour", "colour_name": "colour", "color_name": "colour",
    "kelvin": "white", "white_tone": "white", "colour_temperature": "white",
    "color_temperature": "white", "tone": "white",
    "state": "power", "on": "power", "switch": "power",
}
_NUMERIC = ("brightness", "speed", "target")
_TRUE = {"true", "on", "yes", "1", "start", "open"}
_FALSE = {"false", "off", "no", "0", "stop", "close"}


def _bool_of(v):
    if isinstance(v, bool) or v is None:
        return v
    t = str(v).strip().lower()
    return True if t in _TRUE else False if t in _FALSE else v


def _number_text(v):
    """'50%' -> '50', '24°C' -> '24', 'speed 3' -> '3'; other values unchanged."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v
    m = re.fullmatch(r"\D*?(\d+(?:\.\d+)?)\s*(%|percent|°?\s*c|degrees?)?\s*", str(v).strip().lower())
    return m.group(1) if m else v


_READ_WORDS = re.compile(r"^(read|status|get|check|show|list|query|state|what|is|are)\b")
_MODES = ("cool", "dry", "heat", "auto")


def _action_sentence(p: dict) -> dict:
    """gemma4 often puts the whole request in `action`: 'set brightness to 20%',
    'brightness 50', 'set to 50%', 'turn on the fan light'. Read the settings out
    of it, so the tool changes what was asked instead of reading the status."""
    raw = str(p.get("action") or "").strip()
    text = raw.lower().replace("_", " ")
    if not text or text in ("read", "change") or " " not in text and not re.search(r"\d", text):
        return p
    if _READ_WORDS.match(text):
        p["action"] = "read"
        return p
    kind = str(p.get("kind") or p.get("device") or "").strip().lower().rstrip("s")
    if "fan" in text and "light" in text and not kind:
        kind = "fan light"
        p.setdefault("device", "fan light")
    elif not kind:
        for k in ("aircon", "purifier", "fan", "light"):
            if re.search(rf"\b{k}s?\b", text):
                kind = k
                p.setdefault("kind", k)
                break
    found = False

    def put(key, value):
        nonlocal found
        if p.get(key) in (None, ""):
            p[key] = value
        found = True

    pct = re.search(r"(\d+)\s*(%|percent)", text) or re.search(r"brightness\D{0,6}(\d+)", text)
    deg = re.search(r"(\d+)\s*(°|degrees?|deg\b|c\b)", text) or \
        re.search(r"(?:temperature|temp|target)\D{0,6}(\d+)", text)
    spd = re.search(r"speed\D{0,6}(\d+)", text)
    if pct and kind in ("light", "", "lamp", "bulb"):
        put("brightness", int(pct.group(1)))
    if deg:
        put("target", int(deg.group(1)))
    if spd:
        put("fan_speed" if kind == "aircon" else "speed", int(spd.group(1)))
    if re.search(r"\b(off|turn off|switch off|shut)\b", text):
        put("power", False)
    elif re.search(r"\b(on|turn on|switch on)\b", text):
        put("power", True)
    for mode in _MODES:
        if re.search(rf"\b{mode}(ing)?\b", text) and kind in ("aircon", "ac", "air con"):
            put("mode", mode)
    if re.search(r"\bnight\s*mode\b", text):
        put("night_mode", "off" not in text)
    if found:
        p["action"] = "change"
    return p


def tidy(p: dict) -> dict:
    """Fix the shapes small local models invent: action='turn_off' means
    change with power off, device='fan' means kind='fan', level='50%' means
    brightness=50."""
    said = " ".join(str(p.get(k) or "") for k in ("action", "kind", "device")).lower()
    power_given = p.get("power") not in (None, "")
    p = _action_sentence(dict(p))
    for alias, real in _ALIASES.items():
        if alias in p and p.get(real) in (None, ""):
            p[real] = p.pop(alias)
    kind_said = str(p.get("kind") or p.get("device") or "").strip().lower()
    # "fan speed 3" on the fan is the fan's own speed, not an aircon setting.
    if kind_said.rstrip("s") == "fan" and p.get("fan_speed") not in (None, "") \
            and p.get("speed") in (None, ""):
        p["speed"] = p.pop("fan_speed")
    for key in _NUMERIC:
        if p.get(key) not in (None, ""):
            p[key] = _number_text(p[key])
    for key in ("power", "night_mode", "light", "yuragi"):
        if key in p:
            p[key] = _bool_of(p[key])
    action = str(p.get("action") or "").strip().lower().replace(" ", "_").replace("-", "_")
    if action in _OFF_WORDS or action in _ON_WORDS:
        p["action"] = "change"
        if p.get("power") is None or p.get("power") == "":
            p["power"] = action in _ON_WORDS
    device = str(p.get("device") or "").strip().lower()
    kind = str(p.get("kind") or "").strip().lower()
    if kind not in KINDS and kind.rstrip("s") in KINDS:
        kind = p["kind"] = kind.rstrip("s")
    for word, real in (("air con", "aircon"), ("air conditioner", "aircon"), ("ac", "aircon"),
                       ("air purifier", "purifier"), ("lamp", "light"), ("bulb", "light")):
        if kind == word:
            kind = p["kind"] = real
        if device == word:
            device = real
    plural = device[:-1] if device.endswith("s") else device
    named = device if device in KINDS else plural if plural in KINDS else ""
    if named and (not kind or kind == named):
        p["kind"] = named
        p.pop("device", None)
    return _fan_light(p, said, power_given)


_FAN_LIGHT_LEVELS = ("off", "low", "medium", "high")


_FAN_WORD = re.compile(r"\bfan(s|'s|s')?\b|fan[ _-]?light")
_LIGHT_WORD = re.compile(r"\blights?\b|fan[ _-]?light")
# Words a model puts in `device` when it means "the fan's light", not a real name.
_FAN_LIGHT_FILLER = {"fan", "fans", "fan's", "fans'", "light", "lights", "the", "on", "of",
                     "ceiling", "s", "its", "fan_light", "fanlight", "built", "in"}


def _fan_light(p: dict, said: str = "", power_given: bool = True) -> dict:
    """The fan's own light, however a small model splits it up.

    gemma4 named it in pieces: kind='light' with device='fan', kind='fan' with
    device='light', 'fan light' in device, the whole sentence in `action`, or
    kind='fan' with light=true (the PURIFIER's light setting). Each of those
    reached the ceiling light or the fan's power. If the request mentions both
    the fan and a light anywhere, it is the fan's light: fan_light takes
    off / low / medium / high, and plain "on" is high.

    `said` is the model's original action, kind and device; `power_given` is
    False when `power` only came from a verb like turn_on, so it switches the
    light rather than the fan."""
    p = dict(p)
    said = said.replace("_", " ") + " " + " ".join(
        str(p.get(k) or "") for k in ("kind", "device")).lower().replace("_", " ")
    mentions = (bool(_FAN_WORD.search(said)) and bool(_LIGHT_WORD.search(said))) \
        or p.get("fan_light") not in (None, "")
    if mentions:
        p["kind"] = "fan"
        device_words = set(re.sub(r"[^\w' ]", " ", str(p.get("device") or "").lower()).split())
        if device_words and device_words <= _FAN_LIGHT_FILLER:
            p.pop("device", None)
        if p.get("fan_light") in (None, ""):
            if p.get("light") not in (None, ""):
                p["fan_light"] = p.pop("light")
            elif isinstance(p.get("power"), bool):
                p["fan_light"] = "high" if p.pop("power") else "off"
    if str(p.get("kind") or "").lower() != "fan":
        return p
    if p.get("fan_light") in (None, "") and p.get("light") not in (None, ""):
        p["fan_light"] = p.pop("light")
    level = p.get("fan_light")
    if level in (None, ""):
        return p
    # "Turn on" was about the light: it must not also switch the fan on.
    if not power_given:
        p.pop("power", None)
    word = str(level).strip().lower()
    if isinstance(level, bool) or word in ("true", "on", "yes", "false", "no"):
        on = level if isinstance(level, bool) else word in ("true", "on", "yes")
        p["fan_light"] = "high" if on else "off"
    elif word in ("bright", "max", "full", "100"):
        p["fan_light"] = "high"
    elif word in ("dim", "min", "1"):
        p["fan_light"] = "low"
    elif word in ("mid", "half", "2", "50"):
        p["fan_light"] = "medium"
    elif word in _FAN_LIGHT_LEVELS:
        p["fan_light"] = word
    return p


def action_of(p: dict) -> str:
    """'read' or 'change'. A model that leaves `action` out (small local ones
    do) still meant something: any setting given means change, none means read."""
    action = str(p.get("action") or "").strip().lower()
    if action in ("read", "change"):
        return action
    given = any(p.get(k) is not None and p.get(k) != "" for k in ("power", *_SETTING_KEYS))
    return "change" if given else "read"


def _run(p: dict, player=None) -> str:
    p = tidy(p)
    action = action_of(p)
    address, key = _settings()
    if not address:
        return SAY_NO_ADDRESS
    if not key:
        return SAY_NO_KEY
    return _call(action, _base_url(address), key, p, player)


def _call(action: str, base: str, key: str, p: dict, player=None) -> str:
    import requests
    try:
        if action == "read":
            return _read(base, key, p, player)
        return _change(base, key, p, player)
    except _Refused:
        return SAY_BAD_KEY
    except (requests.ConnectionError, requests.Timeout):
        return SAY_UNREACHABLE
    except requests.HTTPError as e:
        code = e.response.status_code if e.response is not None else "?"
        return f"The Home service answered with an error, HTTP {code}."
    except ValueError:
        return "The Home service sent an answer I couldn't read."


def _test(values: dict) -> str:
    """Settings-form button: read the devices with the values as typed."""
    try:
        address = str(values.get("address") or "").strip()
        key = str(values.get("home_key") or "").strip()
        if not address:
            return "Enter the Home service address first."
        if not key:
            return "Enter the Home key first."
        text = _call("read", _base_url(address), key, {})
        return text if text in (SAY_UNREACHABLE, SAY_BAD_KEY) else "Connected. " + text
    except Exception as e:
        return f"Test failed: {e}"
