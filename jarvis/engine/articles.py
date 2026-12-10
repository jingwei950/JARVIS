"""The full text of a news article, for a news widget opened up by voice.

Fetches the page and keeps its readable paragraphs (trafilatura when it is installed, otherwise a
small standard-library reader that takes the <p> text inside the page's <article>). Google News
RSS links are redirect pages that need JavaScript, so they are first turned into the publisher's
own address through Google's own decoding endpoint.
"""

from __future__ import annotations

import html
import json
import logging
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any

log = logging.getLogger("jarvis.articles")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/18.0 Safari/605.1.15")
MAX_PARAS = 40
MAX_CHARS = 12_000


def _get(url: str, timeout: float = 8.0, data: bytes | None = None,
         headers: dict[str, str] | None = None) -> tuple[str, str]:
    """(final url, text) of a page."""
    h = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-GB,en;q=0.9"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(3_000_000)
        charset = r.headers.get_content_charset() or ""
        final = r.geturl()
    if not charset:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw[:4000], re.I)
        charset = m.group(1).decode() if m else "utf-8"
    try:
        return final, raw.decode(charset, "replace")
    except LookupError:
        return final, raw.decode("utf-8", "replace")


# --- Google News links ---------------------------------------------------------------------

_GN = re.compile(r"^https?://news\.google\.com/(?:rss/)?(?:articles|read)/([^?/#]+)")


def is_google_news(url: str) -> bool:
    return bool(_GN.match(url or ""))


def resolve(url: str, timeout: float = 6.0) -> str:
    """The publisher's address for a Google News link (the link itself when it can't be decoded)."""
    m = _GN.match(url or "")
    if not m:
        return url
    gid = m.group(1)
    try:
        _, page = _get(f"https://news.google.com/rss/articles/{gid}", timeout)
        sg = re.search(r'data-n-a-sg="([^"]+)"', page)
        ts = re.search(r'data-n-a-ts="([^"]+)"', page)
        if not sg or not ts:
            return url
        inner = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
                 f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{gid}",{ts.group(1)},"{sg.group(1)}"]')
        body = urllib.parse.urlencode({"f.req": json.dumps([[["Fbv4je", inner, None, "generic"]]])}).encode()
        _, out = _get("https://news.google.com/_/DotsSplashUi/data/batchexecute", timeout, data=body,
                      headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
        parsed = json.loads(out.split("\n\n", 1)[1])[:-2]
        real = json.loads(parsed[0][2])[1]
        return real if isinstance(real, str) and real.startswith("http") else url
    except Exception as e:  # noqa: BLE001 — the browser can still follow Google's link
        log.info("google news link: %s", e)
        return url


# --- reading a page ------------------------------------------------------------------------

_SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "button", "figcaption",
         "svg", "select", "template"}
_BLOCK = {"p", "h2", "h3", "li", "blockquote"}
_JUNK = re.compile(r"cookie|subscribe|sign up|sign in|newsletter|all rights reserved|advertisement|"
                   r"javascript|your browser|read more:|related:|follow us|share this", re.I)


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.article = 0
        self.block: str | None = None
        self.buf: list[str] = []
        self.paras: list[tuple[str, str, bool]] = []  # (tag, text, inside <article>)
        self.meta: dict[str, str] = {}
        self.in_title = False
        self.title = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content"):
                self.meta.setdefault(key, a["content"])
            return
        if tag == "title":
            self.in_title = True
        if tag in _SKIP:
            self.skip += 1
        elif tag == "article" or a.get("itemprop") == "articleBody":
            self.article += 1
        elif tag in _BLOCK and not self.skip and self.block is None:
            self.block, self.buf = tag, []
        elif tag == "br" and self.block:
            self.buf.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "article":
            self.article = max(0, self.article - 1)
        elif tag == self.block:
            text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
            if text:
                self.paras.append((tag, text, self.article > 0))
            self.block = None

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data
        if self.block and not self.skip:
            self.buf.append(data)


def _keep(tag: str, text: str) -> bool:
    if tag in ("h2", "h3"):
        return 8 <= len(text) <= 140 and not _JUNK.search(text)
    if tag == "li":
        return len(text) >= 80 and not _JUNK.search(text)
    return len(text) >= 40 and not (len(text) < 200 and _JUNK.search(text))


def _paragraphs(page: str) -> tuple[list[str], dict[str, str], str]:
    r = _Reader()
    try:
        r.feed(page)
        r.close()
    except Exception as e:  # noqa: BLE001 — keep what was read
        log.info("article reader: %s", e)
    inside = [(t, s) for t, s, a in r.paras if a]
    pool = inside if sum(len(s) for t, s in inside if t == "p") >= 200 else [(t, s) for t, s, _ in r.paras]
    out: list[str] = []
    for tag, text in pool:
        if _keep(tag, text) and text not in out:
            out.append(("## " + text) if tag in ("h2", "h3") else text)
    while out and out[-1].startswith("## "):
        out.pop()
    return out, r.meta, html.unescape(r.title).strip()


