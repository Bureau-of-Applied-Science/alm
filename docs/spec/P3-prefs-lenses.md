# P3: preferences, lenses with ghosts, trace, the digest by family

Status: built 2026-11-27 (commits a886602 rows, 4e0a8df lenses, 9dd971e preferences, 6c39bf2 the lens in ingest,
bc0d742 lens actions, 88817d8 trace, e8c580f digest, f943dd3 page and TUI, plus docs). See "As built" at the end.
Depends on P2b (families, probes, kinds on every entry). Blocks P4 (the module draws what this phase computes),
P7 and P8 (both read lens state and full history rows).

## Goal

What reaches the glass becomes a choice made per screen, and it never touches the record. A screen has
preferences (glass, dim, the active lens, its lens definitions) owned by the engine and shared by every client.
A lens sets a floor per family or source; what falls below it becomes a **ghost** (shape without words), what
is muted leaves the glass and is counted. Solo and trace focus attention for a moment. Info refused by the rate
limiter becomes ghosts instead of vanishing, so density stays honest. Timeline playback spends its digest on
what passes the lens, fairly across families first, and replans when the lens changes mid-playback. History
rows are read back whole (feed, family, kind, fields), which closes P2b's gap: replayed pattern-feed entries are
explained by their rule.

Product spec: DESIGN 5.11 (lenses, ghosts, channel strips, trace) and 4.9 (families). Architecture: PLAN 5, 6.

## Non-goals

- No control module, glyphs or glasses on the page (P4). In P3 the page learns only enough to render what the
  engine now sends: ghost streams, traced streams, lens changes to streams already on the glass.
- The header filter chips keep working exactly as today until P4 removes them (see "The old level filter").
- No per-viewer preferences: every client of a screen sees the same lens (DESIGN 7.3).
- No new playback shapes (ranges, seek, rate): P8. P3 only changes what a playback selects.
- The TUI gets no lens controls; it renders the result (ghosts skipped, traced marked).

## Starting point (2026-11-27, after P2b)

- `RainEngine.ingest_entry` (alm/engine.py) runs: history, burst, the info token bucket (`INFO_PER_SEC = 2.0`,
  burst 4), banking (away, live pause or playback: warn/error to `flagged`), the level filter
  (`level_filter`, exact level, set by `set_filter`), `MAX_ACTIVE = 30`, then `_add_stream`.
- `Stream` carries level, source, message, ts, timing, replay, caught, hold state and `kind`.
- `History.between(t0, t1, flagged_only)` returns `Row = (t, level, source, message)`; the table also stores
  `feed, fields, family, kind` (P2a, P2b) that nothing reads yet.
- `playback.select_bucket` shares each pool round-robin across **sources** (`_by_source`, `_fair`).
  `Playback` plans the whole digest at construction from the rows it is given.
- `_playback_tick` unpacks rows as `epoch, level, source, message`; `stop_playback` replays `flagged`.
- `explain.lookup_kind` exists; replayed streams have no kind (rows do not return it).
- WebSocket actions (alm/web.py): catch, release, explain, live_pause, live_resume, dismiss, toggle_presence,
  desk, playback{window}, playback_pause, playback_resume, playback_stop, set_filter{level}.
- The TUI's keys `1`-`4` call `set_filter`; its status line shows `filter: <level>`.
- Data volume on the reference screen: about 7,000 entries a day; the store caps at 5M rows.

## Design

### 1. Preferences (`alm/prefs.py`)

One table describes every preference; everything else reads it.

