# JARVIS

A personal voice assistant. Python is the brain (voice loop, tools, plugins, routines, memory);
a React and three.js HUD is the face. One command starts both.

## Run it

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

`python main.py` starts the assistant and the local server on `127.0.0.1:7400`, then opens the
HUD in its own window (pywebview). Without pywebview it opens in your browser.

- `python main.py --no-window` runs headless; open <http://127.0.0.1:7400> yourself.
- `python main.py --browser` uses the browser instead of the app window.

The built HUD is committed in `hud/dist`, so running JARVIS needs no Node or npm.

## Status

This is step 1 of the rebuild: the plugin SDK, the server, and the HUD, driven by a **demo
engine** that plays the design board's loop (standby, listening, thinking, speaking, working,
report). The real voice engine (Gemini Live, then the pipeline mode) comes in step 2. The full
plan and the feature parity checklist live in the project's plan doc.

## Layout

```text
main.py            start everything
jarvis/
  sdk/             Plugin, @tool, Setting, Ctx, Result: the plugin interface
  core/            assistant runtime, event bus, plugin loader, settings, system stats
  engine/          voice engines (demo now; Gemini Live and pipeline next)
  server/          FastAPI app: /ws, /api/*, serves hud/dist
  builtin/         built-in tools, written as plugins
plugins/           your plugins (files starting with _ are skipped; see _example.py)
hud/               the React HUD (Vite, three.js, zustand)
  src/reticle/     the centre visual: reticle, armillary, eclipse, constellation, galaxy
  src/components/  chips, bottom line, panels, report cards
  src/theme/       design tokens and component styles from the JARVIS HUD design system
tests/
```

## Write a plugin

```python
from jarvis.sdk import Ctx, Plugin, Result, Setting, tool

class StockQuote(Plugin):
    id = "stock_quote"
    title = "Stock quotes"
    settings = [Setting("watchlist", "Watchlist")]

    @tool("Get a stock quote.", tier="extra", brief="stock quotes")
    async def stock_quote(self, ctx: Ctx, symbol: str) -> Result:
        """
        Args:
            symbol: Ticker, for example AAPL or D05.SI.
        """
        ctx.hud.card(kind="stat", label=f"QUOTE // {symbol}", value="231.40")
        return Result.done(f"{symbol} is at 231.40.", action="quote")
```

Parameters come from the signature and the `Args:` docstring; the loader converts them for
Gemini, OpenAI-style and Anthropic-style models. `ctx` gives a tool `say()`, `confirm()`,
`run_tool()`, `log()`, its settings, and `ctx.hud` for report cards, the task card and media.
Every tool has a timeout (60 s unless the tool sets one).

## Work on the HUD

```bash
cd hud
npm install
python ../main.py --no-window   # in another terminal
npm run dev                     # http://localhost:5173, live reload, talks to :7400
npm run build                   # writes hud/dist; commit it
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
ruff check .
cd hud && npm run typecheck
```

## Never commit

`config/` (settings and API keys), `memory/`, `*.session` and certificates are git-ignored.

## Credit

The HUD keeps the line "BUILT ON MARK-LVII BY FATIHMAKES", as the design system asks.
