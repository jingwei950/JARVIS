A quiet, dark screen for a personal voice assistant. The screen is almost empty until the user asks for something. Then it answers with free-floating cards that arrive one by one.

## Principles

- **Bare by default.** At rest the screen shows only the reticle in the centre, a row of chips at the top right and one line at the bottom. Add nothing else.
- **One accent.** `accent` marks what is live or what matters most: the reticle, the peak bar, an open chip, the voice meter and edge glow while listening. Everything else is `ink` on `ground`.
- **Square and thin.** Corners are `radius-none`. Borders are 1px. Glow is only the soft `halo` on cards and panels.
- **Cards float.** Report cards sit anywhere and can be dragged. Never lay them out as a grid.
- **Chat is hidden.** The conversation and the typing field live in the HISTORY panel. The main screen shows only the user's own detected speech.

## Voice and wording

- JARVIS addresses the user as "sir" and speaks in short, plain sentences: "Right away, sir." "Your home used 86 kWh this week, sir."
- Labels are capitals in the `label` style, two parts joined by `//`: "REPORT // HOME ENERGY", "BY HOUR // AVERAGE KW".
- States are one word: STANDBY, LISTENING, THINKING, SPEAKING, WORKING, REPORT, CAMERA.
- The idle prompt is: Say “Jarvis” to start.
- No emoji and no exclamation marks. Mark estimates with ≈.

## Colour

- Paint the screen as a radial glow from `ground-glow` at the centre to `ground` at the edge.
- Set main text and numbers in `ink`, sentences in cards in `ink-body`, small labels in `ink-label`, and placeholders or the credit in `ink-muted`.
- Fill cards and panels with `plate` and chips with `plate-chip`. Border cards and panels with `frame`, and chips, tags and inputs with `line-control`.
- Use `accent` sparingly and never for body text. `accent-blue` and `accent-amber` are alternatives the user can switch to. Use one accent at a time.
- Focus rings are 2px solid `ink-white`, 3px outside the control.

## Type

- Set everything in `font-mono` (IBM Plex Mono) except card headlines and big numbers, which use `font-display` (Barlow Condensed, weight 700).
- Use the styles as named: `label` for headers and chips, `caption` for axis labels and stats, `body` for sentences in cards, `message` in the history panel, `speech` for detected speech, `title` for a card headline, `stat` for the one big number.
- `font-wordmark` (Manrope 800) is only for the name inside the reticle.
- Give changing numbers tabular figures.

## Layout

- The screen is 1440 by 900. Keep `space-48` clear at the left and right.
- Top right: the chip row at 28px from the top, `space-8` apart.
- Bottom: one line 22px from the bottom holding the voice meter, the level in dB, the state tag, the detected speech, and CPU, MEM and NET at the far right.
- Centre: the reticle, centred at 720, 430. While a report or the camera shows it docks at the bottom right, centred at 1230, 700 and smaller.
- Cards keep clear of the chip row (nothing above 84px) and the bottom line (nothing below 826px).

## Motion

- Report cards follow the sequence in the Card guidelines: preview blink, glide in from the card's own side, top-down content fade, border drawn from the top left, halo and one pulse. Use `card-speed`, `card-gap`, `card-travel` and the three easings.
- Animate only opacity and transform so it stays smooth. Do not use blur.
- The edge glow fades over 0.45s. Menus drop 8px in 0.2s.
- If the user has reduced motion on, show everything in place with no movement.

## Sound

- Sounds are short synthesised tones, never samples: a soft rise as a report opens, a low thud and a rising ping for each card (the ping climbs about a semitone per card), a two-note chime when the report is complete, a falling tone when the view clears.
- Sound is off until the user turns it on.

## Icons

- Icons are inline SVG line drawings on a 24 box: 1.6 stroke, round caps and joins, no fill, in the text colour. The system ships no icon files.
- The drag grip on a card is six small dots, two by three, in `ink-label`.

## Assets and credit

- There is no logo. The name is set in plain type: `font-wordmark` inside the reticle.
- The reticle and its other looks (armillary, eclipse, constellation, galaxy) are drawn live in the design canvas and are not part of this system.
- Keep the line "BUILT ON MARK-LVII BY FATIHMAKES" visible somewhere in the interface. Today it sits at the foot of a panel.
