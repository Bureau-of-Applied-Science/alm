# P10b: the demo's loading card, in the clock's grammar

Status: **built** 2026-12-01 (by-eye checks pending). Decisions in section 9; As built at the end. Follows `P10-pages-demo.md`; touches only the demo.

## 1. Goal

While the demo's engine starts, the glass shows one instrument card that looks like the TL-1 clock and the
TP-1 tape (solid plate, screws, amber readout in a dark window, lamps) and, when the engine is ready, leaves with
the very same glitch they leave with, so the first rain is a moment and not a page swap. Today it is a
full-screen black sheet with amber text and a sliding bar (P10 step 3); that is the part replaced.

## 2. Non-goals

- Nothing in the product page, `alm/web.py` or `web/index.html` changes. The card is injected by the build.
- No new glitch. The animation is `clockGlitch` from `web/css/clock.css`, not a copy of it.
- No byte-accurate progress bar (open question 1). No change to what the engine does or how long it takes.
- Not the pairing card (DESIGN 5.10, P5). It is the same family; sharing code is left for P5, noted in 8.

## 3. Starting point

- `web-demo/demo.css` and `build_pages.py` `OVERLAY` define `#demoStart`: a fixed black sheet, `z-index:60`, amber
  uppercase text, a 2 px sliding bar. `web-demo/demo-socket.js` shows `_progress` text and hides the sheet on
  `_ready`. `web-demo/worker.js` posts four `_progress` strings, then `_ready`; failures post `_failed`.
- The clock: `web/css/clock.css` 3-31 (plate with two screws, `.glass` window, `.time` 24 px JetBrains Mono in
  `--chassis-amber`, `.lamps`, `.strip`), `refresh` on engage, and `clockGlitch` (0.52 s, `steps(1,end)`, with the
  amber/cream split `text-shadow:3px 0 #ea5b34, -3px 0 #f4e6c4` on the digits). The tape reuses it
  (`web/css/tape.css` `#tape.glitch`), and `web/js/clock.js` `glitchOut` shows the sequence: add class `glitch`,
  remove it after 540 ms. Reduced motion skips the glitch and just hides (`clock.js:25`, DESIGN 5.6).
- `web/js/state.js` `reduceMotion` is the page's flag. The demo files are plain scripts and read the media query
  themselves.

## 4. Design

### 4.1 The card

One centred card, `#demoStart`, no full-screen sheet. The page's own empty lanes and nameplate show behind it,
which is also what makes the glitch reveal something. Same construction as `#tlClock`, own selectors, same tokens:

```
 o                                   o        plate, 360 px wide, --plate, --plate-edge, screws as clock.css
   ALM-1 DEMO                START              plate legend (--fs-legend, --track-legend, --t-legend); right: START
  +----------------------------------------+
  |  00:07                  2/4 UNPACKING   |    glass window; readout = elapsed m:ss, 24 px mono amber
  |  [#### ][#### ][##    ][      ]         |    strip: four segments, one per stage
  +----------------------------------------+
   RUNTIME  ENGINE  HISTORY  LIVE             lamps (the clock's .lamps look), lit as each stage completes
```

- **Readout** is elapsed time since navigation start (`performance.now()`), `m:ss`, tabular figures, ticking each
  second. It is the clock's own idiom and the honest sign of life on a slow link (the P10 measurement was 73 s
  ungzipped on a 1.6 Mbps simulated link).
- **Meta** (right of the readout) is `n/4 STAGE`, `--t-legend`.
- **Strip**: four equal segments; completed segments solid amber, the current one blinks in `steps(1)` at the
  clock's `lampBlink` rate (1.2 s), the rest are the dim track colour. Plain DOM spans, no SVG needed.
- **Lamps**: `RUNTIME` (Pyodide loaded), `ENGINE` (package unpacked), `HISTORY` (day seeded), `LIVE` (engine started,
  socket open). Lit lamp = `--chassis-amber` with the clock's glow; the current stage's lamp blinks like `hold`.
- Title text: legend `ALM-1 DEMO`; no sentence of prose. "Starting the engine" stays as the card's accessible
  name (`role="status"`, `aria-label`), and as the visible legend's right side only if it fits (decided in step 2).

