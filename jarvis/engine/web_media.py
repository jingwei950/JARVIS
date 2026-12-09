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
import time
import urllib.parse
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path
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
          "https://search.brave.com/search?q={q}",
          "https://www.mojeek.com/search?q={q}",
          "https://www.bing.com/search?q={q}&count=30",
          "https://html.duckduckgo.com/html/?q={q}")
_REST: dict[str, float] = {}  # host -> time it may be asked again (after it refused or came back empty)
REST_SECONDS = 15 * 60


def _first_video(text: str) -> tuple[str, str] | None:
    for _ in range(2):  # links can be URL-encoded twice
        text = urllib.parse.unquote(text)
    return tiktok_id(text)


def _from_pages(query: str) -> tuple[str, str] | None:
    q = urllib.parse.quote_plus(f"site:tiktok.com {query}")
    slug = urllib.parse.quote("-".join(re.findall(r"\w+", query.lower())))
    for page in _PAGES:
        host = page.split("/")[2]
        if _REST.get(host, 0) > time.time():
            continue  # it turned us away recently; asking again only makes that last longer
        try:
            req = urllib.request.Request(page.format(q=q, slug=slug),
                                         headers={"User-Agent": _UA, "Accept-Language": "en"})
            with urllib.request.urlopen(req, timeout=4) as r:
                body = r.read(800_000).decode("utf-8", "replace")
                status = r.status
            hit = _first_video(body) if status == 200 else None
            if hit:
                return hit
            if status != 200 or len(body) < 20_000:
                _REST[host] = time.time() + REST_SECONDS
        except Exception as e:  # noqa: BLE001
            _REST[host] = time.time() + REST_SECONDS
            log.info("tiktok lookup on %s failed: %s", host, e)
    return None


# Videos found before, so a search engine that is throttling us doesn't empty the widget.
def _cache_file() -> Path:
    from jarvis import compat

    return Path(getattr(compat, "ROOT", Path(__file__).resolve().parents[2])) / "memory" / "tiktok_cache.json"


def _cache_load() -> dict[str, Any]:
    try:
        return json.loads(_cache_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _cache_save(query: str, video: dict[str, str]) -> None:
    data = _cache_load()
    data[query.lower().strip()] = {**video, "at": time.time()}
    if len(data) > 200:
        for k in sorted(data, key=lambda k: data[k].get("at", 0))[: len(data) - 200]:
            data.pop(k, None)
    try:
        f = _cache_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data), "utf-8")
    except OSError:
        pass


_FILLER = {"the", "and", "for", "with", "news", "latest", "recent", "today", "new", "about", "what", "how",
           "who", "best", "top", "this", "that", "week", "year", "2025", "2026", "2027", "update", "updates"}


def _topic(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{3,}", text.lower()) if w not in _FILLER}


def _from_cache(query: str) -> dict[str, str] | None:
    """The same query, or one about the same thing: nearly all of the topic words shared both ways
    (a single shared word like "recent" once put a Jensen Huang clip beside a smart-glasses search)."""
    data, q = _cache_load(), query.lower().strip()
    if q in data:
        return {k: v for k, v in data[q].items() if k != "at"}
    words = _topic(q)
    if not words:
        return None
    best, score = None, 0.0
    for k, v in data.items():
        other = _topic(k)
        if not other:
            continue
        shared = len(words & other)
        sc = min(shared / len(words), shared / len(other))
        if shared >= min(2, len(words)) and sc >= 0.75 and sc > score:
            best, score = v, sc
    return {k: v for k, v in best.items() if k != "at"} if best else None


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
        return _from_cache(query)
    author, vid = found
    url = f"https://www.tiktok.com/@{author}/video/{vid}"
    video = {"id": vid, "author": author, "url": url, "title": ""}
    try:
        meta = _oembed(url)
        video["title"] = meta.get("title") or ""
        video["author"] = meta.get("author_unique_id") or author
    except Exception as e:  # noqa: BLE001 — the player works without the caption
        log.info("tiktok oembed failed: %s", e)
    _cache_save(query, video)
    return video


def on_topic(query: str, im: dict[str, Any]) -> bool:
    """A picture whose title or address shares a topic word with the query (a throttled image search
    once answered "recent Meta smart glasses" with an AWS Developer Day banner)."""
    words = _topic(query)
    if not words:
        return True
    text = " ".join(str(im.get(k) or "") for k in ("title", "url", "image")).lower()
    return any(w in text or (len(w) > 4 and w[:-1] in text) for w in words)


def _pictures(query: str) -> list[dict[str, Any]]:
    found = _ws().image_results(query, 12) or []
    good = [i for i in found if str(i.get("image", "")).startswith("https://") and on_topic(query, i)]
    if len(good) < len(found):
        log.info("pictures for %r: dropped %d off-topic", query, len(found) - len(good))
    return local_images(good[:6])


def _page_results(query: str) -> list[dict[str, Any]]:
    """Pages for a query: DuckDuckGo's web results, or its news results when those come back empty
    (it returns nothing, rather than an error, when it is throttling us)."""
    ws = _ws()
    for fetch in (ws.search_results, ws.news_results):
        try:
            found = fetch(query, 6) or []
        except Exception as e:  # noqa: BLE001
            log.info("pages %s: %s", getattr(fetch, "__name__", "?"), e)
            found = []
        if found:
            return found
    return []


def start(query: str) -> dict[str, Future]:
    """Start fetching pages, pictures (downloaded) and a TikTok for a query, in the background.

    Started as soon as a web search begins, so the widgets are ready when JARVIS starts answering."""
    _ws()  # import the search module here, not on the pool threads
    pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="search-media")
    jobs = {"pages": pool.submit(_page_results, query), "images": pool.submit(_pictures, query),
            "video": pool.submit(find_tiktok, query)}
    pool.shutdown(wait=False)
    return jobs