def _trafilatura(page: str, url: str) -> list[str]:
    try:
        import trafilatura  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return []
    try:
        text = trafilatura.extract(page, url=url, include_comments=False, include_tables=False) or ""
    except Exception as e:  # noqa: BLE001
        log.info("trafilatura: %s", e)
        return []
    return [p.strip() for p in text.split("\n") if len(p.strip()) >= 30]


def _cap(paras: list[str]) -> list[str]:
    out, n = [], 0
    for p in paras[:MAX_PARAS]:
        if n + len(p) > MAX_CHARS and out:
            break
        out.append(p)
        n += len(p)
    return out


# MSN's article pages are built by JavaScript and give no text, but MSN serves each article's
# content as JSON from its own content service, keyed by the id at the end of the address (ar-AA…).
_MSN = re.compile(r"^https?://(?:www\.)?msn\.com/([a-z]{2}-[a-z]{2})/.*?/(?:ar|vi|gm)-([A-Za-z0-9]+)")


def _msn(url: str, timeout: float) -> dict[str, Any] | None:
    m = _MSN.match(url or "")
    if not m:
        return None
    locale, aid = m.group(1), m.group(2)
    try:
        _, text = _get(f"https://assets.msn.com/content/view/v2/Detail/{locale}/{aid}", timeout,
                       headers={"Accept": "application/json"})
        data = json.loads(text)
    except Exception as e:  # noqa: BLE001
        log.info("msn content %s: %s", aid, e)
        return None
    body = str(data.get("body") or "")
    paras, _, _ = _paragraphs(f"<article>{body}</article>") if body else ([], {}, "")
    if not paras:  # a video or slideshow: its description, if any (too short to count as read)
        desc = html.unescape(re.sub(r"<[^>]+>", " ", str(data.get("abstract") or data.get("description") or "")))
        paras = [re.sub(r"\s+", " ", desc).strip()] if desc.strip() else []
    if not paras:
        return None
    provider = data.get("provider") or {}
    img = ""
    for res in data.get("imageResources") or []:
        img = str((res or {}).get("url") or "")
        if img:
            break
    return {"url": url, "title": html.unescape(str(data.get("title") or "")),
            "source": str(provider.get("name") or "") if isinstance(provider, dict) else "",
            "published": str(data.get("publishedDateTime") or "")[:10], "image": img,
            "paragraphs": _cap(paras), "error": ""}


def read(url: str, timeout: float = 8.0) -> dict[str, Any]:
    """{url, title, source, published, image, paragraphs, error} for one article."""
    real = resolve(url) if is_google_news(url) else url
    msn = _msn(real, timeout)
    if msn:
        return msn
    out: dict[str, Any] = {"url": real, "title": "", "source": "", "published": "", "image": "",
                           "paragraphs": [], "error": ""}
    try:
        final, page = _get(real, timeout)
    except Exception as e:  # noqa: BLE001
        out["error"] = f"couldn't load the page ({e})"
        return out
    out["url"] = final
    paras, meta, title = _paragraphs(page)
    better = _trafilatura(page, final)
    if sum(map(len, better)) > sum(map(len, paras)) * 0.8:
        paras = better
    out["paragraphs"] = _cap(paras)
    out["title"] = meta.get("og:title") or title
    out["source"] = meta.get("og:site_name", "")
    out["published"] = (meta.get("article:published_time") or meta.get("date") or "")[:10]
    img = meta.get("og:image") or meta.get("twitter:image") or ""
    out["image"] = urllib.parse.urljoin(final, img) if img else ""
    if not out["paragraphs"]:
        desc = meta.get("og:description") or meta.get("description") or ""
        if desc:
            out["paragraphs"] = [html.unescape(desc)]
        out["error"] = "the page didn't give its text (it may be behind a paywall or need JavaScript)"
    return out


# --- the same story from another outlet ------------------------------------------------------
#
# Some publishers can't be read here (MSN and Yahoo pages built by JavaScript, paywalls, a refused
# connection). Then the story is looked up by its headline and the first other outlet whose page
# does give its text is shown instead, saying where it came from.

MIN_TEXT = 200        # characters: less than this in fewer than three paragraphs is a teaser, not the story
ALT_TRIES = 6         # other outlets read at once
SAME_STORY = 0.4      # headline overlap for "the same story"; down to RELATED it is "related coverage"
RELATED = 0.25
ALT_DEADLINE = 14.0   # seconds for all of them
_NOT_ARTICLES = re.compile(r"tiktok\.com|youtube\.com|youtu\.be|instagram\.com|facebook\.com|//x\.com/|twitter\.com")
_FILLER = {"the", "a", "an", "and", "or", "of", "on", "in", "to", "for", "with", "by", "at", "as", "is", "are",
           "was", "were", "be", "it", "its", "from", "after", "over", "into", "about", "says", "said", "new",
           "this", "that", "has", "have", "will", "how", "what", "why", "who", "more", "than", "but", "not"}


