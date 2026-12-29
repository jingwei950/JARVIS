# JARVIS

A personal voice assistant. Python is the brain (voice loop, tools, plugins, routines, memory);
a React and three.js HUD is the face. One command starts both.

## Run it

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt     # everything, including all of JARVIS-LVIII's tools
python -m playwright install chromium   # once, for browser control
python main.py
```

At startup JARVIS checks every package it needs (`jarvis/core/deps.py`). Anything missing is
logged with the feature it breaks and shown as a MISSING PACKAGES card on the HUD, with the exact
`pip install` command to run.

`python main.py` starts the assistant and the local server on `127.0.0.1:7400`, then opens the
HUD in its own window (pywebview). Without pywebview it opens in your browser.

- `python main.py --no-window` runs headless; open <http://127.0.0.1:7400> yourself.
- `python main.py --browser` uses the browser instead of the app window.

The built HUD is committed in `hud/dist`, so running JARVIS needs no Node or npm.

### Everything from JARVIS-LVIII

`lviii/` holds the old app's code as it was: all 32 tools (web search, files, apps, reminders,
weather, YouTube, messages, computer control, memory, undo, vision...), the four plugins
(Obsidian vault, stock quote, Telegram, Chu Lai), the routines (opening briefing, check-in,
news watch), the phone dashboard and pipeline mode. With `engine: "auto"` the new app runs that
voice loop with this HUD as its window, as soon as `config/api_keys.json` exists.

To bring your old setup over, copy these from the old folder (they are never committed):

```bash
cp ~/side-project/JARVIS-LVIII/config/api_keys.json config/
cp -R ~/side-project/JARVIS-LVIII/memory/*.json memory/   # long-term memory, routines, monitors
```

The old app's packages are all in `requirements.txt` now (`lviii/requirements-lviii.txt` just
points at it), so the install above already covers them.

### Voice (Gemini Live)

Give JARVIS a Gemini API key, either in `config/settings.json`:

```json
{ "gemini_api_key": "your-key" }
```

or as the `GEMINI_API_KEY` environment variable. With a key, `engine: "auto"` (the default)
starts the Gemini Live voice loop; without one it runs the demo loop. Set `"engine": "demo"`
or `"gemini"` to force either.

Optional extras: `pip install openwakeword` for the "Hey Jarvis" wake word (JARVIS sleeps after
2 minutes of silence), and on Windows `pip install pynput` for global Ctrl+Space push-to-talk.
Voice settings: `voice_name` (Charon, Puck, Kore, Fenrir, Aoede), `push_to_talk_enabled`,
`wake_word_enabled`, `input_device`, `output_device`, `proactive_audio`, `turn_tuning`,
`media_resolution`, `thinking_enabled`, `conversation_language`.

Keys in the HUD: Ctrl+Space push-to-talk, F4 mute, Esc interrupt, F11 fullscreen.

### Background jobs on a local model (per computer)

Gemini Live always listens, speaks and holds the conversation. Everything else that used to call
Gemini's text models (routines, session summaries, web search write-ups, reading documents and the
screen, task agents) can run on a local model instead, so it stops using your Gemini quota.
It is set per computer, because only some machines can run a model: on one that can,

```bash
ollama pull gemma4
```

then HUD > SETUP > ENGINE > BACKGROUND JOBS: pick **Ollama** (the model fills in as `gemma4`)
and **Only this model**. Web search then reads DuckDuckGo instead of grounded Google search.
Leave it on **Gemini models (default)** on a computer that can't run a local model.

### Thinking with Claude

For jobs that need real thought ("plan my week", "research this properly", "look at this and tell me
what you make of it"), Gemini hands the job to Claude with the `ask_claude` tool. It runs the Claude
Code CLI on this computer (`claude -p ... --output-format stream-json`), so it uses your Claude plan,
not an API key. Install Claude Code and sign in once in a terminal (`claude`), then nothing else is
needed. Claude's steps and answer stream to the board on the left; when it is done, Gemini says a short
version. Claude gets read-only tools (reading the camera picture, web search, reading pages).

- "Ask Claude to look at this..." also gives Claude the current camera frame.
- "Ask Claude to go deeper on that" continues the last job; "stop Claude" or the board's STOP ends it.
- `JARVIS_CLAUDE_BIN` points at the CLI if it isn't found on PATH; `JARVIS_CLAUDE_MODEL` picks a model.
- Runs are kept in `~/.jarvis/claude/`.

### Local engines: Magnitude and Hermes (Windows PC)

HUD > SETUP > ENGINE > LOCAL ENGINES sets up two programs that JARVIS then starts, checks and stops by
itself. Press **SET UP**, then choose a model. Nothing else needs installing.

- **Magnitude** ([magnitude.dev](https://magnitude.dev)) runs the model, like Ollama, but spreads a
  model that is too big for the graphics card over memory and the SSD. JARVIS leaves 5 GB of the card
  for the voice. The list shows what fits this computer and how fast; **BEST FOR TALKING** is the
  cleverest one that keeps up with speech. Models Ollama already downloaded are used where they are.
- Choosing a model moves every job that was on Ollama to Magnitude. Ollama stays in the lists to go
  back to. To talk with the model too, choose **MY OWN SETUP**.
- Each model has two buttons. **TALKING** answers the voice and small side work, **BRAIN** does Hermes's long
  jobs. The first model you choose does both. With two different ones, only one is in memory at a time: the
  brain loads when Hermes starts a job and answers you too while it works, then the talking model comes back.
- **THINKING** sets how hard each of them thinks, from what the model offers. Talking starts with it off.
- Moving the voice to Ollama takes Magnitude's model out of memory first, and the other way round.
- **Hermes** ([Hermes Agent](https://github.com/NousResearch/hermes-agent)) does long jobs with that
  model: "ask Hermes to sort my downloads folder". It can search the web, run commands and change files. A
  command it rates as dangerous waits on the board for **ALLOW ONCE** or **DENY**; saying yes aloud does not
  count. Its own messaging, schedules and voice are off. It never sees the keys JARVIS has saved.
- "What is Hermes doing?", "stop Hermes" and "ask Hermes to also..." work like they do for Claude.
- Hermes lives in `~/.jarvis/hermes/` (files it makes go to `work/`), logs in `~/.jarvis/engines/`.
  Hermes needs [Git for Windows](https://git-scm.com/download/win) to run commands.
- `JARVIS_LOCAL_ENGINES=1` shows the card on another computer (untested), `0` hides it.
  `JARVIS_MAGNITUDE_BIN` points at a Magnitude you installed yourself.

### What JARVIS remembers

The facts live in your Obsidian vault, in the `JARVIS` folder: About me, Preferences, People, Projects, Plans
and Notes, one line per fact. Change a line to correct JARVIS, delete it to make JARVIS forget, add one to
teach it. The rest of a note is left alone. With one vault nothing needs setting. With several, put the one to
use in **Vault folder** in the Obsidian plugin's settings, the same vault on every computer.

- JARVIS keeps lasting things only. Commands, questions and what a device just did are refused in code
  (`lviii/memory/saving.py`). "Forget that" takes back the last fact.
- Computers that share the vault share the facts. The older synced folder is read once and stays as a backup.
- Without a vault JARVIS keeps its old memory and says so in SETUP > MEMORY.
- **A test run or a second checkout must set `JARVIS_MEMORY_SYNC=off`**, so it never touches the real memory.

## Status

Done: step 1 (plugin SDK, server, HUD, demo engine) and step 2 (the Gemini Live voice loop:
model failover, the six mic gates, echo guard, wake word and sleep, push-to-talk, tool calls,
reconnects, session summary). Next: memory and settings import, the built-in tools, the four
plugins, routines, report cards, the phone dashboard, and pipeline mode. The full
plan and the feature parity checklist live in the project's plan doc.

## Layout

```text
main.py            start everything
jarvis/
  sdk/             Plugin, @tool, Setting, Ctx, Result: the plugin interface
  core/            assistant runtime, event bus, plugin loader, settings, system stats
  engines/         Magnitude and Hermes, run as JARVIS's own helpers
  audio/           microphone, speaker, mic gates, echo guard, visemes, wake word, hotkeys
  engine/          voice engines (Gemini Live, demo; pipeline next)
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

`pytest` also runs the module sweep (`scripts/sweep/`): it builds the real voice loop in a
throwaway copy of the repo, with no network, no programs started and fake audio, then

- calls every tool, and every action each tool lists, through the same dispatch a Gemini
  function call takes (`python scripts/sweep/run.py` prints one line per case);
- drives the Live connection against a scripted fake server: expired and already-connected
  sessions, quota, a retired model, Wi-Fi down then the Mac waking, a slow audio device,
  a bad key (`python scripts/sweep/run.py --live`).

A new tool or action fails the suite until it has a case in `scripts/sweep/cases.py`.

With the HUD running (`python main.py --no-window --port 7411`), `node scripts/hud_tour.cjs
http://127.0.0.1:7411 /tmp/hud-tour` opens every panel and tab, screenshots each and fails on
any console error.

The real microphone, speaker, Gemini Live, Ollama, the Claude CLI, the wake word and the
camera only exist on the Mac: `python scripts/verify_air.py [--camera]` checks those there.

## Never commit

`config/` (settings and API keys), `memory/`, `*.session` and certificates are git-ignored.

## Credit

The HUD keeps the line "BUILT ON MARK-LVII BY FATIHMAKES", as the design system asks.