```python
@dataclass(frozen=True)
class Pref:
    key: str
    kind: str                 # "choice" | "int" | "bool" | "lenses"
    default: object
    choices: tuple = ()       # for "choice"
    bounds: tuple = ()        # (lo, hi) for "int"
    doc: str = ""             # one line; docs/prefs.md is generated from these

PREFS = {p.key: p for p in (
    Pref("glass", "choice", "g1", ("g1", "g2", "g3", "g4"), doc="Background of the display (DESIGN 4.8)."),
    Pref("dim", "int", 1, bounds=(1, 3), doc="Whole-display dimmer: 1 full, 2 about 70%, 3 about 45%."),
    Pref("lens", "choice", "L1", doc="The active lens, by code (DESIGN 5.11)."),       # choices: codes in "lenses"
    Pref("lenses", "lenses", BUILT_IN_LENSES, doc="Lens definitions: built-ins plus your own."),
    Pref("replay_badge", "choice", "mixed", ("mixed", "always"),
         doc="REPLAY tag on replayed streams: only where live and replayed share the glass, or always."),
    Pref("module_fold_s", "int", 6, bounds=(3, 30), doc="Seconds before the control module folds itself."),
)}
```

- Stored in the screen's history DB, table `prefs(key TEXT PRIMARY KEY, value TEXT NOT NULL)`, value JSON.
  Without a history (`--no-history`, `--demo`), preferences live in memory.
- `engine.prefs` (a dict) is loaded at start; unknown keys in the table are ignored and logged once.
- `engine.set_pref(key, value) -> bool` validates against the table (type, choices, bounds; `lens` must name a
  lens in `lenses`; `lenses` validated as in section 2), stores, and broadcasts `prefs{prefs}` (the whole map,
  small). Invalid input is refused silently, like every other action (ARCHITECTURE 6).
- `snapshot.prefs` carries the map.
- `tools/prefs_doc.py` writes `docs/prefs.md` (key, type, default, choices, doc) from the table;
  `tests/test_prefs.py` fails when the committed file differs from what the tool would write.
- `alm pref get|set|export|import` is P5; P3 adds only the engine side and the action.

### 2. Lenses (`alm/lenses.py`)

```python
FLOORS = ("err", "warn", "all")          # what reads in full; below the floor is a ghost

@dataclass(frozen=True)
class Lens:
    code: str                            # "L1".."L9"; built-ins are L1-L4
    name: str                            # shown on the key, uppercase there; under 12 characters
    floors: Mapping[str, str]            # "*" | "family:<name>" | "source:<name>"  ->  floor
    mute: frozenset[str]                 # "family:<name>" | "source:<name>"
    builtin: bool = False
```

Keys are explicit (`family:security`, `source:CRON`, `*`) so a source that happens to share a family's name is
never ambiguous. The module shows them without the prefix.

Built-ins (DESIGN 5.11):

| Code | Name | floors | mute |
|---|---|---|---|
| L1 | ALL | `*: all` | none |
| L2 | WATCH | `*: warn`, `family:web: all` | none |
| L3 | SECURITY | `*: err`, `family:security: all` | `family:jobs` |
| L4 | QUIET | `*: err` | `family:jobs` |

Validation (also for user lenses arriving through `set_pref("lenses", ...)`): codes `L1`-`L9`, unique; built-in
codes cannot be redefined (they can be restored, section 6); names 1-11 characters; keys well formed; family
names among the eight; floors among `FLOORS`; at most 64 keys per lens. `*` is optional and defaults to `all`.

**Resolution**, for an entry with source `s` and family `f`: the floor is `floors["source:s"]`, else
`floors["family:f"]`, else `floors["*"]`, else `all`. Muted if `source:s` or `family:f` is in `mute`.

**Solo** is engine state, not part of a lens: a set of keys (`family:...` or `source:...`). While it is not
empty, entries matching none of its keys are ghosts. Only `solo_clear` or a lens change ends it; folding the
module does not.

### 3. The verdict

`lenses.verdict(entry, lens, solo, trace) -> "show" | "ghost" | "hide"`, applied in this order:

