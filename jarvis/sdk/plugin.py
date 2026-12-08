"""Plugin base class and the ``@tool`` decorator."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from .schema import params_schema

Scheduling = Literal["interrupt", "when_idle", "silent"]
Tier = Literal["core", "extra"]
SettingKind = Literal["text", "password", "toggle", "number"]

_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")


@dataclass(frozen=True)
class Setting:
    """One field in a plugin's settings form."""

    key: str
    label: str
    kind: SettingKind = "text"
    default: Any = ""
    placeholder: str = ""
    help: str = ""

    def to_json(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "kind": self.kind, "default": self.default,
                "placeholder": self.placeholder, "help": self.help}


@dataclass
class ToolSpec:
    """A tool as the loader sees it: its schema plus the bound function to call."""

    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., Any]
    plugin_id: str = ""
    scheduling: Scheduling = "when_idle"
    blocking: bool = True
    tier: Tier = "core"
    brief: str = ""
    timeout: float = 60.0
    wants_ctx: bool = True
    arg_names: tuple[str, ...] = field(default_factory=tuple)

    def declaration(self) -> dict[str, Any]:
        """The provider-neutral declaration (JSON Schema parameters)."""
        return {"name": self.name, "description": self.description, "parameters": self.parameters,
                "scheduling": self.scheduling, "blocking": self.blocking, "tier": self.tier,
                "brief": self.brief or self.description[:80]}


def tool(description: str, *, name: str | None = None, scheduling: Scheduling = "when_idle",
         blocking: bool = True, tier: Tier = "core", brief: str = "", timeout: float = 60.0
         ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Mark a plugin method as a tool the model can call.

    Parameters come from the method signature. Describe each one in an ``Args:`` section of
    the docstring. ``ctx`` is passed in when the method asks for it.
    """

    def wrap(fn: Callable[..., Any]) -> Callable[..., Any]:
        fn.__jarvis_tool__ = {  # type: ignore[attr-defined]
            "description": description, "name": name or fn.__name__, "scheduling": scheduling,
            "blocking": blocking, "tier": tier, "brief": brief, "timeout": timeout,
        }
        return fn

    return wrap


class Plugin:
    """Base class for every plugin. Subclass it and add ``@tool`` methods."""

    id: str = ""
    title: str = ""
    description: str = ""
    settings: list[Setting] = []
    enabled_by_default: bool = True

    def prompt_context(self, ctx: Any) -> str:
        """Optional text added to the system prompt each session (cut at 6000 characters)."""
        return ""

    async def start(self, ctx: Any) -> None:
        """Called once when JARVIS starts, for plugins that run background loops."""

    async def stop(self) -> None:
        """Called once when JARVIS shuts down."""

    async def test(self, ctx: Any, values: dict[str, Any]) -> str:
        """Backs the TEST button in the settings form. Return a short message."""
        return "Nothing to test."

    # The loader calls this; plugins don't need to.
    def tool_specs(self) -> list[ToolSpec]:
        specs: list[ToolSpec] = []
        for attr in dir(type(self)):
            raw = getattr(type(self), attr, None)
            meta = getattr(raw, "__jarvis_tool__", None)
            if not meta:
                continue
            bound = getattr(self, attr)
            tool_name = meta["name"]
            if not _NAME.match(tool_name):
                raise ValueError(f"tool name {tool_name!r} must match {_NAME.pattern}")
            schema, arg_names, wants_ctx = params_schema(raw)
            specs.append(ToolSpec(
                name=tool_name, description=meta["description"], parameters=schema, func=bound,
                plugin_id=self.id, scheduling=meta["scheduling"], blocking=meta["blocking"],
                tier=meta["tier"], brief=meta["brief"], timeout=meta["timeout"], wants_ctx=wants_ctx,
                arg_names=arg_names,
            ))
        return sorted(specs, key=lambda s: s.name)

    @classmethod
    def validate(cls) -> None:
        if not cls.id or not _NAME.match(cls.id):
            raise ValueError(f"plugin id {cls.id!r} must match {_NAME.pattern}")
        keys = [s.key for s in cls.settings]
        if len(keys) != len(set(keys)):
            raise ValueError("plugin settings have duplicate keys")


def is_coroutine(fn: Callable[..., Any]) -> bool:
    return inspect.iscoroutinefunction(fn)
