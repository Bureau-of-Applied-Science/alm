# P4: the control module, glasses, legibility enforced

Status: draft, 2026-11-27. Depends on P3. To be completed to "ready" before P4 starts.

## Goal

The page becomes one glass and one instrument (DESIGN 5.10): the header, filter chips, presence pill,
status line and timeline column are replaced by CM-1, with lamps, a counter, and the TRANSPORT, LENS
(family strips), GLASS and LINK banks. Glasses G1 to G4 and DIM ship. Streams carry family glyphs
(DESIGN 4.9). **Every text element on every surface meets DESIGN 4.10, enforced by a test.** Normal and
screensaver mode are one surface.

Reference: `docs/mockups/module.html` (passes `tools/legibility.py` in every state as of 2026-11-27).

## Non-goals

- The tape and annunciator (P7, P8); the playback clock keeps its current form, restyled only to meet 4.10.
- Banded lanes (to be judged later).

## Legibility work in this phase (normative)

1. **Tokens**: the five `--t-*` tokens of DESIGN 4.10 replace every chassis text colour in
   `web/index.html`; `--ink-dim` and the debug message colour change as 4.10 lists.
2. **No opacity on text**: remove `opacity` from every element that contains functional text (today: the
   timeline toggle, the clock module, chips). Quiet comes from size, position and hue.
3. **Sizes**: 11 px minimum for functional text, 13 px for data on the glass; tracking at most 0.16 em on
   small uppercase legends.
4. **Unlit lamps are rings**; zero counters read `00` at 4.5:1.
5. **Decoration is marked**: `data-decorative` on `#nameplate`; `.ghost` on ghost streams.
6. **Fonts served locally**: Space Grotesk and JetBrains Mono (both SIL OFL) in `web/fonts/` as WOFF2,
   served by `alm.web` under `/fonts/`; the Google Fonts `@import` is removed. Licence files beside them.
7. **The test**: `tests/test_legibility.py` (browser tier) runs the audit from `tools/legibility.py` against
   the real page served by the `Server` fixture, for: normal and `?screensaver=1`; module folded and
   unfolded; each bank; each glass (with the glass's ground colour); a playback; the inspect view; the
   pairing card. Zero failures. The extension's options page is audited too.
8. **TUI**: the TUI's colours use the same values; the audit's thresholds are applied to its palette by a
   unit test (foreground against its background colour, no DOM needed).

Baseline failures this phase removes (DESIGN 4.10): `TIMELINE` toggle 1.35:1 at 10 px; brand line, chips,
status line 4.0:1.

## Design summary (to be expanded)

- Page split into ES modules without a build step (PLAN 11): `web/js/socket.js`, `rain.js`, `inspect.js`,
  `clock.js`, `module.js`, `lens.js`, `glass/*.css`; `alm.web` serves `web/` statically.
- Link health as engine state (`links` event, per collector `ok | retrying | down` and lag).
- Glass and dim are preferences (P3); glass switch is a stepped cut; reduced motion respected.
- Keys: Space hold, `L` lens, `G` glass, `T` window, `A` away, `M` module, `K` acknowledge (P7).

## Acceptance (to be expanded)

- `tests/test_legibility.py` green over every state above.
- Existing UI tests (screensaver exit, desk events, timeline) green, rewritten only where they addressed the
  removed header and footer by selector.
- README media regenerated (`tools/screenshots.py`), every image looked at before committing.
- Judged on the Chromebook display at saver distance: module legends, lamps, counter (TODO E8 absorbs this).
