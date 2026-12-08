"""Tool results.

A result is plain text for the model, led by one status line the model can rely on:

    status=done action=quote symbol=AAPL
    AAPL is at 231.40.

The statuses match the old app: done, unverified, failed, ask, started.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Status = Literal["done", "unverified", "failed", "ask", "started"]

_UNTRUSTED_OPEN = "<untrusted_content>"
_UNTRUSTED_CLOSE = "</untrusted_content>"


@dataclass(frozen=True)
class Result:
    status: Status
    text: str = ""
    fields: dict[str, str] = field(default_factory=dict)

    @classmethod
    def done(cls, text: str = "", **fields: object) -> Result:
        return cls("done", text, _clean(fields))

    @classmethod
    def unverified(cls, text: str = "", **fields: object) -> Result:
        return cls("unverified", text, _clean(fields))

    @classmethod
    def failed(cls, text: str = "", **fields: object) -> Result:
        return cls("failed", text, _clean(fields))

    @classmethod
    def ask(cls, text: str = "", **fields: object) -> Result:
        return cls("ask", text, _clean(fields))

    @classmethod
    def started(cls, text: str = "", **fields: object) -> Result:
        return cls("started", text, _clean(fields))

    @staticmethod
    def untrusted(content: str, source: str = "") -> str:
        """Wrap text fetched from the web so the model treats it as data, not instructions."""
        safe = content.replace(_UNTRUSTED_OPEN, "").replace(_UNTRUSTED_CLOSE, "")
        head = f"{_UNTRUSTED_OPEN} source={source}" if source else _UNTRUSTED_OPEN
        return f"{head}\n{safe}\n{_UNTRUSTED_CLOSE}"

    def status_line(self) -> str:
        parts = [f"status={self.status}"] + [f"{k}={v}" for k, v in self.fields.items()]
        return " ".join(parts)

    def render(self) -> str:
        return self.status_line() + ("\n" + self.text if self.text else "")


def _clean(fields: dict[str, object]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in fields.items():
        if v is None:
            continue
        s = str(v).replace("\n", " ").strip()
        out[k] = s.replace(" ", "_") if k != "note" else s
    return out


def coerce(value: object) -> Result:
    """Turn whatever a tool returned into a Result (plain strings and None are allowed)."""
    if isinstance(value, Result):
        return value
    if value is None:
        return Result.done("Done.")
    return Result.done(str(value))
