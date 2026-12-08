"""A template for your own plugin. Copy it to ``plugins/my_plugin.py`` (no leading underscore).

Files that start with ``_`` are skipped by the loader, so this one never loads.
"""

from __future__ import annotations

from typing import Literal

from jarvis.sdk import Ctx, Plugin, Result, Setting, tool


class Example(Plugin):
    id = "example"
    title = "Example"
    description = "Shows the shape of a plugin."
    settings = [
        Setting("greeting", "Greeting", default="Hello"),
        Setting("api_key", "API key", kind="password"),
    ]

    def prompt_context(self, ctx: Ctx) -> str:
        return "The user likes short greetings."

    @tool("Greet someone, out loud or on screen.", scheduling="when_idle", tier="extra", brief="greet")
    async def greet(self, ctx: Ctx, name: str, how: Literal["say", "card"] = "say") -> Result:
        """
        Args:
            name: Who to greet.
            how: Say it out loud, or show it as a card.
        """
        text = f"{ctx.settings.get('greeting', 'Hello')}, {name}."
        if how == "card":
            ctx.hud.card(kind="headline", label="GREETING // DEMO", title=name.upper(), body=text)
        return Result.done(text, action="greet", name=name)

    async def test(self, ctx: Ctx, values: dict[str, object]) -> str:
        return "The key looks fine." if values.get("api_key") else "Add an API key first."
