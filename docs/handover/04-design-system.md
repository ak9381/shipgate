# 4. Design system

> Design record as of 2 Dec 2026 (commit `de46ddf`). The code has moved on: a much larger test suite, pairing, Gemini Live, the Setup page. Where this disagrees with the top-level `README.md`, the README is right.

This is the design as it exists in the code at `de46ddf`, not an aspiration. Sources: `ship-gate/packages/web-console/src/index.css` and `App.tsx`, `ship-gate/packages/mobile-expo/App.tsx` and `app.json`. No design file (Figma or similar) exists. Anything marked "gap" or "proposal" is not built.

## Principles that the code follows

1. **Honest labels first.** The header always shows two pills: the provider (`fake-LLM`) and `not live Gemini` (or `live model`). The reviewer line says "fake-reviewer. Not Gemini." Empty measurements say "n = 0" and "unknown", not a dash that looks like zero.
2. **The desk cannot release.** The console has no go, ship or allow control. The dock has only Stop and Pause. A test enforces this (`test_console_source.py`).
3. **Warm, calm, paper-and-ink.** A dark roast background, cream panels, one red for danger, one green for progress. No gradients on panels. No icons.
4. **Plain words.** Sentences like "Silence keeps it blocked." No jargon in the phone's spoken lines.

## Console (Vite and React)

### Colour (hex values copied from `index.css`)

| Role | Hex |
| --- | --- |
| Page background and default text | `#241c16` (with a radial glow `rgba(196,122,58,0.35)` at top left) |
| Panel surface | `#f6f1e8` |
| Gate card (inactive) | `#fffaf3` |
| Gate card (active) | `#ffffff` with a `#9d3418` border |
| Danger, severity text, Stop button | `#9d3418` |
| Progress bar fill | `#1f6b45` |
| Hairlines, progress track | `#eadfce` |
| Muted text | `#6f6256` |
| Event text | `#3d342b` |
| Eyebrow label on dark | `#e4c7a4` |
| Light text on dark | `#f6f1e8`, `#fffaf3` |

Contrast has not been measured. `#6f6256` on `#f6f1e8` and `#e4c7a4` on `#241c16` are likely fine, but check them before claiming accessibility.

### Type

| Use | Font stack |
| --- | --- |
| Body | Outfit (loaded from Google Fonts, weights 380, 520, 640), then Avenir Next, Segoe UI, sans-serif |
| Headings (`h1` 40 to 68 px, `h2` 36 px, weight 560, letter spacing -0.04em) | Fraunces (loaded, optical size 9 to 144), then Palatino, Iowan Old Style, serif |
| Hashes, event lines (`.mono`, `.hash`) | IBM Plex Mono, then ui-monospace, Menlo. **Gap:** IBM Plex Mono is named but not loaded, so most machines show the system mono. |

Eyebrow labels: 12 px, uppercase, letter spacing 0.16em. Body copy is 14 px in lists and 16 px elsewhere.

### Layout and components

- `.shell`: max width 1180, 20 px side padding, 120 px bottom padding for the dock.
- `.mast`: title on the left, `.pills` on the right.
- Top panel "Start a release": one text input (`aria-label="Release line"`) and an **Ask the phone** button. Under it, two honest lines for latency and cost.
- `.layout`: three columns, 280 px, flexible, 280 px (one column under 900 px). Left: the list of gates (`.stack`, `.gate` buttons). Middle: the selected gate (findings with `.finding` and `.sev`, pre-install checks, shield, rollout `.bar`, blast radius). Right: release record, phone page, reviewer record, governance, recent audit (`.event`).
- Audit panel: chain status and a "Download compliance report (md)" link.
- `.dock`: fixed bottom bar with **Stop** (filled red) and **Pause** (outline). Disabled at 0.4 opacity with a `.note` line.
- `.panel`: radius 22 px, padding 18 px, soft shadow `0 20px 50px rgba(0,0,0,.18)`.
- Empty state (`.empty`): centred Fraunces headline.
- Buttons and pills are fully rounded (radius 999).

The console polls the gate list and the selected gate every 2 seconds and also opens `/ws/console/{gate_id}`, which uses the page host.

### Gaps (honest)

- The middle panel is a text dump of every record. A judge cannot see the wow moment at a glance.
- There is no reviewer conversation view, no visible hold state animation, no chart for latency, no hash comparison view.
- Desktop only in practice. No keyboard shortcuts, no focus styles beyond browser default, not audited for screen readers.
- The Vite dev proxy is fixed to `127.0.0.1:8741`. The built console has no way to talk to a remote backend without a change.

### Proposal for the polish pass (not built)

Keep the palette and fonts. Add a single "Release line" strip at the top of the gate view: one big word (HELD, BOUND, SHIPPING, ROLLED BACK) in Fraunces, the first 12 characters of the hash in mono, and the reviewer verdict beside it. Move the record panels under a "Details" fold. Show the reviewer's question and the transcript as a short chat list. Put the latency stages as five labelled ticks with measured values or "not measured".

## Phone app (Expo React Native)

Dark screen, `#14110e` background, 22 px padding, 64 px top padding.

| Element | Style |
| --- | --- |
| Kicker "Ship Gate phone" | `#e4c7a4`, uppercase, letter spacing 2, 12 px |
| Orb | 92 px circle, `#c46b2c`, centred. It is static today. |
| Prompt (what the phone says) | `#f6f1e8`, 28 px, line height 34, centred |
| Meta lines | `#b7aa9e`, 12 px, centred |
| Transcript | Phone lines right-aligned `#f6f1e8`, other lines left `#e4c7a4`, 16 px |
| Error | `#ffb4a2` |
| Choice buttons ("Live relay", "Listen", "Test harness line") | Cream `#f6f1e8` pill, text `#241c16`, weight 600 |

Inputs: a release line field (default `ship demo-payments`), `Listen`, `Live relay`, and a harness button when `EXPO_PUBLIC_SHIPGATE_HARNESS=1`.

Behaviour: the screen shows the current prompt from the session, speaks it with `localVoice.speakGateText`, and sends the person's reply. A countdown shows seconds left before silence takes the safe route.

### Gaps (honest)

- The orb does not animate or reflect listening. There is no waveform.
- The meta paragraph is long and technical. It is the honesty text and should be cut for the demo.
- `app.json` sets `userInterfaceStyle: "light"` while the screen is dark. The Android adaptive icon colours (`#E6F4FE`) are the Expo template defaults. No Ship Gate icon exists (not verified in the assets folder).
- Voice: `SpeechRecognition` and `speechSynthesis` are browser APIs. On Android in React Native they are missing, so Listen does not work (see `HANDOVER.md`).
- iOS is not a target.

## Tokens to centralise (proposal)

Both clients repeat the same hex values. If you touch both, put them in one `tokens.json` and import in each: `ink #241c16`, `cream #f6f1e8`, `paper #fffaf3`, `danger #9d3418`, `ok #1f6b45`, `line #eadfce`, `muted #6f6256`, `sand #e4c7a4`, `orb #c46b2c`, `night #14110e`.
