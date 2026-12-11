# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

JARVIS is a personal voice assistant. Python 3.12+ is the brain: the voice loop, tools, plugins, routines and memory. A React and three.js HUD in `hud/` is the face. `python main.py` starts a FastAPI server on `127.0.0.1:7400` and opens the HUD in a pywebview window.

## Commands

```bash
pip install -r requirements-dev.txt      # pulls in requirements.txt (large: opencv, playwright, av, ...)
python -m pytest                          # tests/ only; asyncio_mode = auto
python -m pytest tests/test_sdk.py::test_result_rendering   # a single test
ruff check .                              # line length 120; lviii/ is excluded
python main.py --no-window                # headless; open http://127.0.0.1:7400
python main.py --debug                    # verbose logs
```

On macOS, `main.py` relaunches itself as JARVIS.app (so the camera and microphone can be allowed for the app) unless you pass `--no-app`.

The HUD:

```bash
cd hud && npm install
npm run dev         # :5173 with live reload; proxies /api and /ws to a running `python main.py --no-window`
npm run typecheck
npm run build       # writes hud/dist
```

`hud/dist` is committed so that running JARVIS needs no Node. After any change under `hud/src`, run `npm run build` and commit the rebuilt `hud/dist` in the same change.

Some of the old code has self-tests that pytest doesn't collect. Run them from inside `lviii/`: `python -m providers._tests` and `python -m plugins._chu_lai_tests`.

## Dependencies are enforced by a test

`tests/test_dependencies.py` scans every import in `lviii/`, `jarvis/`, `plugins/` and `main.py`. A new third-party import must go in `requirements.txt` and in `jarvis/core/deps.py`, in either `REQUIRED` or `OPTIONAL`. `REQUIRED` must match `requirements.txt` line for line. At startup, `deps.check()` turns any missing package into a MISSING PACKAGES card on the HUD.

## Architecture

### One event bus between Python and the HUD

`jarvis/core/bus.py`: any thread calls `bus.emit(type, payload)`, and `jarvis/server/app.py` forwards each event to every client on `/ws`. Commands from the HUD come back on the same socket and go through `bus.dispatch` to handlers registered with `bus.on`.

- New clients first get a snapshot: the last value of each `STICKY` event plus a short `HISTORY` of transcript and log events.
- Events in `LOSSY` (`audio.level`, `visemes`, `system`) are dropped for slow clients.

On the HUD side:

- `hud/src/api/types.ts` defines the protocol (`ServerEvent` and `Command`).
- `hud/src/store.ts` is a zustand store whose `apply()` reduces every server event.
- `hud/src/api/socket.ts` connects, reconnects and sends.

A new event or command needs both sides: the Python `emit` or `on`, plus `types.ts` and `store.ts`.

### Assistant and engines

`jarvis/core/assistant.py` has one `Assistant` per process. It owns the state, the settings (`config/settings.json`, via `jarvis/core/config.py`), the plugin registry and confirmations. It passes most HUD commands to the engine through `_to_engine`, so a new HUD command must also be listed in `_wire_commands`. HUD writes to settings are filtered by `HUD_SETTINGS`, and `Settings.public()` strips any key containing key, secret, token, pin, password or hash.

`jarvis/engine/__init__.py` picks the engine from the `engine` setting. `auto` resolves in this order:

1. `lviii`, when `lviii/` exists and `config/api_keys.json` has a `gemini_api_key`. This is the engine in real use.
2. `gemini` (`gemini_live.py`, the new Gemini Live loop), when the `gemini_api_key` setting or the `GEMINI_API_KEY` variable is set.
3. `demo`: no key needed. Use it for HUD design work.

### The LVIII bridge: where most of the behaviour lives

`lviii/` is the previous PyQt app, JARVIS-LVIII, kept as it was: its tools, plugins, routines, memory, the phone dashboard (`lviii/dashboard`), pipeline mode and providers (`lviii/providers`). It is excluded from ruff. Many of its files are committed with CRLF line endings; keep them CRLF when you edit them.

`jarvis/compat` puts `lviii/` on `sys.path`. In the old code, and in new code that reaches into it, `import core`, `actions`, `memory` and `providers` mean `lviii/core` and so on, not `jarvis.core`. For example, `jarvis/server/app.py` does `from core import camera_feed`.

`jarvis/engine/lviii.py` `LegacyEngine` runs `lviii/jarvis_live.py` (`JarvisLive`, the old `main.py`) on its own thread with its own asyncio loop:

- The old code drove a Qt window through a `ui` object. `_install_ui_module()` registers a fake `ui` module whose `JarvisUI` is `HudUI`. `HudUI` turns those window calls into bus events. HUD commands reach the old loop through callbacks the loop assigns on `HudUI` (`on_text_command`, `on_interrupt`, ...).
- `compat.Player` plays the same role for the `player` object that actions receive. Any method it lacks is a logged no-op.
- `Panels`, in the same file, answers the HUD's panel commands: settings, voice, ENGINE, ROUTINES, PLUGINS, tasks and phone pairing. `LegacyEngine.handle` routes them there.
- `bus.emit` is safe from any thread. To run something on the server's loop, use `loop.call_soon_threadsafe`.
- `jarvis/engine/cards.py`, `home_cards.py`, `articles.py` and `web_media.py` turn the old tools' text output into HUD report cards and media.

How LVIII finds tools:

- Each `lviii/actions/*.py` exports a `TOOL` dict, found by `lviii/core/action_loader.py`. `jarvis_live.py` adds a few inline `TOOL_DECLARATIONS`.
- Drop-in plugins live in `lviii/plugins/`: a `PLUGIN` dict and `run()`, as in `_template.py`, loaded by `lviii/core/plugin_loader.py`.
- LVIII code that asks a model something goes through `core.gemini` (`gemini.text`, `as_json`, `call`, with `FAST` and `SMART` tiers). It never builds its own `genai.Client`. `core.gemini` adds deadlines and model failover, and it uses the background-jobs provider (Ollama etc.) the user picked in SETUP > ENGINE.

### The new plugin SDK (gemini and demo engines)

`jarvis/sdk` provides `Plugin`, `@tool`, `Setting`, `Ctx` and `Result`. Built-in tools are in `jarvis/builtin`, user plugins in `plugins/` (files starting with `_` are skipped), and `jarvis/core/plugins.py` loads them into a `Registry`. Tool parameters come from the method signature and the `Args:` docstring. The loader converts them for Gemini, OpenAI-style and Anthropic-style models, and each tool has a timeout (60 s by default). The LVIII engine sets `owns_plugins = True` and uses its own tools and plugins instead of this registry. The README shows a full plugin example.

## Local data (git-ignored, never commit)

- `config/settings.json`: the new app's settings.
- `config/api_keys.json`: LVIII's keys. Its presence switches `auto` to the LVIII engine.
- `memory/*.json`: long-term memory, routines and monitors.
- `*.session` files and certificates.

`JARVIS_CONFIG_DIR`, `JARVIS_MEMORY_DIR` and `JARVIS_PLUGINS_DIR` override the folders. `tests/conftest.py` clears `GEMINI_API_KEY` and points the api_keys file and memory folder at temporary paths, so tests never touch real keys or memory.

## HUD design rules

`hud/src/theme/DESIGN.md` is the design system; follow it for any HUD change. The screen is bare at rest and uses one accent colour, square corners and 1px borders. Report cards float and are never laid out in a grid. JARVIS calls the user "sir". Labels are capitals in two parts joined by `//`, such as "REPORT // HOME ENERGY". No emoji and no exclamation marks. The HUD must keep the credit line "BUILT ON MARK-LVII BY FATIHMAKES".