### 4.2 Stages (worker protocol)

`worker.js` posts `{type:'_stage', n, of:4, key}` where `key` is `runtime|engine|history|live`, replacing the
free-text `_progress`: after `loadPyodide` (n=1), after `unpackArchive` (2), after the bridge has seeded (3, posted by
`bridge.start` through the same `post`), and on `_ready` (4). `_failed` stays. `DemoSocket` maps stages to the
card; it owns no timing of its own except the elapsed counter.

### 4.3 Completion

On `_ready`: light all four lamps and the strip, hold **300 ms** (so the full card is seen and the readout
freezes at the real startup time), then add class `glitch` to the card and, after **540 ms** (the clock's own
number), hide it and fire the socket `open`. The socket's `open` fires when the glitch ends, so the first snapshot and the rain arrive after the card has gone
(question 2 has the alternative).

- The glitch CSS is `#demoStart.glitch{ animation:clockGlitch .52s steps(1,end) forwards }` and
  `#demoStart.glitch .time{ text-shadow:3px 0 #ea5b34, -3px 0 #f4e6c4 }`: the keyframes come from `clock.css`, which
  the demo page already loads. If the keyframes were ever renamed the card would lose its animation silently, so a
  test pins the name (section 7).
- `prefers-reduced-motion: reduce`: no blink, no glitch, no hold; the card is plainly hidden on `_ready`. The
  elapsed counter still ticks (it is text, not motion).
- Closing is cancelled if the page is already being closed (no repeated `_ready`).

### 4.4 Failure

`_failed` or a worker `onerror`: the failing stage's lamp turns the error colour (`--accent-error`), the strip
segment stays dim, the legend becomes `START FAILED`, and the card shows the error text beneath the window in
`--t-value`, wrapped, selectable. No glitch, no auto-hide, no retry (a reload is the retry).

### 4.5 Hold flag for audits and pictures

`?hold` on the demo URL freezes the card at stage 2 and never completes: the legibility audit and screenshots need a
state that stays still. It exists only in `demo-socket.js`, and the build's own page has no other effect.

### 4.6 Where the code lives

`web-demo/demo.css` (card, all selectors under `#demoStart`), `web-demo/demo-socket.js` (stages, elapsed counter,
completion sequence), `web-demo/worker.js` and `web-demo/bridge.py` (stage posts), `tools/build_pages.py`
(`OVERLAY` markup). The `#demoMark` stays as it is. `web/` and `alm/` do not change.

## 5. Compatibility

- Product page and live service unchanged; the test that the product `index.html` lacks the demo markers stays.
- The vendored Pyodide, the dispatch, the engine and the tape are untouched; only what is shown while waiting changes.
- `DemoSocket` still fires `open` once, after the engine's snapshot is requested; nothing else in `socket.js`
  changes. The `_progress` message is removed (nothing else reads it).

## 6. Steps

1. **Stage protocol.** `worker.js` and `bridge.py` post `_stage`; `DemoSocket` records them. Test: a worker run
   (browser tier) sees stages 1 to 4 in order before `_ready`.
2. **The card** in `demo.css` and `OVERLAY`, with lamps, strip, elapsed readout, `?hold`. Run
   `tools/legibility.py` on `?hold` (the card has text on `--plate`). Look at it next to the clock (a screenshot
   pair, by eye).
3. **Completion**: hold, glitch via `clockGlitch`, reduced-motion path, failure state. Tests below.
4. **Docs**: P10 spec Progress, `ARCHITECTURE.md` module row for `web-demo/`, `OPERATIONS.md` (`?hold`), this
   spec's As built.

## 7. Acceptance

- Browser test: the card has four lamps, shows `00:0n` ticking; with `?hold` it stays on stage 2 with `RUNTIME`
  lit and `ENGINE` blinking; without it, after `_ready` the card gets `glitch` and its computed `animation-name` is
  `clockGlitch`, then is hidden within 700 ms of the class; the rain's first stream appears after that.
