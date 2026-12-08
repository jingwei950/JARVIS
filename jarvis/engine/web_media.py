"""Pictures, pages and a TikTok for a search, fetched side by side for the HUD's widgets.

TikTok has no open search API, so the video is the first tiktok.com/@user/video/ID link that a
web search (DuckDuckGo, through the old web_search helpers) returns. TikTok's oEmbed endpoint then
gives its caption and author, and the HUD plays it in TikTok's own embed player.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

from .cards import tiktok_id

log = logging.getLogger("jarvis.media")

DEADLINE = 6.0  # seconds; whatever hasn't arrived by then is left out


def _ws() -> Any:
    from actions import web_search  # the vendored LVIII module (lviii/ is on sys.path)
    return web_search


def _oembed(url: str) -> dict[str, Any]:
    req = urllib.request.Request("https://www.tiktok.com/oembed?url=" + urllib.parse.quote(url, safe=""),
                                 headers={"User-Agent": "Mozilla/5.0 JARVIS"})
    with urllib.request.urlopen(req, timeout=4) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def find_tiktok(query: str) -> dict[str, str] | None:
    ws = _ws()
    hits: list[dict[str, Any]] = []
    for q in (f"{query} site:tiktok.com", f"{query} tiktok video"):
        try:
            hits = ws.search_results(q, max_results=10)
        except Exception as e:  # noqa: BLE001
            log.info("tiktok search failed: %s", e)
            hits = []
        hits = [h for h in hits if tiktok_id(h.get("url", ""))]
        if hits:
            break
    if not hits:
        return None
    url = hits[0]["url"]
    author, vid = tiktok_id(url)  # type: ignore[misc]
    video = {"id": vid, "author": author, "url": url, "title": hits[0].get("title", "")}
    try:
        meta = _oembed(url)
        video["title"] = meta.get("title") or video["title"]
        video["author"] = meta.get("author_unique_id") or author
    except Exception as e:  # noqa: BLE001 — the player works without the caption
        log.info("tiktok oembed failed: %s", e)
    return video


def gather(query: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str] | None]:
    """(pages, pictures, tiktok) for a query; each part is empty when its fetch fails or is slow."""
    ws = _ws()
    pool = ThreadPoolExecutor(max_workers=3)
    jobs = {
        "pages": pool.submit(ws.search_results, query, 6),
        "images": pool.submit(ws.image_results, query, 6),
        "video": pool.submit(find_tiktok, query),
    }
    wait(list(jobs.values()), timeout=DEADLINE)
    pool.shutdown(wait=False, cancel_futures=True)

    def got(name: str, empty: Any) -> Any:
        f = jobs[name]
        if not f.done() or f.exception():
            return empty
        return f.result() or empty

    images = [i for i in got("images", []) if str(i.get("image", "")).startswith("https://")]
    return got("pages", []), images, got("video", None)
