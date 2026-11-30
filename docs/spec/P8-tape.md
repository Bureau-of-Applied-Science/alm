# P8: the tape (timeline exploration: finding and replaying any moment of the record)

Amended 2026-11-30 by [`P8d-marks.md`](P8d-marks.md): the marks, the MARKS row and stepping (sections 4 and 6.2 to
6.4).

Status: built 2026-11-28 (P8a: 5d65ad4 kinds, 5947369 ranges, 8fa893f seek and speed, 7854510 cue, ba47915 rollup,
6e9abf9 query, 51be47f landmark play and trace; P8b: 9b8ad51 the view, 88c5167 fast-forward, then go to, the overview
frame, tests and docs). See "As built" at the end; the by-eye checks on the device are still to do. Was: ready, 2026-11-27. Depends on P3 (full history rows, lens verdicts, replan, `skipped_by`) and P4 (the
module's TRANSPORT bank, the clock as a module, tokens, the legibility test). Independent of P5 to P7; uses P7's
`SILENT` landmarks when P7 exists. Product spec: DESIGN 5.6 (timeline) and 5.12 (the tape). View mockup:
`docs/mockups/module.html?tape=1` (exploring) and `?play=1` (playing).

This is the most involved interaction in ALM. The spec is long on purpose: every state, every gesture and every
number is decided here, so the build is a matter of following it.

## Goal

Today the timeline answers one question: "the last N, ending now" (six window keys, a digest replayed at a fixed
speed, a small clock). The tape answers the other one: **"show me that moment"**. The whole record on the screen
is drawn as density over time, one track per busy family, with the moments worth finding marked on it (bursts,
silences, gaps in the record, someone at the desk, rare errors). A person can browse it while live continues,
point at any time and read what was there, mark a range and play it, jump from landmark to landmark, slow down or
speed up, and seek within a playback. The window keys keep working as shortcuts.

It is still not a log viewer: there is no table and no search box. The tape finds moments; the rain reads them.

## Non-goals

- Searching text, listing entries, exporting. (Trace, P3, is the one "find this thing" tool.)
- Reading history older than the screen keeps (default 7 days) from the collector (14 days). Designed in
  section 13 as P8c, not required for P8.
- Statistical silence detection (P7). The tape draws P7's `SILENT` landmarks when they exist.
- Zooming the rain itself: the glass keeps its constant speed (DESIGN 4.2).

## Vocabulary

| Term | Meaning |
|---|---|
| **Record** | The screen's history: everything stored, from `oldest` to now. |
| **Tape** | The record drawn as density over time (TP-1). |
| **Track** | One horizontal band of the tape for one family (up to four) or `OTHER`. |
| **Slice** | One column of the tape: the time one pixel-column group stands for at the current zoom. |
| **Zoom** | How much time the visible tape spans: `7D`, `3D`, `24H`, `6H`, `1H`, `15M`. |
| **Cursor** | The time under the pointer while browsing; read out in the counter box. |
| **Cue** | A range marked with IN and OUT, ready to play. Engine state, shared by every client. |
| **Head** | The virtual time a playback has reached (today's `virtual_now`). |
| **Speed** | How fast a playback sweeps: `½`, `1`, `2` times the default, or `1:1` (real time, short ranges). |
| **Landmark** | A moment worth finding, drawn on the tape and listed under it. |
| **Gap** | A span the record does not cover although it should (the collector was down). Hatched, labelled. |

## Starting point (after P3 and P4)

- `Playback(rows, v_start, v_end, real_start, duration_s=None, flagged_only=False, budget=2.0, lens, solo)` with
  `replan`, `skipped_by`, `pause/resume`, `step`, `done`; the plan is built up front, one bucket per second of
  playback, `BUDGET_PER_S = 2.0` (DESIGN 5.6).
- `playback_duration(window_s)` interpolates the table (5m in 30 s ... 24h in 240 s), minimum 15 s, maximum 240 s.
- Engine: `start_playback(window_s, flagged_only)`, `pause_playback`, `resume_playback`, `stop_playback`, the
  catch-up after a live pause (`kind = "catchup"`), the away return (`flagged_only`), trace playback (P3).
  `playback` events carry `window_s, v_start, v_end, rate, virtual_now, paused, skipped, flagged_only, kind`; the
  clock is derived locally from them (invariant 2).
- `History.rows(t0, t1, levels, trace)` returns full rows; the table is indexed `(t, source, message)` (unique),
  usable for time ranges because `t` leads.
- The page: TL-1 clock (`web/js/clock.js`), TRANSPORT bank with window keys, tokens, legibility test.
- ALM's own entries (source `alm`) carry no kind; desk entries (source `desk`) neither. Messages today:
  `lost <label>, retrying`, `collector on <label> is not collecting`, `... is collecting again`,
  `<ip> hit us <n>x in 60s (...)`, the protocol warning.
- Volume: about 7,000 entries a day on the reference screen; up to 5M rows on a busy one.

## 1. States

Two independent things: the **transport** (engine state, shared) and whether the **tape is open** (renderer
state, per viewer, like the module being unfolded).

```
transport:   LIVE ──play──> PLAYING <──hold/resume──> HELD
              ^                │   │
              │            end │   │ seek, speed: stay PLAYING (or HELD)
              └──live── ENDED ─┘   └──live──> LIVE
cue:         none | {in, out}         (engine state; independent of the transport)
tape:        closed | open            (local; open while LIVE = browsing; open while PLAYING = following)
```

- **LIVE, tape closed**: today. **LIVE, tape open**: browsing; the rain stays live above the tape.
- **PLAYING/HELD**: today's playback rules (live info hidden, live warn/error bank, the counter shows them).
- **ENDED**: today's tail (the clock stays while replays cross, then glitches away); with the tape open, the head
  rests at OUT and the tape stays.
- Window keys (`5M`...`24H`) are shortcuts: cue `[now - W, now]` and play at once, as today. Catch-up, away
  return and trace replay are playbacks of their own ranges and show on the tape like any other.
- Closing the tape never stops a playback: the tape shrinks back into the TL-1 clock and the playback goes on.

## 2. Engine (P8a)

### 2.1 Playback of any range

`engine.start_playback(t0, t1, *, speed="1", kind="range", trace=False, flagged_only=False) -> bool`

- `t0 < t1 <= now`, `t0 >= oldest - 60`; ranges are clamped to the record. Minimum length 10 s.
- `speed` is one of `"half"`, `"1"`, `"2"`, `"real"`. The playback duration is
  `playback_duration(t1 - t0) / {"half": 0.5, "1": 1, "2": 2}[speed]`, so `½` takes twice as long and shows a
  fuller digest (the per-second budget is fixed), `2` takes half as long and shows a sparser one.
  `"real"` means rate 1 (virtual seconds pass at real speed); it is allowed only for ranges of 30 minutes or less,
  and its budget is the screen's capacity, not 2 a second: everything plays except what `MAX_ACTIVE` cannot hold.
- `kind` names why it plays: `window` (a window key), `range` (a cue), `landmark`, `trace`, `catchup`, `away`.
  The existing `start_playback(window_s, flagged_only)` becomes a thin wrapper (`kind = "window"` or `"away"`).
- The lens applies (P3): only `show` rows are planned; traced rows always.

### 2.2 Seek

`engine.seek_playback(v) -> bool`, `t0 <= v <= t1`:

- The head jumps to `v`: `replan(rows from v to t1)` (P3), `real_start` recomputed so the clock continues from `v`
  at the same rate. Entries between the old head and `v` are not counted as skipped (they were jumped, not passed);
  `skipped` and `skipped_by` keep what was passed before the jump.
- Streams already on the glass finish their crossing; nothing replays twice: the replan starts strictly after
  `v` for a forward jump; a backward jump replays from `v` (that is what a backward seek is for) and the counters
  note it (`shown` keeps counting).
- A held playback seeks and stays held. Event `playback{state: "seek", ...}`.

### 2.3 Speed

`engine.set_playback_speed(speed) -> bool`: replans from the head with the new duration for the remaining span;
the clock keeps its place. Event `playback{state: "speed", ...}`. `"real"` is refused for ranges over 30 minutes.

### 2.4 The cue

`engine.cue: {"in": t0, "out": t1} | None`, actions `cue{in, out}` (validated: inside the record, `in < out`,
`out <= now`; a cue reaching "now" is stored as a cue to now and tracks it: `out: "now"`) and `cue_clear`.
Event `cue{in, out}` or `cue{in: null}`; snapshot `cue`. `play` of a cue is `playback{from: in, to: out}`.

### 2.5 Protocol additions

| Action | Effect |
|---|---|
| `playback{from, to, speed?, trace?}` | the range form; `playback{window}` stays |
| `playback_seek{v}` | seek |
| `playback_speed{speed}` | speed |
| `cue{in, out}`, `cue_clear` | the cue |
| `landmark_play{t, span?}` | play `[t - span/2, t + span/2]` (default span by zoom, sent by the page), `kind = "landmark"` |
| `tape_query{id, from, to, slices}` | answered to the asking client only with `tape{id, ...}` (section 3) |

`playback` events gain `from, to` (aliases of `v_start, v_end`), `speed`, and `state` values `seek` and `speed`.
`playback_stats` keeps `skipped` and `skipped_by` (P3).

## 3. The tape's data (P8a)

### 3.1 Rollup

A table maintained beside `entries` in the screen's history:

```sql
CREATE TABLE rollup(minute INTEGER NOT NULL, source TEXT NOT NULL, family TEXT NOT NULL, level TEXT NOT NULL,
                    n INTEGER NOT NULL, PRIMARY KEY (minute, source, family, level)) WITHOUT ROWID;
```

- `minute = floor(t / 60)`. Updated in `History.flush`, in the same transaction as the entries it counts: the
  flush notes `max(rowid)` before inserting, inserts (the unique index silently drops duplicates), then upserts
  (`n = n + excluded.n`) the counts of `SELECT ... FROM entries WHERE rowid > :before GROUP BY minute, source,
  family, level`. Only rows really inserted are counted, so a re-synced duplicate never counts twice (a test
  re-syncs the same rows).
- Pruned with the entries (same cut-off minute); the row cap prunes the rollup's oldest minutes accordingly.
- Built once for an existing history on open when the table is new (`INSERT ... SELECT ... GROUP BY`), logged
  with its duration; about 5 s for 5M rows on the reference machine, measured in the step that adds it.
- Size: at 7,000 entries a day over about 20 active sources, under 100,000 rollup rows for 7 days.

### 3.2 The query

`tape_query{id, from, to, slices}` (also `History.tape(...)` for tests):

- `slices` is how many columns the page draws (its pixel width divided by the slice width, at most 2,000). The
  slice length is `(to - from) / slices`, rounded up to a whole minute when it is a minute or more.
- **Slice of a minute or more**: summed from `rollup`. **Under a minute** (zoom `15M` and `1H` on wide screens):
  counted from `entries` directly (`GROUP BY CAST((t - from) / slice AS INT)`), which is small at those spans.
- **Tracks**: the four families with the most entries in the range, in fixed family order, plus `OTHER` for the
  rest; each track is a list of `[n, warn, error]` per slice. With fewer than four families, fewer tracks.
- **The lens**: counts exclude **muted** families and sources (they are not on the glass either); ghosts count
  (they are density on the glass). The reply says how many were muted in the range (`muted: n`).
- **Landmarks** (section 4) and **gaps** (section 5) in the range, and `oldest` (the record's start) and `now`.
- Reply size: 5 tracks x 2,000 slices x 3 small integers: about 100 KB of JSON at the extreme, usually 10 to 20 KB.
- Budget: under 100 ms for `7D` at 1,000 slices on a 5M-row store (a test with a synthetic store; marked slow).

### 3.3 Freshness

While the tape is open and its view includes now, the page re-queries the visible span every 20 s, and once when
a link comes back (`links`). Nothing is pushed per entry.

## 4. Landmarks

ALM's own entries and desk events gain kinds (in P8a), set where they are produced:

| Kind | Produced by | Fields | Drawn as |
|---|---|---|---|
| `alm:burst` | burst detector (engine and collector) | `ip`, `n` | orange-red notch on the top rail |
| `alm:lost`, `alm:back` | `follow_command` (`back` is new: recorded, never shown live) | `link` | short amber tick; the span between them is drawn as a thin line if over 2 minutes |
| `alm:gap` | the collector, when it starts and its last liveness stamp is over 3 minutes old (new; recorded, streamed, never live) | `from`, `to` | hatched span (section 5) |
| `alm:stale`, `alm:fresh` | `CollectorWatch` (today's "not collecting" / "collecting again") | `link` | as `lost`/`back` |
| `alm:silent` | P7 | `source`, `since` | amber outlined notch |
| `desk:opened`, `desk:input`, `desk:dismissed` | the engine's desk events | `how` | cream tick under the baseline |
| rare error | derived at query time: an `error` whose signature occurs at most 3 times in the range | `kind` or signature | a small orange-red dot on its family's track |

- The landmarks of a query are those in the range, merged when several of one type fall in one slice
  (`BURST x3`), at most 200 per reply (the rarest types kept first: gap, silent, burst, desk, rare error, lost).
- The **MARKS** row under the tape lists the five nearest to the cursor (or the head while playing), each as a key:
  time, type legend, one short detail (`03:12 BURST 198.51.100.7`, `02:00 SILENT backup`, `21:40 NO DATA 1H05`).

## 5. Gaps and the edges of the record

- A **gap** is a span the collector did not record: an `alm:gap` landmark with `from` and `to`. Drawn hatched
  across every track, labelled `NO DATA` with its length. Absence must never look like calm (DESIGN 5.12).
- Before `oldest` the tape draws `NOT RECORDED` in the same hatch, lighter; the zoom cannot scroll past it.
- A screen following sources directly (no collector) has no gap landmarks: its followers resume by cursor and the
  record has no holes, except for plain files, which cannot be re-read (ARCHITECTURE 9).
- Quiet is not a gap: a span with no entries but no gap landmark is drawn as an empty, ungated track (P7's
  `SILENT` says when quiet is suspicious).

## 6. The view (P8b)

### 6.1 Where it lives

TP-1 is the TL-1 clock grown along the bottom of the glass: the counter box at the left (where the clock is), the
tracks to its right, the module at the far right sits above it. Opening (`TAPE` key in TRANSPORT, or `Y`) grows
it in three steps (about 60 ms each); closing shrinks it back. The lanes give up the tape's height (150 px on a
900 px glass; 130 px under 700 px) while it is open; streams in the lanes that would be covered finish in the
remaining lanes (no stream is cut off mid-crossing: the lane count shrinks only as lanes empty).

### 6.2 Layout

```
 TP-1 TAPE   EXPLORE                              ZOOM [7D] [3D] [24H] [6H] [1H] [15M]  SPEED [½] [1] [2] [1:1]   [LIVE]
┌───────────────┬────────────────────────────────────────────────────────────────────────────────────────────────┐
│ TUE 03:12     │ ▾burst                           ▾          ╔═IN══════════OUT═╗                 ▾               │
│ CURSOR        │ ▲ ▁▂▁▃▂▁▁▂▃▅▃▂▁▁▁▂▂▁▂▃▂▁ ░░░░░░ ▁▂▂▃▇█▇▃║▂▃▂▂▂▃▃▂▂▃▂▃▂▂▂║▂▁▁▂▂▁▁▁▂▂▃▂▂▁▂▂▂▂▁▁▂▂▂▂ │
│ 412 ENTRIES   │ ● ▁▁▁▁▁▁▂▃▅▆▆▅▃▂ ░░░░░░ ▁▁▁▁▁▁▁▁▁▁║▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁║▁▂▃▅▆▇▇▆▅▄▃▂▂▁▁▁▁▁▁▁▁▁ │
│ WARN 3 ERR 1  │ ■ ▁▁▁▁▁▁▁▁▁▁▁▁▁▁ ░░░░░░ ▁▁▁▁▁▁▁▁▁▁║▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁║▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁ │
│ TOP ufw 361   │ ▬ ▂      ▂      ░░░░░░  ┊ expected backup ▂      ▂      ▂      ▂      ▂               │
│               │ · ▁▁▁▁▁▁▁▁▁▁▁▁▁▁ ░░░░░░ ▁▁▁▁▁▁▁▁▁▁║▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁║▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁ │
│               │ -24H    18:00         00:00          06:00              NOW      ' cream desk ticks    │
├───────────────┴────────────────────────────────────────────────────────────────────────────────────────────────┤
│ MARKS [03:12 BURST 198.51.100.7] [02:00 SILENT backup] [21:40 NO DATA 1H05] [18:02 DESK input]                  │
│ CUE 02:40 to 03:40 · 1H · 60X · ABOUT 60 S        [<< MARK] [PLAY] [MARK >>]                         [CLEAR]    │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Counter box** (left, 200 px): while browsing, the cursor's slice: day and time, entries, warn and error
  counts, the top source; with no pointer, the cue or the head. While playing: today's clock readout (head time in
  replay amber, large), `NOT SHOWN +412` and its top three sources (`skipped_by`), and the cue line. Legends in
  `--t-legend`, values in `--t-value`, the time in replay amber.
- **Tracks**: up to four family tracks and `OTHER`, each with its glyph at the left in `--t-legend`. Bars are
  drawn on a `<canvas>` (device-pixel-ratio aware), not SVG: up to 5 x 2,000 marks redraw in a frame. Heights on a
  log scale (`log2(1 + n) / log2(1 + max)` of the track's own maximum in view, so a quiet family and a flood both
  read); a warn tick (amber) or error tick (orange-red) on top of a bar when that slice held any. Inside the cue,
  bars are brighter. Non-text marks meet 3:1 against the tape's ground (DESIGN 4.10): info bars use `#3E8A49` at
  rest and `#58B264` inside the cue; ticks use the level colours at full strength.
- **Rails**: landmarks on a top rail (notches, section 4), desk ticks under the baseline, the time scale under that
  with labels chosen per zoom (`7D`: days; `24H`: every 6 h; `6H`: hourly; `1H`: every 10 min; `15M`: every 2 min),
  never more than eight labels, all at 11 px.
- **Cue**: IN and OUT brackets in chassis amber spanning all tracks, with grab handles 32 px tall for touch; the
  cue line under the MARKS row reads `CUE <in> to <out> · <length> · <rate>X · ABOUT <duration>` so the person
  knows how long PLAY will take before pressing it.
- **Head**: a 2 px replay-amber line across the tracks while playing; the cursor is a 1 px `--t-legend` line.
- **Keys**: ZOOM and SPEED groups top right (lit lamp on the active one), LIVE (stops a playback; with no
  playback, closes the tape), `<< MARK`, `PLAY`/`HOLD`, `MARK >>`, `CLEAR` (the cue). `1:1` is drawn disabled
  (ring lamp, `--t-off` legend, still 4.5:1) when the cue is over 30 minutes.

### 6.3 Gestures

| Gesture | Browsing (no playback) | Playing or held |
|---|---|---|
| Point at a track | cursor readout | cursor readout (the head keeps its readout in the clock line) |
| Tap a track | cue a range centred there, length by zoom: `7D` 1 h, `3D` 30 min, `24H` 15 min, `6H` 5 min, `1H` 2 min, `15M` 1 min | inside the playing range: seek there; outside: cue there (the playback goes on) |
| Double-tap a track | cue there and play | seek there (inside) or start a new playback there |
| Drag across tracks | cue exactly the dragged span (snaps to whole slices) | same; does not touch the playback |
| Drag an IN/OUT handle | adjust the cue | same |
| Drag the head | none | seek (on release; the readout follows while dragging) |
| Tap a landmark notch or a MARKS key | `landmark_play` around it | same: replaces the playback |
| Wheel or pinch | zoom one step around the pointer | same |
| Drag on the scale (or an empty part when zoomed) | pan | pan (the view no longer follows the head until LIVE or `F`) |

While playing, the view **follows the head** in pages: when the head reaches 90% of the visible span, the view
jumps (a stepped cut) so the head sits at 10%. Panning stops following; `F` resumes it.

### 6.4 Keys (tape open)

`Y` tape open/close · Space play the cue / hold / resume · `[` and `]` set IN or OUT at the cursor (or the head)
· `,` and `.` previous or next landmark (play it) · `+` and `-` zoom · `←` and `→` pan one tenth · `F` follow the
head · `1` to `4` speed `½ 1 2 1:1` · `L` live · Escape: clear a drag in progress, else close the tape.

### 6.5 With the rest of ALM

- **Lens** (P3): the tracks show what the lens does not mute; the counter box adds `MUTED nn` when the range has
  muted entries. Changing the lens re-queries.
- **Trace** (P3): a cream line over the tracks draws the traced value's own density in the view (a second small
  query with `trace`), and MARKS adds its first and last appearance. `REPLAY ITS 24H` cues the last 24 hours with
  the trace and plays.
- **Catch-up and away return** draw on the tape as their own cues when the tape is open (kind in the legend:
  `CATCH-UP`, `SINCE YOU LEFT`).
- **Annunciator** (P7): acknowledging a tile while the tape is open cues the tile's moment.
- **Screensaver mode**: identical; every gesture has a tap or drag form; targets at least 32 px; the tape does not
  intercept the 24 px exit-swipe zones (it starts 34 px from each edge).
- **Reduced motion**: no stepped growth, no paging cut (the view jumps instantly), no blinking.

## 7. Legibility

Everything in 6.2 follows DESIGN 4.10: text tokens, 11 px minimum, no opacity on text, solid plate. The
`tests/test_legibility.py` states gain: tape open browsing; cursor over a busy slice; a cue set; playing; held;
`1:1` disabled; a gap in view; with each glass.

## 8. Tests

- **Engine** (fake clock): range playback of every `kind`; speeds change duration and keep the budget; `real` plays
  everything up to `MAX_ACTIVE` and is refused over 30 minutes; seek forward and backward (no entry shown twice on
  a forward seek; the clock continues from the target; held stays held); speed change keeps the head; cue
  validation and the `out: "now"` form; landmark kinds produced by the burst detector, followers, `CollectorWatch`,
  the collector's start and desk events; `alm:back` and `alm:gap` never spawn live.
- **Rollup**: equals a `GROUP BY` over `entries` after random inserts, re-synced duplicates, pruning and the row cap
  (property test); built once for an existing store; the 5M-row timing (slow tier).
- **Query**: tracks (top four plus OTHER), sub-minute slices from raw rows, muted excluded and counted, landmarks
  merged and capped, gaps, `oldest`; reply only to the asking socket.
- **Browser**: open and close (the playback survives closing); cursor readout; tap to cue at each zoom; drag to
  cue; handle drag; double-tap to play; landmark tap plays; seek by tap and by dragging the head; following and
  paging; panning stops following and `F` resumes; zoom steps; every key in 6.4; legibility states of section 7;
  reduced motion.
- **Collector**: on start after downtime it records one `alm:gap` with `from` and `to`, streamed like any entry.

## 9. Steps

P8a (engine and data):

1. Kinds for ALM's own entries and desk events (section 4), including the new recorded-only `alm:back`, and the
   collector's `alm:gap` (collector redeploy).
2. `start_playback` for ranges, speeds, `real`; the wrapper for window keys; kinds in events.
3. Seek and speed change on top of P3's `replan`.
4. Cue state, actions, events.
5. Rollup table, its maintenance in `flush`, pruning, the one-time build, the property test.
6. `tape_query` and `History.tape`, landmarks, gaps, the lens; the performance test.

P8b (the view):

7. `web/js/tape.js` and `web/css/tape.css`: growth from the clock, the counter box, canvas tracks, rails, scale.
8. Cursor readout, cue by tap and drag, handles, MARKS, the cue line, PLAY/HOLD/LIVE/CLEAR.
9. Seek gestures, following and paging, zoom and pan, keys.
10. Lens, trace overlay, catch-up and away cues; screensaver and reduced-motion behaviour.
11. Legibility states, README media (a tape still), ARCHITECTURE and DESIGN updated, spec as built.
12. Judged on the device: reading density at saver distance, touch handles, the paging cut.

## 10. Acceptance

- Every test of section 8 green with `ALM_MEDIA_DENY` set.
- `tape_query` for `7D` at 1,000 slices under 100 ms on a synthetic 5M-row store.
- On the device: from across the room, the busy hours and a burst are visible on a `24H` tape; a person can find
  last night's burst, play the five minutes around it, slow it to `½`, seek back one minute and catch the first
  probe, without reading any instructions.

## 11. Risks

- **Rollup drift from the entries** (double counting re-synced rows): the property test re-syncs; the flush counts
  only inserted rows.
- **A huge query blocking the engine loop**: queries run in a worker thread (`asyncio.to_thread`) with the
  history's lock; a second query from the same client cancels the first.
- **Seek confusion** (a backward seek replays things already seen): that is intended and the clock shows the head
  moving back; the counters say so.
- **Canvas text and legibility**: no text is drawn on the canvas; every label is DOM, so the audit sees it.

## 12. Numbers in one place

| What | Value |
|---|---|
| Zoom levels | 7D, 3D, 24H, 6H, 1H, 15M |
| Tap-to-cue length by zoom | 1 h, 30 min, 15 min, 5 min, 2 min, 1 min |
| Landmark play span | the tap-to-cue length of the current zoom, centred |
| Speeds | ½, 1, 2 times the default duration; 1:1 only for ranges of 30 min or less |
| Default duration | DESIGN 8 table, interpolated, 15 s to 240 s |
| Re-query while open | every 20 s when the view includes now |
| Follow paging | jump when the head reaches 90% of the view, to 10% |
| Tape height | 150 px (130 px under 700 px of glass) |
| Max slices per query | 2,000 |
| Max landmarks per reply | 200 |
| Collector gap threshold | 3 minutes without a liveness stamp |
| Rare error | signature seen at most 3 times in the range |

## 13. P8c (later): history older than the screen keeps

The collector keeps 14 days; the screen 7. P8c would let the tape scroll into the collector's older record:
the hello line gains `oldest`; the page draws the span between the collector's `oldest` and the screen's as
`ON COLLECTOR`; cueing there asks the engine to fetch the range (`stream --since --until`, a new `--until` flag)
into a scratch in-memory store and play from it. Designed so P8 does not foreclose it; not built in P8.

## As built (differences from the text above, and why)

1. **Added during the build, at the owner's request**: (a) **fast-forward through quiet**: a playback jumps over
   stretches with nothing to show (nothing due for 2 s of playback and 1 s since the last entry appeared; it lands
   0.75 s before the next entry, or at the end), event `playback{state: skip, skip_from, skip_to}`, shown as
   `FF +2H14` on TL-1, a row in the counter box and a flash on the tape; preference `skip_quiet`, default on, a
   `SKIP QUIET` key on the tape. (b) **Go to a date and time**: `GO TO` (or `G`) opens a date-and-time field;
   going centres the view on that minute and cues around it. (c) **The overview strip** (`RECORD`) under the tracks:
   the whole record with a draggable **frame** for the visible span; drag to move, drag an edge to resize to any span
   between the zoom steps (no zoom key lit then), tap outside the frame to jump. `N` returns to now; at the live
   edge, zooming keeps now in view (zooming around the middle drifted the view into the unrecorded past).
2. **`play_range`, not a new `start_playback` signature**: `start_playback(window_s, ...)` stays (the TUI, the away
   return and the web call it) and wraps `play_range(t0, t1, ...)`. Window keys, away and trace keep their length;
   only cues and landmarks are clamped to the record.
3. **A second rollup at ten minutes** (`rollup10`): the per-minute rollup alone answered a week of the synthetic 5M-row
   store in 0.9 s (grouping 700,000 rows). Slices are whole grains: under 2 h of span from the entries, up to 2 days
   from the minute rollup, beyond from the ten-minute one. Measured on the worst case (23 sources, every minute,
   5M rows): 7D 100-130 ms, 3D 50 ms, 24H 150-180 ms, 15M 20 ms; the one-time build about 8 s per table. A new test
   tier, `pytest -m slow`, holds the week at under 300 ms.
4. **Rare errors** are found only when the range holds at most 20,000 errors (counted from the rollup first); a range
   with more has nothing rare enough to look for, and skipping the read keeps the budget.
5. **Muted counts** come from the same grouped read (a flag column), not a second scan.
6. **The tape is 296 px tall** (268 under 700 px of glass), not 150: the mockup's rows (head, tracks, overview, marks,
   cue line) with 30-32 px keys do not fit in 150. The lanes are squeezed to the remaining height rather than
   reduced in number, so no stream is cut off; they return to full height when the tape closes.
7. **The counter box names the top family**, not the top source: the tape's data is per family (sources would make
   the reply many times larger). The top sources of what a playback left out are named, from `skipped_by`.
8. **Landmark notches** are DOM buttons (24 px hit area) on the rail; desk events are cream ticks drawn on the canvas
   under the baseline and listed in MARKS. Trace first and last appearance are landmarks of type `trace`.
9. **Keys** `G` (go to) and `N` (now) were added; while the tape is open it captures its keys first, so `L` is live
   there (the lens key elsewhere) and Escape closes the tape before it would leave the screensaver.
10. **Not built**: P7's `SILENT` landmarks (P7 does not exist yet; the type is drawn when it appears), and the
    annunciator's cue (P7). P8c as designed.
11. **To do on the device**: reading density at saver distance, the touch handles and the frame by finger, the paging
    cut while following, and the acceptance walk of section 10. **Deploy**: the collector must be redeployed (step 1:
    burst kinds and `alm:gap`); the screen's history gains the rollups and two partial indexes on first start (back up
    first).
12. **Stays where it is put** (fixed after the build): a released cue or head is drawn where it was dropped until the
    engine echoes it (1.5 s at most), a cue cannot be dragged to before the record, and the overview frame stops at
    the strip's ends and snaps to now while held.

