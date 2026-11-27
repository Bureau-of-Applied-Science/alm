# P3: preferences, lenses with ghosts, trace, digest by family

Status: draft, 2026-11-27. Depends on P2b. Blocks P4. To be completed to "ready" before P3 starts, in
the same format as P1 to P2b.

## Goal

What reaches the glass becomes a choice a person makes per screen, without ever touching the record:
lenses (floors and mutes per family and source), solo, trace by address, and ghosts for what is below the
floor. Screen preferences (glass, lens, dim) become engine-owned state with one self-describing table.
Rate-limited info becomes ghosts instead of vanishing. Playback spends its digest on what passes the lens
and is fair across families first.

Spec: DESIGN 5.11 and 4.9; architecture: PLAN 5 and 6.

## Non-goals

- No new page UI beyond what is needed to test (the module is P4). The existing header filter chips keep
  working through the `set_filter` alias.
- No per-viewer preferences.

## Design summary (to be expanded)

- `alm/prefs.py`: the table `PREFS = {key: Pref(type, default, choices, doc)}`; stored in the screen DB table
  `prefs(key TEXT PRIMARY KEY, value TEXT)`; `snapshot.prefs`; action `set_pref{key, value}`; event
  `prefs{...}`; `docs/prefs.md` generated from the table by a tool, checked by a test.
- `alm/lenses.py`: `Lens(code, name, floors: {family|source|"*": "err"|"warn"|"all"}, mute: set)`;
  built-ins L1 to L4 (DESIGN 5.11); resolution order source, then family, then `*`; source `alm` fixed at
  warn and never muted.
- Verdict per entry in `ingest`, after history and burst, before the rate limit: `show`, `ghost`, `hide`.
  Ghost budget about 4/s; refused info becomes a ghost within that budget.
- Events: `spawn.ghost`, `spawn.traced`, `lens_applied{ghost: [ids], dismiss: [ids]}`, `lens_hidden{count}`,
  `trace{field, value}` and `trace_clear`; actions `set_lens{code}`, `set_floor{key, floor}`,
  `set_mute{key, on}`, `solo{key, on}`, `trace{field, value}`, `trace_clear`.
- Playback: digest over `show` rows, fair by family then source; `Playback.replan(rows_from_head)` on a lens
  change; `playback_stats.skipped_by` (top sources).

## Acceptance (to be expanded)

- Engine tests with the fake clock for every verdict path, the `alm` exception, solo, mute counting, ghost
  budget, rate-limit-to-ghost, replan.
- The TUI renders ghosts as dim text or not at all (decide in the ready spec), never as readable entries.
- Legibility: ghosts are `.ghost` and exempt; traced and untraced streams stay above the floor (DESIGN 4.10:
  emphasis by addition).

## Open questions (decide before "ready")

1. Ghost budget and lane hold time: start at 4/s and 40% of a lane's hold; tune on the device?
2. Does a lens change dismiss muted streams with the 0.6 s fade, or cut them in one step?