def result(jobs: dict[str, Future], name: str, empty: Any = None) -> Any:
    """A finished part's value, or ``empty`` if it failed or isn't done."""
    f = jobs.get(name)
    if f is None or not f.done() or f.exception():
        return empty
    return f.result() or empty


def gather(query: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str] | None]:
    """(pages, pictures, tiktok) for a query; each part is empty when its fetch fails or is slow."""
    jobs = start(query)
    wait(list(jobs.values()), timeout=DEADLINE + 4)
    return result(jobs, "pages", []), result(jobs, "images", []), result(jobs, "video")


def _fetch_image(im: dict[str, Any], folder: Path, timeout: float) -> dict[str, Any] | None:
    import hashlib

    url = str(im.get("image") or "")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "image/*"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — https only (checked above)
            kind = str(r.headers.get("Content-Type") or "")
            data = r.read(8_000_001)
    except Exception as e:  # noqa: BLE001 — try the next picture
        log.info("image %s: %s", url[:80], e)
        return None
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "image/avif": "avif"}.get(
        kind.split(";")[0].strip().lower())
    if not ext or not 2_000 < len(data) <= 8_000_000:
        return None
    path = folder / f"{hashlib.sha1(url.encode()).hexdigest()[:16]}.{ext}"
    path.write_bytes(data)
    return {**im, "file": str(path)}


def local_images(images: list[dict[str, Any]], want: int = 2, timeout: float = 4.0) -> list[dict[str, Any]]:
    """Download the pictures so the HUD shows them from disk: many sites refuse hot-linked images,
    which left an empty frame. Pictures that fail are skipped and the next one is tried."""
    if not images:
        return []
    folder = _cache_file().parent / "web_images"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for p in sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime)[:-40]:
            p.unlink(missing_ok=True)
    except OSError:
        return []
    with ThreadPoolExecutor(max_workers=4) as pool:
        done = list(pool.map(lambda im: _fetch_image(im, folder, timeout), images[: want + 4]))
    return [d for d in done if d][:want]


def download_tiktok(video: dict[str, str], timeout: float = 45.0) -> Path | None:
    """Fetch a TikTok's video file with yt-dlp, so the HUD can play it in its own <video> player.

    TikTok's embed player refuses to play inside an app window ("Watch this video on TikTok"), but
    the file itself needs no account. Files are kept in memory/tiktok_videos (gitignored), newest 20.
    """
    vid = str(video.get("id") or "")
    if not vid.isdigit():
        return None
    folder = _cache_file().parent / "tiktok_videos"
    target = folder / f"{vid}.mp4"
    if target.is_file() and target.stat().st_size > 10_000:
        return target
    try:
        import yt_dlp  # type: ignore[import-untyped]
    except ImportError:
        log.info("tiktok download: yt-dlp is not installed (pip install yt-dlp)")
        return None
    folder.mkdir(parents=True, exist_ok=True)
    url = video.get("url") or f"https://www.tiktok.com/@_/video/{vid}"
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": timeout / 3,
            "format": "best[ext=mp4][vcodec^=h264][filesize<?20M]/best[ext=mp4][filesize<?20M]/best[ext=mp4]",
            "outtmpl": str(folder / "%(id)s.%(ext)s"), "overwrites": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            got = Path(ydl.prepare_filename(info))
        caption = str((info or {}).get("description") or (info or {}).get("title") or "").strip()
        if caption and not video.get("title"):
            video["title"] = caption  # the card's caption, when the search gave none
    except Exception as e:  # noqa: BLE001 — the embed card stays
        log.info("tiktok download failed: %s", e)
        return None
    if got.is_file() and got != target:
        got.replace(target)
    if not target.is_file():
        return None
    old = sorted(folder.glob("*.mp4"), key=lambda p: p.stat().st_mtime)[:-20]
    for p in old:
        p.unlink(missing_ok=True)
    return target
