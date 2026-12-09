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


def read(url: str, timeout: float = 8.0) -> dict[str, Any]:
    """{url, title, source, published, image, paragraphs, error} for one article."""
    real = resolve(url) if is_google_news(url) else url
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
