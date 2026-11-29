# P4: one glass and one instrument (the control module, glasses, glyphs, legibility enforced)

Status: built 2026-11-27 (commits c276cfe split, 0574893 fonts and tokens, 8480985 links and meters, 2d5e757 the
module, 9017901 glasses, 3654e9b streams, 2bd99ba inspect, 8d11d0e legibility test, 68d195d extension page, plus
media and docs). See "As built" at the end; the by-eye checks on the device are still to do. Depends on P3. Blocks P7
(the annunciator sits beside the module) and P8 (the tape grows out of the module's transport and the clock).

## Goal

The page becomes what DESIGN 5.10 describes: the glass shows data, and everything a person operates folds into
one instrument at the lower right, CM-1. The header (brand, live dot, filter chips, presence pill), the footer
status line, the flagged badge and the timeline column are gone. Their jobs move to the module's lamps, counter
and banks (TRANSPORT, LENS, GLASS, LINK). Streams carry their family's glyph. The four glasses and the dimmer
ship. Normal mode and screensaver mode are one surface. **Every piece of text meets DESIGN 4.10, and a test
enforces it** on the page, the module, the clock, the inspect view and the extension's options page. Fonts are
served by ALM.

Reference: `docs/mockups/module.html` (states `?open=1`, `?lens=l3&open=1`, `?trace=1&ann=1`, `?glass=g1..g4`,
`?hold=1`); it passes `tools/legibility.py` in every state.

## Non-goals

- The tape and the range explorer (P8). TRANSPORT keeps the window keys and the TL-1 clock; the `TAPE` key is not
  drawn until P8 (no dead controls).
- The annunciator (P7) and the pairing card (P5). Their places on the glass are reserved, not drawn.
- Banded lanes (to be judged later; DESIGN 4.9).
- Phone remote (`/remote`): later; P4 keeps the module self-contained so it can be served alone.
- No new engine behaviour beyond two small state additions (links, meters; section 7).

## Starting point (2026-11-27)

- `web/index.html`: 783 lines, 75 KB, one file: CSS, markup, one IIFE. Line 181 is the inline Bureau mark SVG
  (29.6 KB). Served by `alm/web.py` `GET /`, read from disk per request; nothing else is served.
- Chrome on the page today: `header.chrome` (brand with `#liveDot`, `.filters` chips `data-level`,
  `#presenceToggle`), `#tlControls` (`#tlLabel`, `#tlPause`, `#tlStop`, `data-win` chips), `#tlClock` (the
  playback module, translucent, `opacity: 0.62`, behind the lanes), `footer.status` (`#statusText`,
  `#flaggedBadge`), `#detailPanel`, `#ssOffline`, `#nameplate`.
- Legibility baseline (`tools/legibility.py web/index.html`): `#tlLabel` 1.35:1 at 10 px; brand, chips and status
  4.0:1. Hidden in the default state and therefore not yet measured: the open timeline column, the clock (its
  text sits under `opacity: 0.62`), the detail panel. Extension options page: title 3.3:1, a note 3.8:1.
- Fonts: `@import` of Space Grotesk and JetBrains Mono from Google Fonts at the top of the style sheet.
- Tests that address the old chrome by selector: `tests/test_ui.py` (`header.chrome`), `tests/test_timeline_ui.py`
  (`#tlControls`, `#tlLabel`, `data-win`, `#flaggedBadge`, `.chip[data-level]`, `#statusText`).
  `tools/screenshots.py` clicks `#tlLabel` and `[data-win="30m"]` and crops `#tlControls`.
- The extension opens `?screensaver=1&ext=<id>[&token=]` and listens for `dismiss` and `note` messages; that
  contract does not change.

## Design

### 1. The page as files (no build step)

```
web/index.html            markup only: the glass, lanes, nameplate, clock, module, inspect, offline notice
web/css/tokens.css        every colour and size token (DESIGN 4.7, 4.10): data, chassis, text tokens, plate
web/css/base.css          layout, glass layers, lanes, streams, ghosts, traced, glyphs
web/css/module.css        CM-1
web/css/clock.css         TL-1
web/css/inspect.css       the inspect view
web/css/glass/g1.css .. g4.css   one file per glass (section 5)
web/js/main.js            boot: read query, open the socket, wire modules
web/js/socket.js          connect, reconnect with backoff, snapshot reset, send()
web/js/rain.js            lanes, spawn, animations, catch/release/dismiss, ghosts, traced, glyphs, hold easing
web/js/inspect.js         the inspect view, explanation, TRACE and REPLAY ITS 24H keys
web/js/clock.js           TL-1 (unchanged behaviour: anchors, tail, glitch)
web/js/module.js          CM-1: plate, lamps, counter, banks, fold timer, keys
web/js/lens.js            the LENS bank's strips (built from lens state, catalogue and meters)
web/js/screensaver.js     exit swipe, Escape, desk events, cursor hiding (moved, unchanged)
web/img/bureau-mark.svg   the nameplate's mark, out of the HTML
web/fonts/                Space Grotesk and JetBrains Mono, WOFF2, with OFL.txt
```

- `<script type="module" src="js/main.js">`; modules import each other relatively. No framework, no bundler.
- `alm/web.py` serves `web/` read-only under `/` with the right types (`text/css`, `text/javascript`,
  `image/svg+xml`, `font/woff2`), `Cache-Control: no-cache` (edits stay live on reload, as today), no directory
  listings, paths confined to `web/` (a test tries `../`). `GET /` still returns `index.html` read per request.
- About 400 lines per file at most (PLAN 11).
- The first step moves the existing code into these files **without changing behaviour or looks**, so every
  existing test passes before anything is redesigned (Steps).

### 2. Fonts served locally

- Space Grotesk (400, 500, 600) and JetBrains Mono (400, 500, 600), both SIL Open Font License 1.1, as WOFF2 in
  `web/fonts/`, Latin subset, with `OFL.txt` for each. Taken from the families' official repositories; the commit
  records source URL and version. Budget: under 400 KB total.
- `@font-face` in `tokens.css` with `font-display: block` for at most 200 ms (no flash of a fallback face that
  changes widths), then swap.
- The Google Fonts `@import` is removed from the page, the mockup and the extension options page.

### 3. Tokens and legibility (normative)

- `tokens.css` defines the five text tokens of DESIGN 4.10 (`--t-legend #B8802E`, `--t-value #E0951F`,
  `--t-key #B9AB95`, `--t-key-on #F9EDD9`, `--t-off #958A78`), the plate (`--plate #0E130F` opaque at rest,
  `--plate-open #0A0E0B`), the data colours of DESIGN 4.7 and two corrections from 4.10: debug message text
  `#7F9283` (was `#4B5A4A`, 2.6:1) and `--ink-dim #7A8E7F` (was `#64776A`, 4.0:1).
- No `opacity` on any element containing functional text; no translucent text on translucent plates. The clock
  loses its `opacity: 0.62`; it stays quiet by being small, low on the glass and drawn in chassis tones.
- 11 px minimum for functional text (13 px for data), tracking at most 0.16 em on small uppercase legends.
- Decoration is marked: `#nameplate` gets `data-decorative`; ghost streams have class `ghost`.
- `prefers-reduced-motion`: every stepped animation (bank unfold, glass cut, lamp blink, clock refresh and glitch)
  becomes an instant change; blinking lamps become steady lit lamps with a ring.

### 4. CM-1, the control module

**Folded** (always present, lower right, `right: 44px; bottom: 40px`, inboard of the 24 px exit-swipe zones):

```
[ ALM-1   (o) LINK   (o) LIVE   (o) HOLD   (o) AWAY   (o) TRACE    03 ]
```

| Element | Lit when | From |
|---|---|---|
| LINK | every followed collector is `ok`; blinks while one is `retrying`; ring only when one is `down` or there is no source at all | `links` (section 7) |
| LIVE | present, not live-paused, no playback | snapshot / `presence`, `live_pause`, `playback` |
| HOLD | blinks while live is paused or a playback is paused | same |
| AWAY | not present | `presence` |
| TRACE | a trace is set (P3) | `trace` |
| counter | the banked warn/error count, `00` when none (4.5:1 even then) | `flagged_count` |

Clicking the plate (or `M`) unfolds; clicking the counter is the old flagged badge: during a playback it returns
to live (`playback_stop`), during a live pause it resumes (`live_resume`), while away it returns
(`toggle_presence`). The counter's legend says which (`LIVE SINCE`, `HELD`, `AWAY`) in the plate's tooltip-free
text: a small `--t-legend` word to its left, shown only when the count is above zero.

**Unfolded**: four banks open upward in discrete steps (one about every 60 ms, `steps()`, no easing); each bank is a
row with a legend at the left and keys at the right. A key is a rectangle with its legend and a lamp; active means
the lamp is lit in chassis amber and the legend in `--t-key-on`, never a fill in a data colour.

- **TRANSPORT**: `HOLD` (live pause or playback pause: today's `togglePause`), `LIVE` (stop a playback, resume a
  live pause), `AWAY` (toggle presence), then `5M 30M 1H 6H 12H 24H` (`playback{window}`). While a playback runs
  the active window's key is lit. (`TAPE` arrives in P8.)
- **LENS**: lens keys from `prefs.lenses` (code dimmer, name brighter; a copy-on-write lens shows its new code at
  once), `HIDDEN nn` readout (P3 `hidden`), then the strips (section 6).
- **GLASS**: `G1 PHOSPHOR`, `G2 BLACKOUT`, `G3 GRATICULE`, `G4 IMAGE` (disabled with the note `NO IMAGE` when the
  screen has none, section 5), then `DIM 1 2 3`. Each sends `set_pref`.
- **LINK**: one row per followed collector: lamp, name, `LAST nn S` (seconds since the last line, entry or
  heartbeat), and a version note if the collector warned; then `SCREEN <name>` (until P5: the machine's host
  name, which never leaves the screen).

It folds after `module_fold_s` (default 6 s) without input inside it, after choosing a window or a glass, on
Escape, and on a click outside. A timer, not `:hover` (hover sticks after touch). Keys: `M` open/fold, Space hold,
`L` next lens, `G` next glass, `T` next window (today's cycle), `A` away, Escape fold or release a catch.

Placement rules: the module never covers the exit-swipe zones, is above the lanes while open (a solid plate, so
streams do not show through text), and is never dimmed with opacity. The plate at rest is solid `--plate`.

### 5. Glasses

- `body` carries `g1`..`g4` and `dim1`..`dim3` from `prefs`; each glass file sets only ground, scanlines,
  vignette, graticule and nameplate custom properties (never a data colour).
- **G4 IMAGE**: the screen's own picture at `~/.config/alm/glass.(webp|jpg|png)` (first found, at most 8 MB),
  served at `/glass-image` by `alm/web.py`; the snapshot says whether one exists (`glass_image: true|false`).
  A fixed smoked layer (dark, desaturated) sits between it and the lanes so the contrast floor still holds; the
  legibility test runs G4 with a synthetic bright image. Choosing a picture from the module is not in P4 (copy a
  file there; P5's `alm pref` can do it).
- Changing glass is a cut: two or three frames of scanline roll (`steps(3)`), then the new glass.
- DIM is `filter: brightness()` on `#app` (DESIGN 4.10: floors measured at DIM 1).

### 6. The LENS bank's strips

- One **family strip** per family with traffic in the last 24 hours (at most eight), in the fixed family order;
  tapping a family's name folds its sources out beside it as narrower **source strips**, in steps.
- A strip: name (with the glyph for a family), meter (8 segments, log scale over entries per minute, the top two
  amber), the floor rotary (`ERR WARN ALL`, tap to step), `M` and `S` keys. A source strip whose floor or mute
  differs from its family's shows a small lit lamp (an override).
- Data: family and source lists from the collector catalogue (P2b) plus sources seen locally; rates from `meters`
  (section 7). The strips render from engine state only; tapping sends `set_floor`, `set_mute`, `solo`.

### 7. Two pieces of engine state the module needs

- **Links.** `engine.links: {label: {state: "ok"|"retrying"|"down", last: epoch, version: int|None}}`, kept by the
  transports: `follow_command` marks `retrying` on loss and `ok` on its first line after; `CollectorWatch` updates
  `last` on every line including heartbeats and `version` from the hello; a link with no line for 45 s (three
  missed heartbeats) is `down`. A screen with only local files or the journal has links named `local`. Event
  `links{links}` on any state change; snapshot `links`.
- **Meters.** `engine.meters: {source: per_minute}` over the last 60 s, counted in `ingest_entry` and `record_entry`
  (live and synced alike, so a quiet glass during a sync still shows the true rate), with each source's family.
  Broadcast as `meters{sources: [{source, family, rate}]}` every 2 s while any client is connected; about 1 KB.

### 8. Streams on the glass

- **Glyph**: the thin head bar is replaced by the family glyph (DESIGN 4.9: ▲ ● ◆ ■ ▬ ▼ ✚ ○) in the level colour;
  `alm` entries keep the bar. Ghosts keep the glyph visible and lose head and source text.
- **Traced** and **ghost** as in P3 (section 10 there), restyled with tokens.
- **REPLAY badge**: by the `replay_badge` preference: `mixed` (default) drops the badge while a full timeline
  plays (nothing on the glass is live then) and keeps it wherever live and replayed streams mix (catch-up, away
  return, banked replays after a stop); `always` keeps today's behaviour.
- **During a playback** the scanlines warm toward replay amber (DESIGN 5.12), a glass custom property switched by a
  body class; data colours unchanged.

### 9. The inspect view

- Same position and behaviour (catch opens it, click outside or Escape releases); restyled as a solid plate:
  meta row (level, source, time, link) in `--t-legend`, the message in its level's text colour, the explanation in
  `--t-key`, then keys.
- **TRACE** keys, one per traceable field the entry has (`TRACE 198.51.100.7`, `TRACE user1`, `TRACE /wp-login.php`),
  sending `trace{field, value}`; lit when that trace is active (tapping again clears it).
- **REPLAY ITS 24H**, shown when a trace is active: `playback{window: "24h", trace: true}`.
- The view meets 4.10 like everything else (the test opens it).

### 10. What replaces each piece of the old chrome

| Old | New |
|---|---|
| Brand line and live dot | the nameplate (brand); the LINK lamp (liveness) |
| Filter chips | lenses (`set_filter` becomes the alias of P3 section 9; `level_filter` and the `filter` event are removed) |
| Presence pill | `AWAY` key and lamp |
| Status line ("streaming - 18 active", "paused - ...") | lamps; the counter |
| Flagged badge ("N live since, click to replay") | the counter and its legend; clicking it |
| Timeline toggle and column | TRANSPORT bank |
| "alm offline, retrying" | kept, centred low on the glass, restyled to 4.10, shown in every mode while the socket is down |

### 11. Screensaver mode

Same surface: the module, the clock and the inspect view behave identically. Differences that remain: the cursor
hides after 3 s calm; the exit swipe and Escape leave (Escape first folds an open module, then leaves on a second
press); desk events are reported as today. The extension contract is unchanged.

### 12. Legibility enforced (`tests/test_legibility.py`, browser tier)

Runs the audit of `tools/legibility.py` (imported, not shelled out) against the real page served by the `Server`
fixture with invented entries, in each state:

- normal and `?screensaver=1`;
- module folded; unfolded; with a family folded out; each glass G1 to G4 (with that glass's ground colour, G4 with
  a synthetic bright image); DIM 1 only (4.10);
- a playback running (clock up), paused, ended (tail);
- the inspect view open, with an explanation and TRACE keys; a trace active;
- the offline notice (server stopped).

Zero failures. The extension's options page is audited in `tests/test_extension.py` with its own ground. A unit
test applies the same thresholds to the TUI palette (foreground against its background colour, no DOM).

### 13. Media and docs

`tools/screenshots.py` is updated to the new selectors (open the module, choose 30M from TRANSPORT, crop the
module) and gains a module still; all README media are regenerated with `ALM_MEDIA_DENY` set and looked at before
committing. README's tour, ARCHITECTURE 12 (web client) and DESIGN 5.5, 5.6 and 5.10 statuses are updated.

## Compatibility

| Thing | Must still work |
|---|---|
| Extension | unchanged URL, messages, exit swipe, Escape, desk events |
| `set_filter` from old clients or scripts | alias to a lens (P3 section 9) |
| A screen with no preferences | G1, DIM 1, L1: the same data as today, new chrome |
| TUI | unchanged apart from following the alias for keys 1-4 |
| Collector | no change; P4 deploys to screens only |

## Steps

1. **Split without change**: move CSS and JS into the files of section 1, the SVG to `web/img/`, static serving in
   `alm/web.py` with its path-confinement test. Every existing test passes untouched; screenshots identical by eye.
2. **Fonts and tokens**: local fonts, `tokens.css`, the two colour corrections, no opacity on text, sizes. Run
   `tools/legibility.py` on today's states: only the old chrome may still fail (it goes in step 4).
3. **Engine state**: `links` and `meters` with tests (fake clock for staleness and rates).
4. **The module**: CM-1 folded and unfolded, TRANSPORT, LENS (keys and strips), LINK; remove the header, footer,
   chips, badge and timeline column; the counter's actions. Rewrite the old-selector tests against the module
   (each rewrite keeps the assertion's intent: a window starts, the badge's action works, the controls fold).
5. **Glasses and dim**: the four files, G4 serving and smoke, the cut, prefs wiring.
6. **Streams**: glyphs, ghosts and traced restyled, the replay badge rule, the playback tint.
7. **Inspect**: restyle, TRACE keys, REPLAY ITS 24H.
8. **Legibility test** over every state of section 12; fix whatever it finds.
9. **Extension options page** to 4.10 (title and note), local fonts.
10. **Media and docs**; the P4 spec marked built with an as-built section. Judge on the Chromebook at saver
    distance (TODO E8): legends, lamps, counter, glyphs, the four glasses, DIM 3 in a dark room.

## Acceptance

- Full suite green, including the rewritten UI tests and `tests/test_legibility.py`, with `ALM_MEDIA_DENY` set.
- `tools/legibility.py` clean on every state listed in section 12, by hand as well as by test.
- No request leaves the machine when the page loads (a Playwright test fails on any non-local request).
- On the device: the module reads at full brightness and at DIM 1 from saver distance; the folded plate is the
  only furniture visible when nothing is happening; glyphs are distinguishable at a glance; the exit swipe still
  works from all four edges with the module open.

## Risks

- **The rewrite breaks behaviour nobody wrote a test for**: step 1 changes no behaviour, so every later diff is a
  design diff; the existing Playwright suite covers catch, hold easing, the clock's tail and glitch, desk events
  and the exit swipe.
- **Font files and licences**: OFL permits bundling; the licence files ship beside the fonts.
- **Touch targets**: keys are at least 32 px tall on the device; the test checks key boxes.
- **Module over a stream someone wants to catch**: the module is small when folded and folds itself; a stream in
  the bottom lane can still be caught on its visible part (the test helper `click_uncovered` already exists).

## Decided

1. The `TAPE` key is not drawn until P8.
2. G4 takes a file from the screen's config directory; choosing it from the module is later.
3. The counter carries the old badge's action; its short legend says what it holds.
4. Fonts: Space Grotesk and JetBrains Mono, served from `web/fonts/`.

## As built (differences from the text above, and why)

1. **Fonts are not subset.** The official releases (Space Grotesk 2.0.0 as one variable WOFF2, JetBrains Mono 2.304
   at 400, 500, 600) come to 332 KB, inside the budget, and keep the family glyphs (▲ ● ◆ ■ ▬ ▼ ✚ ○) in the face.
   `font-display: block` with `<link rel=preload>`; served locally, the block is milliseconds. The extension
   bundles its own two files (141 KB) because its options page must work while the server is down.
2. **`static.py` is not a separate module**: `alm/web.py` serves the four folders through one catch-all route
   registered last (so it never shadows `/api/state`), with a whitelist of types; `tests/test_web.py` tries
   traversal in a dozen spellings. `/glass-image` is not token-checked (CSS cannot send a token); it serves only
   the screen's own picture, on the same loopback address as the page.
3. **Meters list every source seen in the last 24 hours**, quiet ones at rate 0, seeded from history at start
   (`History.sources_since`): the strips need the day's sources, not only the last minute's. The `meters` event
   also carries `links`, so `LAST n S` stays fresh without a links event every second. Desk and ALM's own entries
   have no strip.
4. **Link labels** are the collector host, the ssh host (journal and files of one host share one link), or
   `local`. Only collector links (which have heartbeats) can go `down`; a quiet local file stays `ok`. A link is
   `retrying` from its start until its first line.
5. **`SCREEN`** shows the machine's host name, read by the engine, sent only to this screen's own page; the demo
   sets `desk`, so the README media never show a real name.
6. **The counter's legend** is a word beside it (`LIVE SINCE`, `HELD`, `AWAY`), shown only when the count is above
   zero; the counter is a button, so the module's own click handling never steals it.
7. **The inspect view moved to the upper right** (`top: 96px`), where the mockup had it: at the old lower-right spot
   it covered the module. Its close control is a key, `LET GO`.
8. **Escape order** in the screensaver: release a catch, then fold an open module, then leave.
9. **The replay badge rule** treats a trace playback like a timeline (nothing live on the glass) and the away return
   like a mix (spec: away return keeps the badge).
10. **The TUI palette** was corrected with the page (`ink-dim`, debug text, the detail hint) and is held to 4.10 by
    `tests/test_tui.py`.
11. **The extension is 0.5.0** (options page restyled, fonts bundled): reload it at `chrome://extensions`.
12. **Opening and closing move** (asked for after the build): the plate extends to full width, then the banks slide up
    out of it, bottom bank first; closing reverses it. This replaces the discrete steps of section 4. Tests read the
    module's state from the plate's `aria-expanded` and wait for the motion to finish.
13. **Not done here, by design or for a person**: the TAPE key (P8), the annunciator and pairing card (P7, P5),
    choosing a G4 picture from the module (since moved to P4b, `P4b-glass-picture.md`), banded lanes. On the device (TODO E8): legends, lamps, counter and
    glyphs from saver distance at DIM 1 and DIM 3 in a dark room, the four glasses, the exit swipe from all four
    edges with the module open, no dropped frames with 30 readable streams plus 20 ghosts.
14. **The `TRACE` lamp is a key while lit** (added after the build): it shows the traced value and clears the trace on
    tap. Before, the only off switch was `TRACE` on a caught stream carrying that value, which might never come by.
15. **The module no longer folds on a timer by default** (changed after the build): 6 s was far too quick. The
    preference `module_autofold` (off) turns the timer on; `module_fold_s` is now 30 s, 3 to 600. Both are set on
    the extension's options page (0.6.0). Choosing a window or glass, Escape and a click outside still fold it.
