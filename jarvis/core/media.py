"""Local files the HUD may load (a video or picture JARVIS was asked to show), by random token.

Only files handed to ``share`` are served, so the HUD's /media route can't be used to read
anything else on the machine.
"""

from __future__ import annotations

import secrets
import urllib.parse
from pathlib import Path

_SHARED: dict[str, Path] = {}
_MAX = 32


def share(path: str | Path) -> str:
    """A URL path the HUD can load the file from."""
    p = Path(path).expanduser().resolve()
    token = next((t for t, known in _SHARED.items() if known == p), "")
    if not token:
        token = secrets.token_urlsafe(12)
        _SHARED[token] = p
        while len(_SHARED) > _MAX:
            _SHARED.pop(next(iter(_SHARED)))
    return f"/media/{token}/{urllib.parse.quote(p.name)}"


def lookup(token: str) -> Path | None:
    p = _SHARED.get(token)
    return p if p and p.is_file() else None


def source_url(source: str) -> str:
    """A local path becomes a /media URL; a web address is left as it is."""
    s = str(source or "")
    if s.startswith(("http://", "https://", "data:")):
        return s
    if s.startswith("file://"):
        s = urllib.parse.unquote(urllib.parse.urlparse(s).path)
    return share(s) if s and Path(s).expanduser().is_file() else s