- Browser test with `reduced_motion='reduce'`: no `glitch` class ever appears, the card is hidden promptly,
  nothing animates (`getAnimations()` is empty on the card).
- Failure test: a bad worker path leaves the card up with `START FAILED` and the error text.
- Fast test: `web/css/clock.css` defines `@keyframes clockGlitch`; `demo.css` defines no keyframes with
  "glitch" in the name; `OVERLAY` and `HEAD` are not in `web/index.html`.
- `tools/legibility.py` on `?hold`: 0 failing elements.
- By eye (owner): the card beside the real clock and tape on the Chromebook; the glitch feels the same.

## 8. Risks

| Risk | Guard |
|---|---|
| Glitch drifts from the clock's (copied keyframes) | It reuses `clockGlitch` by name; a test fails if the name goes. |
| The card looks like the clock but not the same (hand-copied sizes) | Same tokens and the same px as `clock.css` 3-31; reviewed beside a clock screenshot (step 2). |
| A 300 ms hold plus 540 ms glitch delays the demo | 0.84 s once, after a 5 to 15 s load; reduced motion skips it. |
| Stage lamps lie on a slow link | They light only on real completions; the blinking current stage and the elapsed counter show it is alive, not that it is near done. |
| The pairing card (P5) later wants this | Kept as CSS under `#demoStart` so P5 can lift it; not shared now, deliberately. |

## 9. Decisions (owner, 2026-12-01)

1. **Stages only** (recommendation accepted by default; the owner did not object). **Progress honesty.** The strip is four stages, not bytes; on a slow link the wasm download (about 9.6 MB, 6.7
   MB gzipped) sits in stage 1 for most of the wait. A byte-true bar needs the worker to fetch the wasm itself with
   a reader and hand it to Pyodide (about 30 lines, one more thing to keep in step with Pyodide upgrades).
   Recommendation: stages only for now, add the byte count to the stage-1 meta later if the slow case matters.
2. **After the glitch** (owner's word). Rain under the glitch or after it. Recommendation as written: `open` (and so the first snapshot) after
   the glitch, so nothing competes with it. The alternative is `open` at the glitch's start, so rain is already
   falling as the card breaks up; livelier, but the rain would draw before the card has gone.
3. **`ALM-1 DEMO`** (recommendation, accepted by default). The text beside the lamps. Legend `ALM-1 DEMO` (recommended: no sentence, same as the clock's plate) or
   keep "Starting the engine" visible.

## 10. As built

- Steps 1 to 4 done. Files: `web-demo/demo.css` (card), `web-demo/demo-socket.js` (stages, elapsed readout,
  `?hold`, completion), `web-demo/worker.js` and `web-demo/bridge.py` (`_stage` 1 to 3; the fourth is `_ready`),
  `tools/build_pages.py` (`STAGES`, `OVERLAY`), `tests/test_pages.py`. `web/` and `alm/` untouched.
- The class for the four-segment strip is `.seg`, not `.strip`: `web/css/module.css` already owns `.strip` and
  its rules reached the card. Other class names (`.plate`, `.glass`, `.readout`, `.time`, `.meta`, `.lamps`)
  are only used under `#demoStart`; `.lamps` exists in `module.css` too and is overridden there.
- The card is centred with `inset:0; margin:auto` so the glitch's `transform` is free to animate.
- Engine events that arrive between `_ready` and `open` (the 840 ms of hold and glitch) are dropped: the
  snapshot that follows `_hello` covers them.
- Reduced motion: no hold, no glitch, no blinking; plain hide. The elapsed readout still ticks.
- Verified: browser tests for the glitch (computed `animation-name` is `clockGlitch`, four lamps lit, zero
  streams on screen while it plays, rain after), reduced motion (no `glitch` class, no running animations),
  `?hold` (stage 2, `History` working, readout ticking), failure (`START FAILED`, one failed lamp, error text,
  no glitch). `tools/legibility.py` on `?hold`: 0 failing elements.
- Not verified: the card beside the real clock and tape on the Chromebook, by eye (the glitch should feel the
  same); the failure state's colours in the audit (it is not reachable with `?hold`).
