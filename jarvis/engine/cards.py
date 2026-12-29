"""Report cards built from the old tools' text: one card per news story, and a weather card."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

MAX_CARDS = 8  # the HUD has eight landing spots

_STATUS = re.compile(r"^\s*status=\w+.*$", re.M)
_WRAP = re.compile(r"<<<UNTRUSTED source=[^>]*>>>\n?|\n?<<<END UNTRUSTED>>>")


def _clean(text: str) -> str:
    return _STATUS.sub("", _WRAP.sub("", str(text or ""))).strip()


# --- news --------------------------------------------------------------------------------

_ITEM = re.compile(r"^\s*(\d+)[.)]\s+(.*?)\s*(?:\[([^\]]+)\])?\s*$")


def news_items(text: str) -> list[dict[str, str]]:
    """Stories from web_search's news list: "1. Title  [Source]", then a snippet and a URL."""
    items: list[dict[str, str]] = []
    for line in _clean(text).splitlines():
        m = _ITEM.match(line)
        if m and m.group(2):
            items.append({"title": m.group(2).strip(), "source": (m.group(3) or "").strip(), "snippet": "", "url": ""})
            continue
        s = line.strip()
        if not items or not s:
            continue
        if s.startswith(("http://", "https://")):
            if not items[-1]["url"]:
                items[-1]["url"] = s.split()[0]
        elif not items[-1]["snippet"]:
            items[-1]["snippet"] = s
    return items


def news_cards(label: str, text: str, limit: int = 6) -> list[dict[str, Any]]:
    items = news_items(text)[:limit]
    cards = []
    for i, it in enumerate(items, 1):
        src = it["source"].upper()
        card = {"id": f"news-{i}", "kind": "news", "label": f"NEWS // {i:02d}" + (f" · {src}" if src else ""),
                "title": it["title"], "body": it["snippet"], "n": i}
        if it["url"]:
            card.update(url=it["url"], source=it["source"])
        cards.append(card)
    return cards


# --- weather -----------------------------------------------------------------------------

_NUM = r"(-?\d+(?:\.\d+)?)"


def _sky(word: str) -> str:
    """MET Norway's symbol words ("heavyrain", "partlycloudy") as plain words."""
    w = word.strip().lower().replace("_", " ")
    for joined, spaced in (("heavyrain", "heavy rain"), ("lightrain", "light rain"),
                           ("partlycloudy", "partly cloudy"), ("clearsky", "clear sky"),
                           ("rainshowers", "rain showers"), ("lightrainshowers", "light rain showers"),
                           ("heavyrainshowers", "heavy rain showers"), ("andthunder", " and thunder")):
        w = w.replace(joined, spaced)
    return w.strip()


def _deg(v: str) -> str:
    return f"{round(float(v))}°"


def weather_card(text: str) -> dict[str, Any] | None:
    """One card from weather_report's text, or None when it isn't a forecast."""
    t = _clean(text)
    head = re.search(r"Weather for ([^,\n]+)", t)
    now = re.search(r"NOW:\s*([^,\n]+),\s*" + _NUM + r"°C(?:\s*\(feels " + _NUM + r"°C\))?([^\n]*)", t)
    if not head or not now:
        return None
    rest = now.group(4) or ""
    hum = re.search(r"humidity " + _NUM + "%", rest)
    wind = re.search(r"wind " + _NUM + r" ?km/h", rest)
    details = []
    if now.group(3):
        details.append(f"FEELS {_deg(now.group(3))}")
    if hum:
        details.append(f"HUMIDITY {round(float(hum.group(1)))}%")
    if wind:
        details.append(f"WIND {round(float(wind.group(1)))} KM/H")
    lines = []
    today = re.search(r"TODAY:\s*([^,\n]+),\s*" + _NUM + r"\.\." + _NUM + r"°C(?:,\s*" + _NUM + " mm rain)?", t)
    if today:
        rain = f" · {today.group(4)} MM RAIN" if today.group(4) else ""
        lines.append(f"TODAY {_deg(today.group(2))}–{_deg(today.group(3))} · {_sky(today.group(1)).upper()}{rain}")
    days = []
    nxt = re.search(r"NEXT DAYS:\s*(.*)", t)
    if nxt:
        day_re = r"(\d{4}-\d{2}-\d{2}):\s*([^,;]+),\s*" + _NUM + r"\.\." + _NUM + "°C"
        for d, sky, lo, hi in re.findall(day_re, nxt.group(1)):
            try:
                day = date.fromisoformat(d).strftime("%a").upper()
            except ValueError:
                day = d[5:]
            days.append({"label": day, "lo": round(float(lo)), "hi": round(float(hi)), "sky": _sky(sky)})
    return {"id": "weather", "kind": "weather", "label": f"WEATHER // {head.group(1).strip().upper()}",
            "value": _deg(now.group(2)), "title": _sky(now.group(1)).upper(), "body": " · ".join(details),
            "lines": lines, "days": days[:4]}


