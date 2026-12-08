"""Finding, loading and running plugins.

Built-in tools live in ``jarvis/builtin`` and your own plugins in ``plugins/``. Each ``.py``
file or package there may define any number of ``Plugin`` subclasses. Names that start
with ``_`` are helpers and are skipped. A plugin that fails to import or validate is
logged and skipped; it never stops the others from loading.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import logging
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from jarvis.sdk import Ctx, Plugin, Result, ToolSpec
from jarvis.sdk.result import coerce

log = logging.getLogger("jarvis.plugins")

PROMPT_CONTEXT_LIMIT = 6000


@dataclass
class LoadError:
    source: str
    message: str


@dataclass
class Registry:
    plugins: dict[str, Plugin] = field(default_factory=dict)
    tools: dict[str, ToolSpec] = field(default_factory=dict)
    errors: list[LoadError] = field(default_factory=list)
    builtin_ids: set[str] = field(default_factory=set)
    enabled: dict[str, bool] = field(default_factory=dict)
    pool: ThreadPoolExecutor = field(default_factory=lambda: ThreadPoolExecutor(32, "jarvis-tool"))

    # --- loading ---------------------------------------------------------------------

    def add(self, plugin: Plugin, *, builtin: bool = False) -> None:
        type(plugin).validate()
        if plugin.id in self.plugins:
            raise ValueError(f"duplicate plugin id {plugin.id!r}")
        specs = plugin.tool_specs()
        for spec in specs:
            if spec.name in self.tools:
                owner = self.tools[spec.name].plugin_id
                raise ValueError(f"tool {spec.name!r} is already provided by {owner!r}")
        self.plugins[plugin.id] = plugin
        for spec in specs:
            self.tools[spec.name] = spec
        if builtin:
            self.builtin_ids.add(plugin.id)

    def is_enabled(self, plugin_id: str) -> bool:
        plugin = self.plugins.get(plugin_id)
        if plugin is None:
            return False
        return self.enabled.get(plugin_id, plugin.enabled_by_default)

    # --- what the model sees ---------------------------------------------------------

    def declarations(self) -> list[dict[str, Any]]:
        return [s.declaration() for s in self.tools.values() if self.is_enabled(s.plugin_id)]

    def prompt_context(self, ctx_for: Callable[[str], Ctx]) -> str:
        parts: list[str] = []
        for pid, plugin in self.plugins.items():
            if not self.is_enabled(pid):
                continue
            try:
                text = (plugin.prompt_context(ctx_for(pid)) or "").strip()
            except Exception as exc:  # noqa: BLE001
                log.warning("prompt_context of %s failed: %s", pid, exc)
                continue
            if text:
                parts.append(text[:PROMPT_CONTEXT_LIMIT])
        return "\n\n".join(parts)

    def summary(self) -> list[dict[str, Any]]:
        """For the HUD's plugin panel."""
        out = []
        for pid, plugin in sorted(self.plugins.items()):
            out.append({
                "id": pid, "title": plugin.title or pid, "description": plugin.description,
                "builtin": pid in self.builtin_ids, "enabled": self.is_enabled(pid),
                "tools": [s.name for s in self.tools.values() if s.plugin_id == pid],
                "settings": [s.to_json() for s in plugin.settings],
            })
        return out

    # --- running ---------------------------------------------------------------------

    async def run(self, name: str, args: dict[str, Any], ctx: Ctx) -> Result:
        spec = self.tools.get(name)
        if spec is None or not self.is_enabled(spec.plugin_id):
            return Result.failed(f"There is no tool called {name!r}.", tool=name)
        kwargs = {k: v for k, v in (args or {}).items() if k in spec.arg_names}
        if spec.wants_ctx:
            kwargs["ctx"] = ctx
        try:
            if inspect.iscoroutinefunction(spec.func):
                value = await asyncio.wait_for(spec.func(**kwargs), spec.timeout)
            else:
                loop = asyncio.get_running_loop()
                value = await asyncio.wait_for(
                    loop.run_in_executor(self.pool, lambda: spec.func(**kwargs)), spec.timeout)
        except TimeoutError:
            return Result.failed(f"Sir, {name} took longer than {spec.timeout:.0f} seconds and was stopped.",
                                 tool=name, reason="timeout")
        except TypeError as exc:
            return Result.failed(f"Sir, {name} was called with the wrong arguments: {exc}", tool=name)
        except Exception as exc:  # noqa: BLE001
            log.exception("tool %s failed", name)
            return Result.failed(f"Sir, the {spec.plugin_id!r} plugin failed: {exc}", tool=name)
        return coerce(value)

    async def start_all(self, ctx_for: Callable[[str], Ctx]) -> None:
        for pid, plugin in self.plugins.items():
            if self.is_enabled(pid):
                try:
                    await plugin.start(ctx_for(pid))
                except Exception as exc:  # noqa: BLE001
                    log.warning("start of %s failed: %s", pid, exc)

    async def stop_all(self) -> None:
        for plugin in self.plugins.values():
            try:
                await plugin.stop()
            except Exception:  # noqa: BLE001
                pass
        self.pool.shutdown(wait=False, cancel_futures=True)


def _import_path(path: Path, module_name: str) -> ModuleType:
    target = path / "__init__.py" if path.is_dir() else path
    spec = importlib.util.spec_from_file_location(module_name, target,
                                                  submodule_search_locations=[str(path)] if path.is_dir() else None)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise
    return module


def _friendly(exc: BaseException) -> str:
    if isinstance(exc, ModuleNotFoundError) and exc.name:
        return f"needs the Python package {exc.name!r}: run `pip install {exc.name}`"
    return f"{type(exc).__name__}: {exc}"


def _plugins_in(module: ModuleType) -> list[type[Plugin]]:
    found = []
    for obj in vars(module).values():
        if inspect.isclass(obj) and issubclass(obj, Plugin) and obj is not Plugin and obj.__module__ == module.__name__:
            found.append(obj)
    return found


def discover(registry: Registry, folder: Path, *, package: str, builtin: bool = False) -> None:
    if not folder.is_dir():
        return
    for path in sorted(folder.iterdir()):
        stem = path.stem
        if stem.startswith(("_", ".")):
            continue
        if path.is_file() and path.suffix != ".py":
            continue
        if path.is_dir() and not (path / "__init__.py").exists():
            continue
        try:
            module = _import_path(path, f"{package}.{stem}")
            classes = _plugins_in(module)
            if not classes:
                raise ValueError("defines no Plugin subclass")
            for cls in classes:
                registry.add(cls(), builtin=builtin)
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            msg = _friendly(exc)
            registry.errors.append(LoadError(str(path), msg))
            log.warning("skipped plugin %s: %s", path.name, msg)


def load_all(user_dir: Path, enabled: dict[str, bool] | None = None) -> Registry:
    registry = Registry(enabled=dict(enabled or {}))
    builtin_dir = Path(__file__).resolve().parent.parent / "builtin"
    discover(registry, builtin_dir, package="jarvis.builtin", builtin=True)
    discover(registry, user_dir, package="jarvis_user_plugins")
    return registry