def readable(art: dict[str, Any]) -> bool:
    paras = [p for p in art.get("paragraphs") or [] if not p.startswith("## ")]
    if art.get("error") or not paras:
        return False
    return len(paras) >= 3 or sum(map(len, paras)) >= MIN_TEXT


def _host(url: str) -> str:
    h = urllib.parse.urlsplit(url or "").hostname or ""
    return h[4:] if h.startswith("www.") else h


def _words(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (title or "").lower()) if len(w) > 2 and w not in _FILLER}


def same_story(a: str, b: str) -> float:
    """How much of headline a's wording headline b shares (0 … 1); 0 under two words in common."""
    wa, wb = _words(a), _words(b)
    shared = len(wa & wb)
    return shared / len(wa) if wa and shared >= 2 else 0.0


def read_story(url: str, title: str = "", source: str = "",
               search: Callable[[str], list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """read(url); when that page can't be read, the same story from another outlet that can.

    `search(headline)` gives [{title, url, source}] of coverage. An article from another outlet
    carries `via` (the outlet it was meant to come from) and `via_url` (that page's address)."""
    art = _titled(read(url), title)
    if readable(art) or not search or not title:
        return art
    try:
        rows = search(title) or []
    except Exception as e:  # noqa: BLE001
        log.info("other coverage of %r: %s", title, e)
        return art
    bad_hosts = {_host(url), _host(art.get("url") or "")} - {"", "news.google.com"}
    bad_src = (source or "").strip().lower()
    seen: set[str] = {url, art.get("url") or ""}
    picks: list[tuple[float, int, dict[str, Any]]] = []
    for i, r in enumerate(rows):
        u = str(r.get("url") or "")
        if not u.startswith("http") or u in seen or _NOT_ARTICLES.search(u) or _host(u) in bad_hosts:
            continue
        if bad_src and str(r.get("source") or "").strip().lower() == bad_src:
            continue
        score = same_story(title, str(r.get("title") or ""))
        if score >= RELATED:
            seen.add(u)
            picks.append((score, i, r))
    picks.sort(key=lambda p: (-p[0], p[1]))
    picks = picks[:ALT_TRIES]
    if not picks:
        log.info("no other outlet for %r", title)
        return _summarised(art, title, source)

    from concurrent.futures import ThreadPoolExecutor, wait

    pool = ThreadPoolExecutor(max_workers=len(picks))
    try:
        jobs = [pool.submit(read, str(r["url"])) for _, _, r in picks]
        wait(jobs, timeout=ALT_DEADLINE)
        for (score, _, r), job in zip(picks, jobs, strict=True):  # best match first, among those that finished
            if not job.done() or job.exception():
                continue
            alt = job.result()
            if readable(alt) and _host(alt.get("url") or "") not in bad_hosts:
                alt["source"] = alt.get("source") or str(r.get("source") or "") or _host(alt.get("url") or "")
                alt["via"] = source or _host(art.get("url") or url) or "the original page"
                alt["via_url"] = art.get("url") or url
                if score < SAME_STORY:  # not the same report: show its own headline, called related
                    alt["related"] = True
                    log.info("%r: %s couldn't be read, showing related %s", title, alt["via"], alt["url"])
                    return alt
                log.info("%r: %s couldn't be read, showing %s", title, alt["via"], alt["url"])
                return _titled(alt, title)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    log.info("no readable other outlet for %r", title)
    return _summarised(art, title, source)


def _titled(art: dict[str, Any], headline: str) -> dict[str, Any]:
    """The widget's headline where the page's own title is just the site's name ("MSN")."""
    t = str(art.get("title") or "").strip()
    generic = {str(art.get("source") or "").lower(), _host(art.get("url", ""))}
    if headline and (len(_words(t)) < 3 or t.lower() in generic):
        art["title"] = headline
    return art


def _summarised(art: dict[str, Any], title: str, source: str) -> dict[str, Any]:
    """Nothing readable anywhere: a few paragraphs on the story from a web search (grounded Google
    search, or DuckDuckGo and the local model on a machine that keeps background jobs local)."""
    try:
        from actions import web_search as ws  # the vendored LVIII module (lviii/ is on sys.path)
        text = ws.explain(
            "Explain this news story in 4 to 6 plain paragraphs of facts (who, what, when, why it matters), "
            f"no headings, bullet points or links: \"{title}\"" + (f" (reported by {source})" if source else ""),
            title)
    except Exception as e:  # noqa: BLE001 — out of quota and the like: keep the teaser
        log.info("summary of %r: %s", title, e)
        return art
    text = re.sub(r"\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"[*_`#>]+", "", text)
    paras = [re.sub(r"^\s*[-•]\s+", "", p).strip() for p in re.split(r"\n+", text)]
    paras = _cap([p for p in paras if len(p) >= 30])
    if not paras:
        return art
    return dict(art, paragraphs=paras, error="", via=source or _host(art.get("url") or "") or "the original page",
                via_url=art.get("url") or "", summary=True)