# --- web search --------------------------------------------------------------------------

_TIKTOK = re.compile(r"https?://(?:www\.|m\.)?tiktok\.com/@([\w.\-]+)/video/(\d+)")


def _host(url: str) -> str:
    m = re.match(r"https?://(?:www\.)?([^/]+)", url or "")
    return m.group(1).upper() if m else ""


def _trim(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


def _plain(text: str) -> str:
    """The model's answer without markdown: no **bold**, headings, bullets or links."""
    t = _clean(text)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"[*_`#>]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    return t


def tiktok_id(url: str) -> tuple[str, str] | None:
    m = _TIKTOK.search(url or "")
    return (m.group(1), m.group(2)) if m else None


def tiktok_card(query: str, video: dict[str, str]) -> dict[str, Any]:
    """A card that plays one TikTok inside the HUD with TikTok's own embed player."""
    title = _trim(video.get("title") or query, 90)
    who = video.get("author") or ""
    return {"id": "tiktok", "kind": "video", "label": "TIKTOK" + (f" // @{who.upper()}" if who else ""),
            "title": title, "src": f"https://www.tiktok.com/player/v1/{video['id']}?autoplay=0&loop=1&rel=0&music_info=1",
            "url": video.get("url", "")}


_RESULT = re.compile(r"^\s*\d+\.\s+(.+?)\s*$\n(?:^\s{2,}(?!Source:)(.+?)\s*$\n)?(?:^\s*Source:\s*(\S+))?", re.M)


def parse_results(text: str) -> list[dict[str, str]]:
    """The pages listed in a plain search result ("1. title / snippet / Source: url")."""
    out = []
    for m in _RESULT.finditer(_clean(text)):
        if m.group(3):
            out.append({"title": m.group(1), "snippet": m.group(2) or "", "url": m.group(3)})
    return out


def _points(answer: str, skip: int) -> list[str]:
    """The rest of a long answer, past the summary card, in a few readable pieces."""
    rest = _plain(answer)[skip:].strip()
    sentences = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", rest))
    out, cur = [], ""
    for snt in sentences:
        if len(cur) + len(snt) > 260 and cur:
            out.append(cur.strip())
            cur = ""
        cur += " " + snt
    if len(cur.strip()) > 40:
        out.append(cur.strip())
    return out[:3]


def search_cards(query: str, answer: str, results: list[dict[str, str]], images: list[dict[str, str]],
                 video: dict[str, str] | None) -> list[dict[str, Any]]:
    """A summary, a TikTok, up to two pictures and the top pages: at most MAX_CARDS widgets.

    Without pages (the page search was throttled or slow) the pages listed in the answer itself are
    used, and failing that the rest of a long answer becomes a few text widgets, so there is always
    something to read beside the pictures."""
    q = (query or "").strip()
    out: list[dict[str, Any]] = []
    if not results:
        results = parse_results(answer)
    summary = _trim(_plain(answer), 420)
    if summary and not re.match(r"^(Search results for|No results)", summary):
        out.append({"id": "summary", "kind": "text", "slot": 2, "label": f"SEARCH // {q.upper()[:30]}",
                    "title": q.upper()[:28], "body": summary})
    if video:
        out.append(tiktok_card(q, video))
    for i, im in enumerate(images[:2], 1):
        src = f" · {im['source'].upper()}" if im.get("source") else ""
        out.append({"id": f"img-{i}", "kind": "image", "label": f"IMAGE // {i:02d}{src}",
                    "src": im["image"], "body": _trim(im.get("title", ""), 80),
                    **({"url": im["url"], "source": im.get("source") or _host(im["url"]).title()}
                       if str(im.get("url") or "").startswith("http") else {})})
    seen = set()
    n = 0
    for r in results:
        if len(out) >= MAX_CARDS:
            break
        url = r.get("url", "")
        if not r.get("title") or url in seen or tiktok_id(url):
            continue
        seen.add(url)
        n += 1
        out.append({"id": f"web-{n}", "kind": "news", "label": f"WEB // {n:02d} · {_host(url)}"[:44],
                    "title": _trim(r["title"], 90), "body": _trim(r.get("snippet", ""), 150), "n": n,
                    **({"url": url, "source": _host(url).title()} if url.startswith("http") else {})})
    if n == 0 and summary and not summary.startswith(("Search results for", "No results")):
        cut = len(summary.rstrip("…").rsplit(" ", 1)[0]) if summary.endswith("…") else len(_plain(answer))
        for i, pt in enumerate(_points(answer, cut), 1):
            if len(out) >= MAX_CARDS:
                break
            out.append({"id": f"point-{i}", "kind": "news", "label": f"MORE // {i:02d} · {q.upper()[:24]}",
                        "body": _trim(pt, 300)})
    if not out:  # nothing parsed: keep the old single card
        out.append({"id": "summary", "kind": "text", "label": f"SEARCH // {q.upper()[:30]}",
                    "body": _trim(_clean(answer), 900)})
    return out[:MAX_CARDS]