1. Source `alm` (ALM's own messages: bursts, lost links, protocol warnings) is always `show`. *(DESIGN 5.11 is
   revised to match: ALM's entries bypass the lens at every level, not only from warn up.)*
2. Source `desk` never reaches the verdict (desk events are history only, invariant 7).
3. A **traced** entry (section 5) is `show`: trace overrides floors, solo and mute.
4. Muted: `hide`.
5. Solo active and the entry matches no solo key: `ghost`.
6. Level at or above the floor: `show`; below: `ghost`.

Floor `err` passes error; `warn` passes warn and error; `all` passes everything. `debug` is below every floor
except `all`.

### 4. Where it sits in `ingest_entry`

```
history.add                     (unchanged: before everything)
burst.observe                   (unchanged: before sampling, on every entry, whatever the lens)
verdict = lenses.verdict(...)
hide   -> if warn/error: hidden_count += 1 (broadcast lens_hidden at most 1 Hz); return
ghost  -> ghost path (below)
show   -> info rate limit: a refused info/debug entry becomes a ghost (ghost path), not nothing
          banking (away, live pause, playback): warn/error bank as today; info is dropped as today
          the old level filter (until P4), MAX_ACTIVE, _add_stream(..., ghost=False)
ghost path:
          if away, live-paused or playing: drop (nothing new appears on a held or replaying glass)
          ghost token bucket: GHOST_PER_SEC = 4.0, burst 8; refused: drop
          MAX_GHOSTS = 20 alive at once; over: drop
          _add_stream(..., ghost=True)
```

- Ghosts never bank, never count as hidden, are never caught (the engine refuses `catch` on a ghost), and do not
  count toward `MAX_ACTIVE`. Their `duration` is the normal one: they cross at the speed of everything else.
- `hidden_count` counts warn and error entries a lens **muted** (not ghosted: a ghost is still visible as shape).
  It resets to 0 when the lens changes. It is engine state, in the snapshot and in `lens` events.
- The burst detector keeps seeing every entry, so a muted family can still produce an `alm` burst alert, which
  always shows (rule 1).

### 5. Trace

- `engine.trace: tuple[str, str] | None` = (field, value). Fields allowed: `ip`, `user`, `path`.
- Action `trace{field, value}` sets it (value: a string, 1-200 characters, from a caught entry's fields in
  practice; the engine does not require that); `trace_clear` clears it. Event `trace{field, value}` or
  `trace{field: null}`. Snapshot `trace`.
- An entry is traced when `str(entry.fields.get(field)) == value`. Traced entries are `show` (rule 3), skip the
  info rate limit (they are what was asked for), still respect banking and `MAX_ACTIVE`, and spawn with
  `traced: true`. Streams already on the glass are re-marked when a trace starts or ends (`lens_applied`).
- **Replay its 24 h**: action `playback{window: "24h", trace: true}` starts a timeline over rows whose
  `fields` hold the traced value (section 7, `History.rows(..., trace=...)`), with `kind = "trace"` in the
  `playback` event. The digest still applies.

### 6. Lens actions and events

| Action | Effect |
|---|---|
| `set_lens{code}` | Activate a lens; clears solo; resets `hidden_count`; applies to the glass (below); replans a playback |
| `set_floor{key, floor}` | Change the active lens's floor for one key. On a built-in lens this first copies it to the next free user code (`L5`...) named `<NAME>*` and activates the copy, so built-ins never drift |
| `set_mute{key, on}` | Same copy-on-write rule for built-ins |
| `solo{key, on}`, `solo_clear` | Change the solo set |
| `lens_save{code, name}` | Save the active floors and mutes under a user code |
| `lens_delete{code}` | Delete a user lens (refused for built-ins; the active one falls back to L1) |
| `lens_restore{code}` | Put a built-in back to its shipped definition |

Every change persists through the `lenses` and `lens` preferences and broadcasts:

- `lens{code, name, floors, mute, solo, hidden}` (the whole active state; also in the snapshot as `lens`);
- `lens_applied{ghost: [ids], unghost: [ids], dismiss: [ids], traced: [ids], untraced: [ids]}` for streams already
  on the glass, computed by the engine: newly ghosted streams turn to ghosts in one step, ghosts whose entries
  now pass become readable, newly hidden streams take the normal dismiss fade (0.6 s, `dismiss` semantics), and
  trace marks change. Caught streams are never ghosted or dismissed by a lens change (a person is reading it).

`set_filter{level}` keeps its current meaning until P4 (next section).

### 7. History rows read back whole

- `Row` becomes a `NamedTuple`: `t, level, source, message, feed, family, kind, fields` (fields decoded to a
  read-only mapping). Positional access to the first four keeps working, so the digest code is unchanged where
  it indexes; the one unpacking site (`_playback_tick`) is updated, and `add_many` accepts 4- or 8-tuples.
- `History.rows(t0, t1, *, levels=None, trace=None, limit=None) -> list[Row]` replaces `between` (kept as an alias
  for one phase). `levels` filters in SQL (`flagged_only` becomes `levels=("warn", "error")`). `trace=("ip", v)`
  filters with SQLite JSON1: `json_extract(fields, '$.ip') = ?` (JSON1 ships with Python's sqlite3; a test checks
  it is there). A 24 h trace query over 7,000 rows a day is instant; over a 5M-row store it scans (seconds), which
  is acceptable for an explicit action and is noted in the action's docstring.
- Replayed streams get their entry's `kind`, `family` and `fields`, so a caught replay is explained by its rule
  and P4 can draw its glyph.

### 8. The digest by family, and the lens in playback

- `select_bucket` shares each pool **fairly across families first, then across sources within a family**: a new
  `_fair_by_family(rows, n, rot)` gives each family a round-robin turn (start rotated per bucket), and each
  family spends its turn through today's `_fair` over its own sources. With five sources in one family and one
  in another, the lone source no longer gets a sixth of the budget but half.
- Everything else in DESIGN 5.6 holds: errors never dropped, the priority/general split, noisy demotion, one
  bucket in four leads with noise.
- `Playback(rows, ..., lens=None, solo=None)`: rows whose verdict is not `show` are left out of the plan before
  bucketing (ghosts and muted entries spend no budget). Trace rule 3 applies (a traced row is `show`).
  `alm` rows always pass.
- `skipped_by`: the playback counts, per source, entries the clock passed that were not shown (not planned,
  muted by the lens, or no room). `playback_stats` gains `skipped_by` (the top three, `[[source, n], ...]`), which
  P8's counter shows (DESIGN 5.12).
- **Replan.** When the lens or solo changes during a playback, the engine calls
  `Playback.replan(rows_from_head, lens, solo, now)`: the plan from the current virtual time to `v_end` is rebuilt
  from rows re-read with `History.rows(v_head, v_end)`, keeping `real_start`, `rate`, `shown` and the counters, so
  the clock does not jump and nothing already shown repeats. A paused playback replans and stays paused.

### 9. The old level filter

`level_filter` and `set_filter` stay as they are (exact level, applied after the verdict on `show` entries only)
until P4 removes the chips. P4 then turns `set_filter` into a compatibility alias: `all` -> L1, `warn` -> L2,
`error` -> L4, `info`/`debug` -> L1, and removes `level_filter` and the `filter` event. The TUI keys `1`-`4` follow
the alias in P4.

### 10. Page and TUI in this phase

- **Page** (`web/index.html`, minimal, no new controls): a stream spawned with `ghost: true` gets class `ghost`
  (DESIGN 4.10: exempt, marked; CSS from the mockup: about 15% opacity, slight blur, head and source hidden,
  `pointer-events: none`, lane held for 40% of the usual time); `traced: true` gets class `traced` (cream underline,
  the matching value glowing; the others are desaturated, not dimmed); `lens_applied` updates classes on streams
  already present and dismisses the listed ones. `lens`, `prefs` and `trace` events are stored for P4 and
  otherwise ignored.
- **TUI**: ghosts are not drawn (a terminal cannot draw a faint shape well; density there is the readable rain);
  traced streams get a cream marker before the head; `lens_applied` dismissals are honoured.

### 11. Protocol summary (ARCHITECTURE 6 is updated from this)

New actions: `set_pref{key, value}`, `set_lens{code}`, `set_floor{key, floor}`, `set_mute{key, on}`,
`solo{key, on}`, `solo_clear`, `lens_save{code, name}`, `lens_delete{code}`, `lens_restore{code}`,
`trace{field, value}`, `trace_clear`; `playback` gains `trace: true`.

New events: `prefs{prefs}`, `lens{code, name, floors, mute, solo, hidden}`, `lens_hidden{count}`,
`lens_applied{...}`, `trace{field, value}`. `spawn` gains `ghost`, `traced`, `family`, `kind`.
`playback_stats` gains `skipped_by`. Snapshot gains `prefs`, `lens`, `trace`; streams in it carry the new fields.

## Compatibility

| Thing | Must still work |
|---|---|
| A screen with no saved preferences | defaults: G1, DIM 1, L1 (everything shows, exactly today's live view) |
| Header chips, TUI keys 1-4 | unchanged until P4 |
| Existing playback tests | semantics unchanged except fairness: tests that assert per-source shares are rewritten to the family-then-source rule, each change named in the commit |
| `History.between` callers | alias for one phase; all in-tree callers move to `rows` |
| Old collectors (no family on their lines) | families guessed from the source (P2b), so lenses still group them |
| Demo (`--demo`) | runs with L1; the README media are unaffected until P4 |

## Steps

1. `Row` as a NamedTuple, `History.rows` with levels and trace, JSON1 check; `_playback_tick` and replays carry
   kind, family and fields; `lookup_kind` now explains replays. Tests green.
2. `alm/prefs.py`, the `prefs` table, `set_pref`, snapshot and event, `tools/prefs_doc.py`, `docs/prefs.md`, test.
3. `alm/lenses.py`: `Lens`, built-ins, validation, resolution, `verdict`, with a table-driven test of every rule
   and every built-in.
4. The verdict in `ingest_entry`, the ghost path and buckets, `hidden_count`, rate-limited info to ghosts,
   `catch` refused on ghosts, spawn fields. Engine tests with the fake clock.
5. Lens actions (copy-on-write for built-ins, save, delete, restore), solo, `lens` and `lens_applied` events,
   web dispatch.
6. Trace: state, actions, events, traced spawns, re-marking, `playback{trace}` with `History.rows(trace=)`.
7. Digest: `_fair_by_family`, lens-filtered planning, `skipped_by`, `replan`. Rewrite the fairness tests that
   assumed sources; add family tests; check against a scratch copy of a real day (ARCHITECTURE 18, "Tune the
   digest") and record the per-family shares of a 24 h digest before and after in the commit.
8. Page and TUI minimal rendering (section 10); Playwright: a ghost is unclickable and exempt from the
   legibility audit, a traced stream is marked, a lens change ghosts and dismisses what is on the glass.
9. Docs: ARCHITECTURE 4 (pipeline), 6 (protocol), 9 (rows, digest), 12, 13; DESIGN 5.11 (the `alm` rule);
   `docs/prefs.md`. Spec marked built with an as-built section. Deploy: no collector change in this phase;
   restart the screen.

## Acceptance

- `tests/test_lenses.py`: every verdict rule in order, every built-in lens over a grid of (family, source, level),
  resolution precedence, validation errors, copy-on-write, restore.
- `tests/test_engine.py` additions (fake clock): ghost bucket and cap, rate-limited info becoming ghosts, ghosts
  never bank or count, `hidden_count` and its reset, `catch` refused on a ghost, `alm` always shows, trace
  overrides mute, `lens_applied` lists exactly the right ids and never touches a caught stream.
- `tests/test_playback.py`: family-first fairness, lens filtering before bucketing, `skipped_by`, replan keeps
  the clock and never repeats an entry, a paused playback replans and stays paused, trace playback.
- `tests/test_prefs.py`: defaults, validation, persistence across engine restarts, `docs/prefs.md` in sync.
- Browser tier as in step 8. Full suite green with `ALM_MEDIA_DENY` set.
- By eye on the live screen: L1 looks exactly like today; L4 turns the glass into ghosts plus the few errors and
  still reads as busy when the server is busy.

## Risks

- **Ghost load on the Chromebook**: at most 20 extra DOM elements animating; measured in step 8 with the
  browser's performance panel on the device (target: no dropped frames at 30 readable plus 20 ghosts). The
  constants are in one place if it is too much.
- **Fairness regressions** in the digest: guarded by the before-and-after per-family shares on a real day.
- **Copy-on-write surprises** (a floor change on L3 activating `L5 SECURITY*`): the `lens` event names the new
  code, and P4 shows it on the key.
- **JSON1 missing** in some Python build: the test fails loudly; the fallback is a Python-side filter over rows
  (slower, same result), implemented behind the same method.

## Decided (were open)

1. Ghost budget 4 per second, burst 8, at most 20 alive; ghosts hold a lane for 40% of the usual time.
2. A lens change dismisses newly muted streams with the normal 0.6 s fade; ghosting is a one-step change.
3. ALM's own entries bypass the lens at every level (DESIGN 5.11 updated).
4. Trace overrides mute; the person asked for that thing explicitly.

## As built (differences from the text above, and why)

1. **Step order.** Lenses (step 3) landed before preferences (step 2): the `lenses` preference validates through
   `alm/lenses.py`, so the table could not be written first without a stub.
2. **Built-ins held from an older release.** "Built-in codes cannot be redefined (they can be restored)" is
   implemented as: a built-in in `set_pref("lenses", ...)` must match either its shipped definition or the one the
   screen already holds. A screen that stored L2 under an older release keeps that L2 until `lens_restore{code}`;
   built-ins left out of the value are added back. That is what gives `lens_restore` a job, since copy-on-write
   means a built-in never changes in normal use.
3. **Edits keep solo and the hidden count.** `set_floor`, `set_mute` and the copy-on-write they may trigger are
   edits of the lens in hand, not a lens change: solo and `hidden_count` survive them. Only `set_lens` (and
   `set_pref("lens")`, which is the same call) clears solo and resets the count. `set_floor{key, floor: null}`
   removes an override, which P4's override lamps need.
4. **`lens_save` activates** the saved lens: what the glass shows is then what the key says.
5. **ALM's own entries are never rate-limited into ghosts.** Rule 1 says `alm` cannot be ghosted; the info rate
   limit would otherwise have turned a third `lost myserver` info into a ghost. `desk` rows always pass too: they
   reach the verdict only in playback, where they are ALM's record of the screen (DESIGN 5.7).
6. **Copy names** are the built-in's name cut to fit, plus `*` (`SECURITY*`). With L5-L9 all taken, an edit of a
   built-in is refused.
7. **`lens_applied` is sent only when a list is non-empty**, and also after solo and trace changes. Ghosting what is
   already on the glass is not capped by `MAX_GHOSTS` (the cap applies to new ghosts): a lens change must act on
   everything at once.
8. **The digest.** No existing fairness test needed rewriting (each of their sources sat alone in its family, or all
   shared one). On a scratch copy of the reference screen's real day the per-family shares barely moved (security
   69.5% to 68.1%, jobs 13.7% to 14.7%, app 4.6% to 5.3%; full table in e8c580f), because fairness acts within
   each one-second bucket of cap 2 and security has rows in almost every bucket while the others are sparse; its
   153 errors are never dropped. A whole-window family quota would move it further; that is a tuning question for
   P8, which shows the shares on the tape.
9. **Noise is judged once**, over the rows the lens shows at the start; a replan keeps that set.
10. **`skipped` is counted per row** as the clock passes it (no longer derived from two indices), so a replan keeps
    it exact; `skipped_by` sums to it.
11. **A trace playback stays on its value** (`trace_query`) if the trace is cleared mid-playback; a replan re-reads
    the same rows.
12. **Plain JSON lines may carry `fields` and `family`** (`alm/feeds/plain.py`): needed so the browser tier can
    drive a traced stream through the real server, and useful for a local app that logs JSON.
13. **The page fades a dismissed stream from its own opacity**, so a muted ghost never flashes bright before it
    goes.
14. **By eye on the live screen** (L1 looks like today; L4 reads as busy when the server is busy) and the ghost load
    on the Chromebook (30 readable plus 20 ghosts, performance panel) are not verified here: they need the device
    and a person, and the page has no lens control until P4 (set one with `set_lens` over the WebSocket to try).

