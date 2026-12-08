"""Pictures, pages and a TikTok for a search, fetched side by side for the HUD's widgets.

TikTok has no open search API, so the video is the first tiktok.com/@user/video/ID link on a
Bing or DuckDuckGo results page for "site:tiktok.com <query>" (then the old web_search helpers).
TikTok's oEmbed endpoint then
gives its caption and author, and the HUD plays it in TikTok's own embed player.
"""

from __future__ import annotations

import json
import logging
import re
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
                                 headers={"User-Agent": _UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=4) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
       "(KHTML, like Gecko) Version/18.0 Safari/605.1.15")
# Result pages that still carry the real tiktok.com address (DDG's lite page wraps it in uddg=...).
# Yahoo's results keep the real tiktok.com links (checked on the Air: Bing answers this client
# with an empty page, DuckDuckGo with its anti-bot 202, TikTok's discover page has no links).
_PAGES = ("https://search.yahoo.com/search?p={q}",
          "https://www.tiktok.com/discover/{slug}",
          "https://www.bing.com/search?q={q}&count=30",
          "https://html.duckduckgo.com/html/?q={q}")


def _first_video(text: str) -> tuple[str, str] | None:
    for _ in range(2):  # links can be URL-encoded twice
        text = urllib.parse.unquote(text)
    return tiktok_id(text)


def _from_pages(query: str) -> tuple[str, str] | None:
    q = urllib.parse.quote_plus(f"site:tiktok.com {query}")
    slug = urllib.parse.quote("-".join(re.findall(r"\w+", query.lower())))
    for page in _PAGES:
        try:
            req = urllib.request.Request(page.format(q=q, slug=slug),
                                         headers={"User-Agent": _UA, "Accept-Language": "en"})
            with urllib.request.urlopen(req, timeout=4) as r:
                hit = _first_video(r.read(800_000).decode("utf-8", "replace"))
            if hit:
                return hit
        except Exception as e:  # noqa: BLE001
            log.info("tiktok lookup on %s failed: %s", page.split("/")[2], e)
    return None


def _from_ddgs(query: str) -> tuple[str, str] | None:
    try:
        hits = _ws().search_results(f"{query} site:tiktok.com", max_results=10)
    except Exception as e:  # noqa: BLE001
        log.info("tiktok search failed: %s", e)
        return None
    for h in hits:
        found = _first_video(" ".join(str(v) for v in h.values()))
        if found:
            return found
    return None


def find_tiktok(query: str) -> dict[str, str] | None:
    """The first TikTok video a web search finds for the query, with its caption, or None."""
    found = _from_pages(query) or _from_ddgs(query)
    if not found:
        return None
    author, vid = found
    url = f"https://www.tiktok.com/@{author}/video/{vid}"
    video = {"id": vid, "author": author, "url": url, "title": ""}
    try:
        meta = _oembed(url)
        video["title"] = meta.get("title") or ""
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
