"""The JARVIS plugin SDK.

Everything the assistant can do is a plugin: the built-in tools in ``jarvis/builtin``
and your own in ``plugins/``. A plugin is a class with one or more ``@tool`` methods.

    from jarvis.sdk import Plugin, tool, Setting, Ctx, Result

    class Hello(Plugin):
        id = "hello"
        title = "Hello"

        @tool("Greet someone by name")
        async def hello(self, ctx: Ctx, name: str) -> Result:
            '''
            Args:
                name: Who to greet.
            '''
            return Result.done(f"Hello, {name}.")
"""

from .context import Ctx, HudApi
from .plugin import Plugin, Setting, ToolSpec, tool
from .result import Result

__all__ = ["Ctx", "HudApi", "Plugin", "Result", "Setting", "ToolSpec", "tool"]
