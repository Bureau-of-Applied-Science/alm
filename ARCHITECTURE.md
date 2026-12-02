# ALM architecture map

Read this first. It explains how the system is put together, where each responsibility lives, and which rules must not be broken. `DESIGN.md` is the product spec (why it looks and behaves this way), `docs/OPERATIONS.md` is how to run and debug the live install, `docs/TODO.md` is what is left.

Contents: 1 What it is | 2 Runtime topology | 3 Module map | 4 The entry pipeline | 5 Stream lifecycle | 6 Engine events and client actions | 7 Time model | 8 Presence | 9 History and timeline playback | 10 Ingestion | 11 Burst detector | 12 Web client | 13 Terminal client | 14 Chrome extension | 15 Desk events | 16 Tests | 17 Invariants | 18 Recipes | 19 Hard-won lessons

---

## 1. What it is

ALM is an ambient log monitor. Log entries ("infodrops", "streams") drift right to left across a screen like digital rain. They are meant for peripheral vision: you see that a lot is happening, or that it is quiet, without reading. Any entry can be caught (frozen and opened) to read in full.

It is made by the Bureau of Applied Science. The reference setup runs it on a Chromebook as a screensaver that shows what an Ubuntu server `myserver` is logging (sshd probes, firewall blocks, fail2ban bans, Caddy requests). It also works on any Linux box reading local files or the local journal.

Shape of the code: **one headless engine owns all state; every UI is a thin client.** Python only on the server side, plain HTML/JS in the browser, no build step anywhere.

## 2. Runtime topology

```
 myserver (Ubuntu server, the thing being watched)
   journald  /var/log/fail2ban.log  /var/log/caddy/access.log
        |
        |  ssh -T (BatchMode, key auth): `journalctl -f -o json`, `tail -F`, `sudo -n tail -F`
        v
 Chromebook, Crostini container (Debian 12)   <- systemd user service `alm`
 +----------------------------------------------------------------------------+
 |  main.py -> alm/main.py                                                    |
 |    alm/follow.py ---> RainEngine.ingest() --+--> History (SQLite, 7 days)  |
 |    (followers,        (alm/engine.py)       |                              |
 |     parsers,                |               +--> BurstDetector            |
 |     backfill)               | pub/sub events                               |
 |                             +--> alm/web.py   (FastAPI: /, /ws, /api/state)|
 |                             +--> alm/tui.py   (Textual, only without       |
 |                                                --web-only)                 |
 +-----------------------------|----------------------------------------------+
                               | ws://localhost:8000/ws  (Crostini forwards the port to ChromeOS)
                               v
 ChromeOS Chrome
   web/index.html   normal tab, or  ?screensaver=1  fullscreen window
   extension/       MV3: on chrome.idle opens the fullscreen window + keep-awake
```

Key facts:
- The engine runs where the screen is (Crostini), not on myserver. Nothing is installed on myserver; it is read over ssh.
- The engine is the only process with state. A browser tab, the TUI and the extension never talk to each other, only to the engine (the extension only talks to the page and to Chrome).
- Default bind is `127.0.0.1`. `--token` (or `ALM_TOKEN`) is required on non-loopback binds (a warning is printed otherwise).
- Python changes need a service restart. `web/` is read from disk on every request (`Cache-Control: no-cache`), so page changes are live on reload. Extension changes need a reload at `chrome://extensions`.

## 3. Module map

| File | Lines | Responsibility |
|---|---|---|
| `alm/engine.py` | ~550 | `Stream` dataclass and `RainEngine`: the sole state authority. Ingest gating, lifecycle (catch/release/dismiss/exit), presence/away, pub/sub, playback orchestration, desk events, snapshot, plus the mock data generator. |
| `alm/tape.py` | ~200 | The tape's data (P8): `query` (tracks per family per slice from the rollups or the entries, gaps, the traced value's density), served by `History.tape`; `marks` (every mark in the record: merged by clock bucket, links paired with their returns, rare errors, capped; P8d), served by `History.marks`. |
| `alm/playback.py` | ~300 | Pure timeline logic (no asyncio, takes the clock as an argument): windows, durations, the digest planner (`select_bucket`, fair by family then source), lens-filtered planning, `Playback` (with `replan` and `skipped_by`), label helpers. |
| `alm/history.py` | ~200 | `History`: SQLite store, buffered writes, unique index, retention; `Row` (read back whole: feed, family, kind, fields) and `rows(t0, t1, levels=, trace=, limit=)`; the `prefs` and `cursors` tables. |
| `alm/lenses.py` | ~170 | Lenses (DESIGN 5.11): `Lens`, the built-ins L1-L4, validation, resolution (source, family, `*`), `verdict(entry, lens, solo, trace)` -> show, ghost or hide. Pure logic, stdlib only. |
| `alm/prefs.py` | ~130 | Screen preferences: one table (`PREFS`) that validation, storage, the protocol and `docs/prefs.md` (`tools/prefs_doc.py`) all read. |
| `alm/burst.py` | ~55 | `BurstDetector`: N suspicious events from one public IP in a window become one synthetic alert. |
| `alm/explain.py` | ~100 | Entry signatures (source plus message with addresses, numbers, users and paths replaced by placeholders), `lookup`, `fill`. What an entry is and why it is there. |
| `alm/entry.py` | ~90 | `Entry` (level, source, message, t, feed, fields, quiet) and `Context` (what a transport knows: host, path, host UTC offset). The one shape of an entry everywhere. Field helpers (`facts`, `first_ip`, JSON in and out). |
| `alm/feed.py` | ~90 | The `Feed` contract and registry: discovers `alm/feeds/*.py`, `get(name)`, `file_feeds()` (the PARSER choices), `route(generic)` for journal records. |
| `alm/feeds/` | | One module per source, each exposing `FEED` with a docstring saying what is surprising about it: `journal` (generic records, the fallback), `sshd`, `ufw`, `caddy` (access sentences, the asset fold, the service log), `fail2ban`, `plain`. See section 10. |
| `alm/follow.py` | ~230 | Transports: `tail_file`, `parse_journal` (decode, route, parse), `follow_command` (subprocess follower with backoff, cursor sync, child reaping), ssh and journal helpers, `host_tz_offset`, `tail_ssh_file`. No parsing of its own. |
| `alm/sync.py` | ~100 | The collector client: `parse_collector`, `CollectorWatch` (liveness, the hello line and its feed catalogue, protocol check), `tail_collector`, `COLLECTOR_CMD`. |
| `alm/pattern.py` | ~400 | Pattern feeds (TOML, no code): `validate` (every problem with a fix), `fill` (only `{name}`), `lint_pattern`, `compile_spec` (JSON with a revision), `Runner`, `feed_from_spec`, `slow_rules`. |
| `alm/cli.py`, `alm/__main__.py` | ~300 | The `alm` command (`python -m alm` in a checkout): `alm feed list/sample/check/compile/new/try`. Roles arrive in P5. |
| `alm/sanitize.py` | ~150 | Keeping real addresses and names out: `leaks`, `denied` (media and feed checks) and `Sanitizer` (rewrites real samples consistently). |
| `feeds/` | | Pattern feeds shipped with ALM, one `<name>.toml` plus `<name>.sample.log` each (`postfix` is the worked example). Personal ones live in `~/.config/alm/feeds/`. Guide: `docs/adding-a-feed.md`. |
| `alm/web.py` | ~105 | `create_app(engine, token)`: FastAPI. `GET /`, `GET /api/state`, `WS /ws`. Translates JSON actions into engine calls, forwards every engine event to the socket. |
| `alm/dispatch.py` | ~100 | `handle(engine, msg, owner)`: every client action in one place, returning a reply for the asking client (only `explain`). `tape_reply` and `marks_reply` answer the two blocking tape requests. Used by `alm/web.py` (tape in a worker thread) and by the browser demo's `web-demo/bridge.py`, so a new action reaches both. |
| `web-demo/`, `tools/build_pages.py` | | The static GitHub Pages demo (P10): `build_pages.py` assembles `pages/` (the page, the zipped `alm/` package, a vendored Pyodide, `bridge.py`, `worker.js`, `demo-socket.js`). The real engine runs in a Web Worker; `DemoSocket` stands in for the WebSocket when `window.ALM_DEMO` is set. The loading card (TL-1 clock grammar with four stage lamps, leaving with the clock's `clockGlitch`; P10b) and the "Demo: invented data" mark are injected by the build, never in `web/`. |
| `alm/tui.py` | ~350 | Textual terminal client (`LogRainApp`, `RainView`, `DetailScreen`). |
| `alm/main.py` | ~140 | CLI flags (`cli()`); wires sources, engine, web server and TUI into one asyncio loop. |
| `alm/collector.py` | ~250 | The collector that runs on the watched host (section 10). |
| `alm/__init__.py` | | Docstring only. It must import nothing: the collector ships the package to servers with only the standard library. |
| `main.py`, `alm_collector.py` | | Entry-point shims kept at their old paths: the service unit runs `main.py`, and screens run `~/alm-collector/alm_collector.py stream` over ssh, so that path is part of the protocol. |
| `web/` | | The browser client, files without a build step (P4): `index.html` (markup only), `css/` (`tokens.css`, `base.css`, `module.css`, `clock.css`, `inspect.css`, `glass/g1-g4.css`), `js/` (ES modules: `state`, `rain`, `module`, `lens`, `clock`, `inspect`, `screensaver`, `socket`, `main`), `img/` (the Bureau mark), `fonts/` (Space Grotesk, JetBrains Mono, OFL). Section 12. |
| `extension/` | | Chrome MV3 extension: `manifest.json`, `background.js` (service worker), `options.html` + `options.js`. |
| `install.sh`, `deploy/`, `tools/doctor.py` | | first-run experience: `install.sh` (venv, `--service`, `--check`, `--uninstall`), `deploy/alm.service` and `alm-collector.service` (unit templates rendered by the installers), `alm.env.example`, `install-collector.sh`; `doctor.py` read-only diagnostics. |
| `alm/demo.py` | | Invented data for `main.py --demo` and the README media: `seed()` writes a day of history (baseline plus three incidents) into an in-memory `History`, `feed()` drips live entries. Documentation-range addresses only, seeded RNG, entry shapes identical to the real parsers, every signature covered by the shipped explanations (tested). |
| `tools/screenshots.py` | | Regenerates `docs/img/` (stills and GIFs) by driving `--demo` with headless Chromium. Sanitizes the page text before every capture (IPs outside RFC 5737/3849, denylisted words). See README "Regenerating the media". |
| `tools/fake_log.py` | | Writes a slowly evolving fake log for demos (`--tail`). |
| `tools/legibility.py` | | Contrast and size audit of every visible text element on a page (DESIGN 4.10); `--state` per query string. `tests/test_legibility.py` runs it on every state of the page (P4). |
| `tools/explain.py` | ~75 | `todo` / `check` / `import` / `export` for the explanation catalogue (section 12). |
| `knowledge/explanations.json` | | The committed copy of the explanations stored in `history.db` (public ones; about 240 kinds at 2026-11-29). |
| `tests/` | | pytest suite (see section 16). |
| `DESIGN.md` | | Product spec. |

All modules live in the `alm` package (moved 2026-11-27, `docs/spec/P1-package.md`; follow a file's older history with `git log --follow --find-copies-harder -- alm/collector.py`). Imports are absolute (`from alm.history import History`).

Dependency direction (no cycles): `main` -> `web`, `tui`, `tail`, `engine`, `history`; `engine` -> `burst`, `history`, `playback`, `lenses`, `prefs`; `playback` and `prefs` -> `lenses`; `playback` -> `history` (for the `Row` type); `follow` -> `feed`, `feeds/*`, `entry`, and `engine` by type only (it calls `engine.ingest_entry` / `engine.record_entry`); `sync` -> `follow`; `feeds/*` -> `feed`, `entry`; `collector` -> `follow`, `feed`, `history`, `burst`, `entry` and nothing that needs a third-party package (tested in `test_package.py`). The engine imports nothing from the UI or ingestion layers.

## 4. The entry pipeline

Every real log line follows one path. The **order of the gates matters** and is deliberate.

```
source line
  -> feed (alm/feeds/)           -> Entry(level, source, message, t, feed, fields, family, probe, kind, quiet)
  -> engine.ingest_entry():
       1. history.add()          ALWAYS first. Playback needs the evidence even for entries never shown.
       2. burst.observe()        BEFORE the lens and sampling, so neither can hide a scan. A hit may call ingest() again with a synthetic "alm" error.
       3. lens verdict           lenses.verdict(entry, lens, solo, trace) -> show | ghost | hide (P3, below).
            hide  -> muted: warn/error count in hidden_count (lens_hidden, at most 1 Hz). Return.
            ghost -> the ghost path. Return.
       4. info/debug rate limit  token bucket, INFO_PER_SEC = 2 (burst up to 4). A refused entry takes the ghost path
                                 instead of vanishing. warn/error, ALM's own entries and traced entries skip this gate.
       5. banking                if away, live-paused or a playback is running: warn/error go to engine.flagged, info is dropped. Return.
       6. MAX_ACTIVE = 30        cap on readable streams (ghosts do not count).
       7. _add_stream()          the ONLY place a Stream is born; broadcasts a `spawn` event.
  ghost path: dropped if away, live-paused or playing; own token bucket (GHOST_PER_SEC = 4, burst 8) and cap
              (MAX_GHOSTS = 20 alive); never banked, never counted as hidden, never caught; _add_stream(ghost=True).
```

The verdict, in order (`alm/lenses.py`): source `alm` (and `desk`, which only arrives through history) shows; a
**traced** entry shows (trace overrides floors, solo and mute); **muted** hides; while **solo** is active,
anything outside it is a ghost; then the **floor** (`err`, `warn`, `all`) resolved by `source:<s>`, else
`family:<f>`, else `*`, else `all`. The active lens comes from the `lens` and `lenses` preferences; solo and trace
are engine state, not saved. Every lens, solo or trace change also acts on the glass (`_apply_to_glass`, event
`lens_applied`): newly ghosted streams turn to ghosts, ghosts that now pass become readable, newly muted ones take
the dismiss fade, trace marks follow; a caught stream is never touched.

Side paths into the same machinery:
- `engine.record()`: history only (no display, no burst). Used by sync (entries older than 60 s on arrival).
- `engine.desk()`: history only, source `desk`. Used for screensaver interaction events (section 15).
- Playback (`_playback_tick`) and away-replay (`replay_flagged`) also go through `_add_stream(..., replay=True)`, carrying the row's or banked entry's kind, family and fields (so a replayed pattern-feed entry is explained by its rule).
- Mock mode (no real source given): `_spawn_loop` generates fake entries, history is disabled. Real sources turn mock off and history on.

Levels are exactly `debug | info | warn | error`. Parsers map everything else onto these.

## 5. Stream lifecycle

A `Stream` is one displayed entry. The server does **not** track position. It stores `spawn_time` (monotonic) and `duration`, and every renderer computes where the stream is from `elapsed = now - spawn_time`. Speed is therefore identical on every client without any position ticks.

```
 spawn --(elapsed >= duration)--> exit
   |  ^
 catch| |release           catch: freezes elapsed (caught_elapsed), records owner + time
   v  |                   release: shifts spawn_time so elapsed resumes where it froze
 caught --dismiss--> dismissing (fade 0.6s, frozen_elapsed) --> exit
```

- `duration = (12.0 + min(len(message), 110) * 0.03) * (1.15 if replay)` seconds. It is the single speed knob for all renderers: speed = (viewport + footprint) / duration.
- Messages longer than the reading window (`WINDOW_W = 44` chars in the TUI, a CSS-based window in the browser) scroll their text inside the window over the first ~94% (TUI) / 90% (web) of the traversal. That is a renderer detail derived from `elapsed`.
- **One stream caught at a time.** `catch()` releases any other caught stream first.
- **Catches have owners.** `catch(id, owner)`: the websocket handler passes `ws<id>`, the TUI passes `"tui"`. When a socket closes, `release_owner(owner)` lets go, so closing a window cannot strand a frozen drop. `CAUGHT_TTL_S = 120` releases a catch nobody touched.
- `_reap` runs every 0.25s: flushes history, prunes hourly, expires stale catches, and removes finished streams while broadcasting `exit`.
- **Lanes are a purely local rendering concept.** Each client assigns its own lane with its own overlap rule (a lane is reusable once its occupant is 72% through). Clients never agree on lanes and need not.

## 6. Engine events and client actions

### Events (engine -> subscribers; the websocket forwards each as JSON)

| `type` | Fields | Meaning |
|---|---|---|
| `snapshot` | `present, flagged_count, flagged_reason, live_paused, playback, streams[], feeds, prefs, lens, trace, links, meters, screen, glass_image` | Sent once on connect. Clients **reset to a clean slate** and rebuild. Streams carry `elapsed`, `caught`, `dismiss_elapsed`, `family`, `kind`, `ghost`, `traced`, `fields`. `glass_image` is added by `alm/web.py` (whether the screen has a G4 picture). |
| `spawn` | `id, level, source, message, ts, duration, replay, family, kind, ghost, traced, fields` | New stream at elapsed 0. A ghost is drawn as shape only and cannot be caught. |
| `catch` / `release` | `id, elapsed` | Freeze / resume. |
| `dismiss` | `id, elapsed` | Start the fade. |
| `exit` | `id` | Remove the stream. |
| `presence` | `present` | Away/at-desk toggled. |
| `flagged_count` | `count, reason?` | Banked warn/error count. `reason` is `away` or `playback`. |
| `playback` | `state` (`start/pause/resume/replan/seek/speed/skip/stop/end/snapshot`), `window_s, v_start, v_end` (aliases `from, to`), `rate, virtual_now, paused, skipped, flagged_only, kind` (`window`, `range`, `landmark`, `trace`, `catchup`, `away`), `speed` (`half`, `1`, `2`, `real`); `skip` adds `skip_from, skip_to` | A timeline anchor. Clients derive the clock from it; the server never ticks the clock. `replan`: the lens changed; `seek`: the head moved; `speed`: the rate changed; `skip`: a fast-forward through quiet. |
| `playback_stats` | `skipped, shown, skipped_by` (top three `[source, n]`) | 1 Hz while a playback runs. |
| `cue` | `in, out` (`out` may be `"now"`), or `in: null` | The cue changed (P8); also the snapshot's `cue`. |
| `tape` | `id, from, to, slice, slices, tracks[{family, data[[n, warn, error]]}], muted, gaps[{from, to}], oldest, now, trace` | The answer to this client's `tape_query` only. A newer query supersedes an older one of the same kind (positive ids: the view; negative: the record strip). |
| `tape_marks` | `id, marks[{key, t, type, detail, n, to?}], trace_marks` (null unless asked), `oldest, now` | The answer to this client's `tape_marks` only. |
| `prefs` | `prefs` (the whole map) | A preference changed (`alm/prefs.py`, `docs/prefs.md`). |
| `lens` | `code, name, floors, mute, builtin, solo, hidden` | The whole active lens state after any lens or solo change (also the snapshot's `lens`). |
| `lens_hidden` | `count` | Muted warn/error since the lens was chosen; at most 1 Hz. |
| `lens_applied` | `ghost, unghost, dismiss, traced, untraced` (stream ids) | A lens, solo or trace change acting on streams already on the glass; `dismiss` takes the normal fade. Sent only when a list is non-empty. |
| `trace` | `field, value` or `field: null` | Trace started or ended (also the snapshot's `trace`). |
| `feeds` | `feeds` (collector link -> list of feeds) | A collector's hello arrived; the same map is in the snapshot as `feeds`. |
| `links` | `links` (label -> `{state: ok|retrying|down, last, version}`) | A followed link changed state (P4). Labels are collector hosts, ssh hosts, or `local`. A collector link with no line for 45 s is `down`. |
| `meters` | `sources` (`[{source, family, rate}]`, rate per minute over the last minute by the entries' own time, every source seen in the last 24 h), `links` | Every 2 s while anyone listens: the module's strip meters and LAST readouts. |

Subscribe with `engine.subscribe()` (returns an `asyncio.Queue`); always `unsubscribe` in a `finally`.

### Client actions (browser -> `/ws`, JSON `{action, ...}`)

`catch{id}` (refused on a ghost), `release{id}`, `explain{id}`, `dismiss{id}`, `toggle_presence`, `live_pause`, `live_resume`, `set_filter{level}` (an alias since P4: `all`, `info`, `debug` -> L1, `warn` -> L2, `error` -> L4), `playback{window: "5m"|"30m"|"1h"|"6h"|"12h"|"24h", trace?: true, speed?}` or `playback{from, to, speed?, trace?}` (P8), `playback_seek{v}`, `playback_speed{speed}`, `cue{in, out}`, `cue_clear`, `landmark_play{t, span}`, `tape_query{id, from, to, slices, trace?}`, `tape_marks{id, trace?}`, `playback_pause`, `playback_resume`, `playback_stop`, `desk{kind: opened|input|dismissed, detail}`.

Since P3: `set_pref{key, value}`; `set_lens{code}` (clears solo, resets hidden); `set_floor{key, floor}` (`floor` null removes an override) and `set_mute{key, on}`, both copy-on-write on a built-in (the copy takes the next free code L5-L9, named `<NAME>*`, and becomes active); `solo{key, on}`, `solo_clear`; `lens_save{code, name}` (a user code; activates it); `lens_delete{code}` (user lenses only; the active one falls back to L1); `lens_restore{code}` (a built-in back to its shipped definition); `trace{field: ip|user|path, value}`, `trace_clear`. Keys are `*`, `family:<one of the eight>` or `source:<name>`.

The engine validates (`set_filter` ignores unknown levels, `desk` rejects unknown kinds and empty detail, every lens and preference action is checked against `alm/lenses.py` and `alm/prefs.py`). Invalid input is refused silently. Never trust the page.

`GET /api/state` returns the same snapshot (token-checked). `WS /ws` closes with code `4401` on a bad token; the token is a `?token=` query parameter, compared with `hmac.compare_digest`.

## 7. Time model

Two clocks, never mixed:
- **Monotonic** (`time.monotonic()`): stream positions, lanes, rate limiting, burst windows, playback pacing. Immune to wall-clock jumps.
- **Wall epoch** (`time.time()` floats): history rows, playback windows, display labels. Sources that supply a real timestamp (journal `__REALTIME_TIMESTAMP`, Caddy `ts`) pass it through; otherwise arrival time is used. `fmt_ts` renders `HH:MM:SS`, with a weekday prefix for entries from another day during playback.

Tests substitute a fake clock only for the `time` name inside `alm.engine` (section 16).

## 8. Presence

`present` (at desk) vs away. While away, only warn/error are banked in `engine.flagged` and the live rain stops spawning. On return (`toggle_presence`):
- With history available: "warn/error since you left" is played back through the timeline machinery (`start_playback(window, flagged_only=True)`, window clamped to 60 s - 24 h).
- Without history (mock): the old `replay_flagged()` paced replay.

Presence is toggled manually (a header button or `a` in the TUI). Detecting it from an SSH attach is an open idea (TODO).

## 9. History and timeline playback

### History (`alm/history.py`)
- SQLite table `entries(t REAL, level, source, message, feed, fields, family, kind)` (`fields` is compact JSON or empty; the last four columns added by additive migrations on open, `history.add_columns`) with a unique index on `(t, source, message)` (so backfill overlapping live ingest does not duplicate). WAL mode.
- Rows are read back whole (P3): `History.rows(t0, t1, levels=, trace=, limit=)` returns `Row` named tuples (`t, level, source, message, feed, family, kind, fields`; the first four positional as before; `fields` a read-only mapping; `family` guessed from the source for rows stored before families existed). `trace=(field, value)` filters with SQLite JSON1 `json_extract` (a test checks JSON1 is there): instant over a day, seconds over a full 5M-row store. `between` is an alias kept for P3 only.
- Table `prefs(key, value JSON)`: the screen's preferences (`alm/prefs.py`), written at once.
- Writes are buffered in memory and flushed by the engine's 0.25s reap loop and before every read. Messages are capped at 4000 chars.
- Retention 7 days (`--keep-days`), pruned hourly, and capped at 5M rows (`--max-rows`, oldest dropped first). Default file `~/.local/share/alm/history.db` (`--db`). `--no-history` disables history and with it the timeline.
- Only real sources are stored, never mock data. Tests use `--no-history` by default so they cannot pollute the real DB.

### Sync (replaces the old start-only backfill)
The engine is a replica of what the watched host already keeps (journald, Caddy and fail2ban files), not a live tap. Each follower stores a **cursor** in the `cursors` table (same flush/transaction as the entries, so a cursor never runs ahead of its data) and resumes from it on every start and every reconnect, so laptop sleep, a service restart or an ssh drop leaves no hole.
- Journal: `journalctl -f -o json --after-cursor=<__CURSOR>`; with no cursor yet, `--since "<--backfill> hours ago"` (default 24, 0 = from now). A cursor the journal rejects (vacuumed) is dropped and the next start begins from the window.
- Files (Caddy, fail2ban): `tail -F -n 20000`, records at or before the stored epoch are dropped. Needs a timestamp per line: Caddy has one; fail2ban's server-local stamp is converted with the host's `date +%z` (`Fail2ban` parser). `plain` files have none and follow from now (`-n 0`). Rotated logs (`.1`, `.gz`) are not read.
- Arrival older than `LIVE_WINDOW_S` (60 s) means sync: `engine.record` (history only, no display, no burst detector, the known gap). Fresh entries are shown as before.
- One shared ssh connection per host (`ControlMaster=auto`, socket in `$XDG_RUNTIME_DIR`): servers commonly rate-limit new ssh logins (ufw LIMIT on 22, `MaxStartups`), and a four-login reconnect storm was observed being refused.

### Playback (`alm/playback.py`, driven by the engine)
A virtual clock sweeps `[now - window, now]` over a fixed real duration: 5m in 30 s, 30m in 60 s, 1h in 90 s, 6h in 150 s, 12h in 180 s, 24h in 240 s (other windows, as in away-return, interpolate; minimum 15 s). Entries appear when the virtual clock reaches their timestamp, so the little clock in the UI is the time the entries "happened".

Playback is a **digest**, not a transcript. At construction the whole plan is computed up front, one bucket per second of playback, per-bucket cap about 2 (`BUDGET_PER_S`):
1. Errors are never dropped.
2. Remaining room: half to *priority* warns (non-noisy), half to the general pool (info and noisy warns); either side takes what the other cannot fill.
3. A message *signature* (`source + first two words`, digits masked) that repeats at least 20 times and more than 2% of the window is **noisy** (scanner probes, cron, firewall blocks). Noisy warns are demoted to the general pool; non-noisy entries go first there, except one bucket in four where noisy ones lead so noise stays represented.
4. Every pool is shared round-robin across **families** first, then across the sources within each family (P3), rotated per bucket, each source contributing an evenly spread sample. A family that cannot use its share leaves it to the others.

**The lens in playback** (P3): only rows the lens shows are candidates (ghosts and muted rows spend no budget; `alm` and `desk` rows always pass; solo and trace apply). One lens applies to timeline, catch-up, away-return and trace playback alike. When the lens, solo or trace changes mid-playback the engine re-reads rows from the playback head and calls `Playback.replan`: the clock, rate, `shown` and counters are kept, nothing already shown repeats, and a paused playback stays paused (event `playback{state: "replan"}`). `playback{window, trace: true}` replays only the traced value's rows (`kind: "trace"`); the playback stays on that value even if the trace ends.

**Ranges, seek, speed, fast-forward** (P8): `play_range(t0, t1, speed, kind)` plays any stretch (cues and
landmarks clamped to the record; `start_playback(window_s)` is a wrapper); speeds `half`, `1`, `2` divide the
DESIGN 8 duration, `real` sweeps at 1:1 with no budget but `MAX_ACTIVE`, only up to 30 minutes. `seek` moves the head
(forward: nothing repeats; backward: replays); `set_speed` rescales from the head. With the `skip_quiet` preference
(default on), when nothing is due for 2 s of playback and 1 s has passed since the last entry appeared, the head
jumps to 0.75 s before the next entry or to the end (`playback{state: skip}`).

**The tape's data** (P8, `alm/tape.py`): tables `rollup(minute, ...)` and `rollup10(m10, ...)` count entries per
bucket, source, family and level, kept in `History.flush` from only the rows really inserted (a re-synced duplicate
never counts twice), trimmed with pruning, built once for an older store (about 8 s for 5M rows). A query uses the
entries under two hours of span, the minute rollup up to two days, the ten-minute one beyond (a week of a 5M-row
store in about 0.1 s). Marks (`tape_marks`, independent of any view) come from ALM's own entries and desk events, which carry kinds since P8
(`alm:burst`, `alm:lost`, `alm:back`, `alm:gap`, `alm:stale`, `alm:fresh`, `desk:*`; `alm:back` and `alm:gap` are
recorded only), and from errors rare among the record's newest 20,000; partial indexes keep both reads small (about 80 ms on 5M rows).

The `skipped` count (`+37` on the clock) is entries the clock passed that were not shown (not planned, left out by the lens, or no room); `skipped_by` counts them per source.

During playback: live info is hidden; live warn/error are banked and the UI shows "N live since". On stop or end they replay like an away-return. `pause_playback` / `resume_playback` / `stop_playback` are engine methods; the engine runs `_playback_loop` at 0.25 s (plus a 1 Hz stats event).

## 10. Ingestion (`alm/follow.py` transports, `alm/feeds/` parsers)

| Source | Flag | Mechanism |
|---|---|---|
| Local file | `--tail FILE` (repeatable) | polling tail (`tail_file`), JSON (optionally with `fields` and `family`, P3) or `[HH:MM:SS] LEVEL source message` lines, anything else becomes info |
| Local journal | `--journal` | `journalctl -f -o json --after-cursor=...` via `follow_command` |
| Remote journal + fail2ban | `--ssh HOST` | `ssh HOST journalctl -f ...` and `ssh HOST tail -F /var/log/fail2ban.log` (both resumable) |
| Remote file | `--ssh-file HOST:PATH:PARSER[:sudo]` | `ssh HOST [sudo -n] tail -F PATH`; parsers `caddy`, `fail2ban`, `plain`; paths containing `:` unsupported |

`follow_command` runs a long-lived subprocess, parses each stdout line, and restarts it with exponential backoff (2 s doubling to 60 s; reset after 30 s healthy). The first loss per outage is announced as a `warn` from source `alm` ("lost X, retrying"). Optional `key`/`cursor_of`/`resume`/`prepare` make it resumable (see Sync). **The child is always reaped in `finally`** (a leak of orphaned `ssh ... tail` processes was a real bug); the systemd unit also uses `KillMode=control-group`.

**Transports and feeds** (since 2026-11-27, `docs/spec/P2a-feed-contract.md`). A transport delivers lines; a feed
turns them into entries. File transports call the feed's line parser with a `Context` (stateful feeds, like Caddy's
fold, get one parser instance per followed file; feeds that `need` the host's UTC offset get it in the context).
The journal transport decodes each record once into a generic entry (`feeds/journal.py`), then `feed.route` hands
it to the first feed whose `match` (on the derived identifier: `SYSLOG_IDENTIFIER`, else `_COMM`) and `claims` fit,
in this order: `ufw` (identifier `kernel` and `[UFW `), `sshd`, `caddy`, then the generic `journal` feed. Every
feed fills `fields` where it can (sshd `ip/user`; ufw `ip/port/proto/action`; caddy `ip/path/status/who/verb`,
or `subject` for its service log; fail2ban `ip/jail/action`), its `family` (one of eight, DESIGN 4.9; the generic
journal feed maps identifiers through a table in `feeds/journal.py`) and `probe` (section 11). `tests/corpus/`
pins what every parser made of every branch before the refactor (`tools/characterize.py`).

**Pattern feeds** (P2b, `alm/pattern.py`, `docs/adding-a-feed.md`): one TOML file per source in `feeds/` or
`~/.config/alm/feeds/`, validated, then compiled to JSON. They register after the Python feeds; a journal
pattern feed is routed at order 50 (after ufw, sshd and caddy, before the generic feed); a file pattern feed is a
PARSER for `--file`/`--ssh-file`. Each rule is a kind (`feed:<name>:<index>`) whose `what`/`why` explain a caught
entry (`explain.lookup_kind`; replays carry their row's kind since P3). Collectors read
`feeds.json` (beside the deployed package, or `ALM_FEEDS_JSON`), compiled and gated by the installer, so they
need neither TOML nor Python 3.11. A broken personal feed is skipped, never fatal (`feed.PROBLEMS`, shown by
`alm feed list`).

Parser behavior worth knowing:
- Journal: `PRIORITY` 0-3 error, 4 warn, 5-6 info, 7 debug; source is `SYSLOG_IDENTIFIER` (or `_COMM`). Kernel lines containing `[UFW ...]` become source `ufw`, text `block TCP 1.2.3.4 -> :5432`, level info. `sshd` info lines matching probing patterns (Failed, Invalid user, authentication failure, bad negotiation, ...) are raised to **warn**.
- fail2ban: `Found` warn, `Ban`/`Restore Ban` error, `Unban` info, source `f2b:<jail>`. Its own timestamp is dropped (server-local time) so arrival time is used.
- Caddy access JSON: 5xx error, 4xx warn, else info, source `caddy`, message is a sentence: `<who> <verb> <path> [(status)] from <ip>`, e.g. `Safari on iPhone viewed / from 1.2.3.4`, `GPTBot loaded /fonts/a.woff2 from ...`, `curl probed /.env (404) from ...`. Who comes from the User-Agent (bot name, tool, or browser on OS); verbs: viewed, loaded (assets), probed (scanner paths, dotfiles), requested (other 4xx), was redirected at, sent POST to. Assets (`loaded`) a visitor fetches within 10 s of viewing a page are folded into that view by `CaddyFold` (stateful, one per followed file): they go to history only (`HistoryOnly` records, `engine.record`), never to the rain. Host is dropped (one site per log today), paths cap at 60 chars.
- Caddy's own service log (certificates, ACME, reverse proxy) arrives via the journal as JSON; `feeds.caddy.caddy_service` turns it into `logger: msg · subject` (the subject, a host or request, comes after ` · ` and is left out of the explanation signature). Lines of 100+ characters are cut at 110 plus 80 for the subject. History rows written before 2026-10-30 were rewritten in place to this form.

### Collector (`alm/collector.py`, run as `alm_collector.py` on the watched host)
The durable record lives on the host, so a screen can be asleep, off or new and still sync everything. Stdlib only (Python 3.10), deployed as the `alm` package beside the `alm_collector.py` entry point (`deploy/install-collector.sh HOST`, a user systemd unit; nothing needs root). Redeploy after changing anything the collector imports (`alm/collector.py`, `alm/tail.py`, `alm/burst.py`).
- `run`: follows the host's journal and log files with the same parsers and `follow_command` (a `Sink` stands in for the engine), stores every entry in SQLite with a sequence number (`entries(seq, t, level, source, message, quiet)`), keeps its own follower cursors, prunes (14 days, 3M rows), and raises **burst alerts** itself as ordinary `alm` error entries, so they exist while nobody watches. `quiet` marks Caddy assets folded into a page view. SIGTERM cancels the followers so their children are reaped.
- `stream --after <storeid>:<seq> --since EPOCH`: what a client runs over ssh. It opens with a hello line, `{"hello": {"v": 2, "store", "feeds": [{name, title, family, kind, rev?}]}}`: the protocol and the feeds this collector runs, kept by the screen as the catalogue (snapshot `feeds`, event `feeds`); a newer protocol gets one `alm` warn; older screens ignore the line. Then one JSON line per entry (`c` cursor, `t`, `l`, `o`, `m`, `q`, and when set `f` feed, `x` fields, `g` family, `k` kind; older screens ignore those), then follows, with `{"hb": ...}` heartbeats every 15 s. A cursor from a different store id (db reset) restarts from `--since`.
- Client (`alm/sync.py`): `main.py --collector HOST` (replaces `--ssh`/`--ssh-file` for that host). `tail_collector` is one resumable `follow_command` (cursor key `collector:HOST`) over the shared ssh connection; the engine sets `local_bursts = False` so alerts are not raised twice. Old entries arrive history-only, fresh ones are shown, folded ones are `HistoryOnly`.
- Failure model: collector down means the client still shows `lost HOST collector, retrying` and resumes by cursor when it returns; the client down means nothing is lost.

## 11. Burst detector (`alm/burst.py`)

Counts entries a feed marked `probe` by their `ip` field (since P2b; it reads no message text): every `ufw` entry at any level, warn/error from `sshd`, `caddy` access lines and fail2ban, and any pattern-feed rule with `probe = true`. `port` (the local port reached, ufw only) makes the "N ports" note. Private, loopback and multicast addresses are ignored (documentation ranges such as 203.0.113.x are non-global too, so burst tests use scanme.nmap.org). IPv6 addresses count (the old IPv4-only regex missed them; the one deliberate corpus change). Entries that did not come through a feed (ALM's own, the demo, tests) get `probe` and fields inferred from source and text by `feed.infer`. Eight hits in 60 s produce one synthetic **error** from source `alm`: `1.2.3.4 hit us 12x in 60s (3 ports, sshd+ufw)`. Cooldown 300 s, re-alerting earlier only if the pace quadruples. It runs inside `ingest` before sampling. Known issue: an sshd probe and the matching fail2ban "found" count twice.

## 12. Web client (`web/`)

Files without a build step (P4, `docs/spec/P4-module-glass.md`): `index.html` is markup only; the style sheets in
`css/` read the tokens in `css/tokens.css`; the scripts are ES modules in `js/` loaded by `<script type="module"
src="js/main.js">`. `alm/web.py` serves `css/`, `js/`, `img/` and `fonts/` read-only, `no-cache`, nothing outside
them, and `/glass-image` (the screen's G4 picture). No request leaves the machine (a test fails on any).

| Module | Does |
|---|---|
| `state.js` | Shared state `S`, the stream map, `send`, `esc`, families and glyphs, hooks between modules. Imports nothing. |
| `rain.js` | Lanes, spawn and animations, catch/release/dismiss, ghosts and traced marks (`lens_applied`), hold easing. |
| `module.js` | CM-1: plate lamps and counter, TRANSPORT, GLASS (body classes, the cut), LINK, folding, keys. |
| `lens.js` | The LENS bank: lens keys, HIDDEN, family and source strips. |
| `clock.js` | TL-1 and the one pause for both modes. |
| `inspect.js` | The inspect view, explanation, TRACE and REPLAY ITS 24H keys. |
| `screensaver.js` | Desk events, exit swipe and Escape, cursor hiding. |
| `socket.js` | Connect, reconnect, the event switch. |

- **Rendering**: each stream is a DOM element animated with the Web Animations API (a linear `translate` over the remaining duration, plus an inner `translateX` to reveal long text). Catch pauses both animations; release plays them; `snapshot` restores `elapsed`. Log text is untrusted and always goes through `esc()` before `innerHTML`. Each stream shows its family's **glyph** in the level colour (DESIGN 4.9; `alm` and `desk` keep the bar), the level word, the source and the message.
- **Lanes**: `floor(height / 44)` lanes (min 4), free-lane choice is random among free ones (local only).
- **Websocket**: auto-reconnect with backoff 0.5 s -> 15 s. Every `snapshot` calls `resetStreams()` first (no duplicates or strands after a reconnect). In every mode an "alm offline, retrying" notice shows while disconnected.
- **CM-1, the control module** (`#cm`, lower right, inboard of the exit-swipe zones, DESIGN 5.10). Folded it is one solid plate: `ALM-1`, the lamps LINK (all links ok; blinks while one retries; ring when one is down or there is none), LIVE, HOLD (blinks while held), AWAY, TRACE, and the counter (banked warn/error, `00` when none, `99+` above 99; its legend says `LIVE SINCE`, `HELD` or `AWAY`; clicking it is the old badge's action, or opens the module when nothing is held). Clicking the plate or `M` unfolds it: the plate extends to full width, then the four banks slide up out of it, bottom bank first (`setOpen` in `module.js`, Web Animations; closing is the reverse; a toggle mid-way starts from where things stand; instant with reduced motion; `aria-expanded` on the plate is the state, the `open` class follows the motion): TRANSPORT (HOLD, LIVE, AWAY, the window keys), LENS (lens keys, `HIDDEN nn`, a strip per family with traffic in 24 h that folds out into its sources: meter, floor dial `ERR WARN ALL`, M, S, an override lamp), GLASS (G1-G4, DIM 1-3), LINK (lamp and `LAST n S` per link, a protocol note, `SCREEN`). It folds after a window or glass is chosen (and, only with `module_autofold` on, after `module_fold_s` without input; both set on the extension's options page), on Escape and on a click outside (a timer, never `:hover`). Keys: `M`, Space, `L`, `G`, `T`, `A`, Escape. Every key is at least 32 px tall.
- **Glass** (DESIGN 4.8): three layers beneath the lanes (`#glassImage` with its smoke, `#glassGrid`, `#glassScan`) driven by custom properties that only the glass files set; `body` carries `g1`-`g4` and `dim1`-`dim3` from the preferences; DIM is `brightness()` on `#app`; a change is a three-frame scanline roll. `body.playing` warms the scanlines during a playback; `body.full-replay` drops the REPLAY badge during a full timeline (`replay_badge` `mixed`).
- **Lenses**: a ghost has class `ghost` (about 15% opacity, slight blur, the glyph kept and the words hidden, `pointer-events: none`, `aria-hidden`, holds its lane for 40% of the usual time; exempt from the legibility audit because it is marked); `traced` wraps the traced value in `<mark>` (cream, glowing) while `body.tracing` desaturates the rest without dimming it. A dismiss fades from the stream's own opacity, so a ghost never flashes.
- **Catch and inspect**: click sends `catch`; the inspect view opens only when the `catch` event comes back for the id it asked for (`pendingCatchId`), so a snapshot never pops it. A solid plate at the upper right: meta row, the message in its level's colour, the explanation, then TRACE keys for the entry's `ip`, `user` and `path` fields, REPLAY ITS 24H while a trace is set, LET GO. Click outside or Escape releases.
- **Nameplate** (`#nameplate`, `data-decorative`): the Bureau of Applied Science mark (`img/bureau-mark.svg`, copied from bureauofapplied.science `logos/logo-2-line.svg`) plus an `ALM-1 AMBIENT LOG MONITOR` legend, beneath the lanes; hidden on G2.
- **Catch-up**: `resume_live` calls `_start_catchup`: if history exists, no playback is running and the pause lasted at least `CATCHUP_MIN_S` (5 s), it builds a `Playback` from `_paused_wall` to now, sets `pb.kind = "catchup"`, clears `flagged` (they are in the replay) and starts it through `_begin_playback` (shared with `start_playback`). In the page, `kind === "catchup"` changes the clock legend to `CATCH-UP`, shows `LIVE IN m:ss` in `#tlMeta`, and ends as `LIVE` instead of `ENDED`.
- **Clock glitch**: when the `tail` expires, `glitchOut()` adds `.glitch` to `#tlClock` (CSS `clockGlitch`, 0.52 s, `steps(1)`), then clears `tail` and hides it after 540 ms; a new playback cancels it; `prefers-reduced-motion` skips it.
- **Live pause**: `pause_live` / `resume_live` (ws `live_pause`, `live_resume`; event `live_pause{paused}`; snapshot `live_paused`). It uses the same stream hold as a timeline pause. `ingest` banks warn/error as it does while away, with `flagged_reason` `paused`; resume starts a catch-up replay (above) or, for a short pause, replays the banked warn/error. `togglePause()` (HOLD and Space) chooses between playback and live pause.
- **Pause holds the streams**: `pause_playback` sets `held_elapsed` on every stream not caught or dismissing (`_hold_streams`), so `elapsed()` stops and `_reap` cannot expire them; `resume_playback` and `stop_playback` shift `spawn_time` back (`_unhold_streams`). The page eases playback rates to 0 over ~0.8 s (`syncHold`) and back over ~0.5 s; the TUI just stops. The clock outlives the playback (`tail`): it stays, frozen, until no `.stream.replay` is left (1.5 s minimum).
- **TP-1 tape** (`tape.js`, `tape.css`, P8): `Y` or TAPE opens it along the bottom, `× CLOSE` in its head closes it (the lanes give up its height,
  the module sits above it without its LINK bank and scrolls if still too tall, TL-1 moves into its counter box). A `<canvas>` draws bars, ticks, hatching and the trace
  line; every word is DOM. View state (zoom, pan, follow) is the viewer's; cue and playback are the engine's. It
  asks `tape_query` for its span (slices = width / 2 px) and for the whole record (the overview strip with the
  draggable frame), again every 20 s at the live edge and every 60 s for the strip; it asks `tape_marks` on opening,
  every 20 s, and on a lens, trace or link change. The rail, the desk ticks and the MARKS reel draw that one list; the
  reel's keys are updated in place and positioned from the view alone, so it moves without a query. Gestures: tap to cue, double-tap
  to play, drag to cue, handles, tap inside a playback or drag the head to seek, marks play, the reel swipes, wheel zooms, the scale
  and the frame pan, the frame's edges resize. Keys (captured while open): Space, `[ ]`, `, .`, `+ -`, arrows, `F`,
  `N`, `G`, `1`-`4`, `L`, Escape.
- **TL-1 clock** (`#tlClock`, lower left, above the lanes on a solid plate like the module, quiet by size and place, never by opacity): plate legend, HH:MM, 60-segment stepped strip `#tlRing`, `-6H`, `+N`, RUN/HOLD/AWAY/END lamps, derived locally from the last `playback` anchor with `performance.now()`; the server only sends anchors.
- **Screensaver mode** (`?screensaver=1`, optional `&ext=<extension id>&token=...`): the same surface as normal mode; the cursor hides after 3 s of calm; streams stay interactive. **Exit** = inward swipe from any edge (24 px zone, 64 px travel, Pointer Events) or Escape (Escape first releases a catch, then folds an open module, then leaves). `leave()` sends the desk `dismissed` event, then after 150 ms tells the extension to close the window, with `window.close()` only as a delayed fallback.
- Query parameters: `screensaver`, `token`, `ext`, `deskquiet` (milliseconds, test override for the 30 s quiet gap).

## 13. Terminal client (`alm/tui.py`)

Textual app. Computes cell positions locally from `elapsed`, same as the browser. Ghosts are not drawn (a terminal cannot draw a faint shape well; here density is the readable rain); a traced stream's head marker is cream; lens dismissals are the engine's fade. Keys: `a` away/present, `1-4` lens L1-L4 (P4; the status line names it), `t` cycle timeline (live, 5m ... 24h, live), `p` pause, `x` back to live, `q` quit. Clicking a stream catches it (owner `"tui"`) and opens `DetailScreen`. The status bar shows the playback clock (via `playback.clock_label`) and "N live since". It is only started when `--web-only` is not given; the live service runs web-only.

## 14. Chrome extension (`extension/`, MV3, v0.4.1)

Purpose: ChromeOS has no API to replace its built-in screensaver, so the extension imitates one.

- **Permissions**: `idle`, `power`, `storage`. `externally_connectable` for `http://127.0.0.1/*` and `http://localhost/*` so the ALM page can message it.
- **Flow**: `chrome.idle.onStateChanged` -> `idle` -> `show()`: open a fullscreen window at `<url>?screensaver=1&ext=<id>[&token=]` and `chrome.power.requestKeepAwake('display')`. It closes on the page's `dismiss` message or on `locked`. **It never closes on `active`** (the user is interacting with the saver; closing on `active` was the original bug). `hide()` also releases keep-awake.
- **State**: `chrome.storage.session` holds `windowId` and `closingId` (MV3 service workers die and restart freely, so nothing important lives in memory). `closingId` lets `windows.onRemoved` tell our close from an external one.
- **Settings** (`chrome.storage.sync`): `url` (default `http://127.0.0.1:8000`), `token`, `timeoutSec` (default 300, minimum 15), `enabled` (default true).
- **On/off**: the toolbar button toggles `enabled`, with a grey `off` badge and tooltip when disabled; turning it off closes a saver that is up. The options page checkbox applies immediately. Use: switch it off while watching something.
- **Idle re-arm rule**: `setDetectionInterval` is only called when the interval actually changed (`armedInterval`), because re-arming can immediately report `idle` and reopen a saver just closed. `storage.onChanged` reacts to the `sync` area only, never to our own log writes.
- **Activity log**: `chrome.storage.local.events` (last 40) records idle states, opens, closes and their reasons (`closed by us: page asked {edge-swipe...}`, `screen locked`, `closed EXTERNALLY`), page breadcrumbs, desk events, on/off. Shown on the options page under "Recent activity". This is the first thing to read when the saver misbehaves.
- **Messages**: page -> extension (`runtime.sendMessage(extId, ...)`): `dismiss{why}`, `note{what, detail}`; both are accepted only from the saver window. Extension pages -> background: `show`, `hide`, `toggle`, `test-idle{state}` (the last doubles as the test hook; `active` is deliberately a no-op there).
- **Auto-lock**: if the screen locks before the idle timeout, `idle` never fires and the saver never shows; the options page shows `chrome.idle.getAutoLockDelay()` with a warning.

## 15. Desk events

While the saver is up the page reports `opened` (first websocket open), `input` (first input after 30 s of quiet; the first 2 s after load are ignored because a new window fires synthetic pointer events), and `dismissed` (with how). The engine stores them with `desk()`: source `desk`, levels info/warn/warn. They are **history only**: they appear in timeline playback and in the extension's activity log, never as live drops, never banked, broadcast or counted by the burst detector. They show that something touched the machine and when, not who, and nothing is recorded while the device sleeps.

## 16. Tests

Three tiers (2026-11-28). `.venv/bin/pytest` runs the **fast tier** (about 360 tests, about 35 s): everything except the browser files and the timing test. `.venv/bin/pytest -m browser` runs the **browser tier** (Playwright and the extension, the slow part); `.venv/bin/pytest -m slow` the **timing** test (a 5M-row store, about 35 s); `.venv/bin/pytest -m ""` runs everything (458 tests, about 9 minutes). The browser files are marked by name in `tests/conftest.py` (`BROWSER_FILES`). Browsers: Playwright Chromium (`playwright install chromium`).

| File | Covers |
|---|---|
| `test_engine.py` | lifecycle with the fake clock, ingest gating, sampling, banking, catch ownership and TTL, desk; the lens in ingest (ghost path, hidden count, alm always shows), lens actions, `lens_applied`, trace; the WebSocket dispatch (TestClient) |
| `test_lenses.py`, `test_prefs.py` | every verdict rule in order, every built-in over a grid, resolution, validation, copy-on-write; preference defaults, validation, persistence, `docs/prefs.md` in sync |
| `test_playback.py` | digest planner, fairness by family then source, noisy demotion, lens-filtered planning, `skipped_by`, replan, clock/labels, engine playback (fake clock), away-return |
| `test_history.py`, `test_burst.py` | store semantics (including the row cap); burst thresholds |
| `test_explain.py` | entry signatures, placeholder fill, lookup, the shipped catalogue is complete |
| `test_package.py` | the package layout: importing `alm.collector` loads no screen dependency and parses as Python 3.10; the deployed entry point answers |
| `test_tail.py` | feeds and transports: every parser (including Caddy access sentences and Caddy's own service log), followers, cursor sync, child reaping |
| `test_corpus.py` | every corpus line becomes exactly what it became before the feed refactor; fields, families, probes; journal routing |
| `test_pattern.py`, `test_cli.py`, `test_sanitize.py` | pattern-feed schema, formatter, pattern safety, registration, explanations; the `alm feed` tools as a contributor runs them (every shipped feed passes `check`); the sanitiser |
| `test_demo.py`, `test_screenshots.py` | demo data (deterministic, documentation addresses only, fully explained); the media pipeline's sanitizer and GIF assembly (the capture itself is run by hand) |
| `test_install.py` | `install.sh` (sandboxed HOME and a fake `systemctl`), the collector installer dry run, doctor parsing, env-driven collector choice |
| `test_collector.py` | collector store/stream/burst, client parse, an end-to-end collector plus client over a real file |
| `test_tui.py` | Textual pilot |
| `test_browser.py` | `Server` fixture (real uvicorn on a free port, `--no-history` by default, optional `db`); caught-on-connect, reconnect, token |
| `test_ui.py`, `test_timeline_ui.py` | Playwright against the real page: screensaver exit swipes (including CDP touch), interactivity, timeline UI, desk events end to end |
| `test_pages.py` | P10: the build's layout and gates (stub Pyodide), the overlay only in the demo page, the seed holds documentation addresses only, `dispatch` replies; `-m browser`: the built page runs the real engine in Chromium (starting state, rain, catch and explain, tape marks, playback) |
| `test_web.py`, `test_links.py` | static serving confined to `web/`'s folders, the G4 picture, the WebSocket; links and meters (fake clock) |
| `test_legibility.py` | DESIGN 4.10 on every state of the page (folded, unfolded, each glass on its worst ground, playback, inspect, offline) and no request leaving the machine |
| `test_tape.py`, `test_tape_ui.py` | P8: landmark kinds, ranges, speeds, seek, cue, the rollups (a property test against GROUP BY), the query, fast-forward; the tape in the page (gestures, go to, the frame, keys, legibility); `-m slow`: a week of a 5M-row store |
| `test_lens_ui.py` | the page draws the lens: a ghost is unclickable and exempt from the legibility audit, a traced stream is marked, a lens change ghosts and dismisses what is on the glass |
| `test_extension.py` | the unpacked extension loaded into real Chromium, driven through its message hook |

Patterns and traps:
- `tests/conftest.py` `clock` fixture is a `Clock` whose `.t` is monotonic time and `.wall()` the fake epoch. It is installed as a **shim for `alm.engine.time` only**. Patching the global `time.monotonic` freezes asyncio.
- Real `chrome.idle` transitions and ChromeOS keep-awake cannot be tested here; they go through `test-idle`. Only the Chromebook can answer the OPERATIONS checklist.
- Headless Playwright keeps stale `Page` objects for closed windows; extension tests ask Chrome (`chrome.windows.getAll`) via `window_count()`.
- Clicking a moving stream times out; pause animations mid-lane first (`pause_mid_lane`).
- The MV3 service worker sometimes starts slowly; `ext_id()` waits up to 30 s and nudges.
- Never let a test write to the real history DB (the `Server` fixture defaults to `--no-history`).

## 17. Invariants (do not erode)

1. The engine is the only owner of state. Clients send actions and render events; they never decide lifecycle.
2. Positions are derived from `elapsed`, never ticked from the server. Events are discrete (spawn, catch, ...), not positional.
3. Every stream is born in `_add_stream`. Every client action goes through the same engine method regardless of caller.
4. History is written before any gating or sampling. The burst detector runs before the lens and the rate limit. A lens never touches the record.
5. `warn` and `error` are never rate-limited and never dropped from banking; errors the lens shows are never dropped from the playback digest. Muted warn/error are counted (`hidden_count`), never silently lost; ALM's own entries cannot be muted or ghosted.
6. Log text is untrusted: escape in the DOM, validate in the engine.
7. Desk events never reach the live view.
8. The extension never closes the saver on `active`, and never re-arms the idle detector without an interval change.
9. A child process started by the engine must be reaped on cancel.
10. Tests never touch the real history DB or the global monotonic clock.

## 18. Recipes

- **Add a log source**: usually a pattern feed, by `docs/adding-a-feed.md` (one TOML file and a sanitised sample; `alm feed check` is the gate). Only when patterns cannot do it, a module in `alm/feeds/` exposing `FEED = Feed(...)` (`alm/feed.py`): `parse_line(line, ctx) -> Entry | None` for file-shaped sources (it then appears as a PARSER for `--file`/`--ssh-file`), or `parse_record(record, generic, ctx)` with a `match` for a journal identifier. Copy the nearest feed, keep its docstring style, fill `fields` with the fixed names, and add corpus lines plus tests.
- **Explanations** (section 12 detail view): `engine.explain(stream)` computes the entry's signature and reads the `explanations` table in `history.db` (never pruned; same file, separate table). The page sends `explain{id}` after a catch and the server answers that socket only with `{type:"explain", found, category, title, what, why}`; the TUI calls `engine.explain` directly. Stored text uses `{ip}`, `{n}`, `{user}`, `{path}`, `{cmd}`... which `fill` replaces from the entry. `found:false` shows "Not catalogued yet". The pass that writes them is `tools/explain.py todo|check|import|export` (`docs/explaining.md`): public records are kept in git at `knowledge/explanations.json`, private ones (`explain.private`) at `~/.config/alm/explanations.json`; both are loaded at start, add-only. `explain.problems` holds the length limits. **Seam for the API-key future:** `explain.lookup` is the one place that sees a miss; generate there and store with `put_explanation(..., by="api")`.
- **Add a websocket action**: handle it in `alm/web.py`'s dispatch, implement it as an engine method (validate input), broadcast an event if other clients need to know, handle the event in `web/index.html` `onMessage` and in `alm/tui.py` if relevant, test both ends.
- **Add an engine event**: broadcast from the engine only; document it in section 6; make `snapshot()` carry any state a late joiner needs.
- **Tune the digest**: constants in `alm/playback.py` (`BUDGET_PER_S`, `NOISY_MIN`, `NOISY_SHARE`, `NOISY_SLOT_EVERY`, `DURATIONS`). Check against real data by playing 24h through a scratch `History` copy (made with sqlite's backup API), not by reasoning; print the per-family shares of `pb._plan` before and after.
- **Add a preference**: one `Pref(...)` line in `alm/prefs.py`, then `.venv/bin/python tools/prefs_doc.py` (a test fails while `docs/prefs.md` is stale). Clients read it from the snapshot and the `prefs` event.
- **Tune the ghosts**: `GHOST_PER_SEC`, `GHOST_BURST`, `MAX_GHOSTS` in `alm/engine.py`; the look is `.stream.ghost` in `web/index.html`.
- **Change speed or feel**: `ENTRY_BASE_DURATION_S` and `ENTRY_LENGTH_COEF_S` in `alm/engine.py`; the rest of DESIGN section 8 lists the calibrated parameters.
- **Ship an extension change**: bump `version` in `manifest.json`, run `tests/test_extension.py`, commit, then reload the extension at `chrome://extensions` (Chrome does not do it for you; the options page title shows the version).
- **Ship an engine change to the live service**: run the tests, commit, `systemctl --user restart alm`, confirm `curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/` returns 200.

## 19. Hard-won lessons

- A frozen "static infodrop" at saver start came from a catch whose owner (a closed window) never released it. Hence catch ownership and the TTL.
- Touch dismissal: the first extension closed on `active`. Fixed by explicit dismissal and by logging why; touches no longer dismiss (user confirmed on the device).
- Closing the window from the page raced the extension's dismiss message; the page now asks the extension first.
- Writing to the activity log re-armed the idle detector, which reopened the saver. Hence sync-only `onChanged` and `armedInterval`.
- sshd probes were about 100% of the 24 h digest until noisy-template demotion and per-source fairness (now sshd about 46%, mostly never-dropped errors).
- A trailing comment on a systemd `Key=value` line is invalid; comments go on their own line.
- `main.py` once shadowed `host` with a loop variable (now `remote`).
- Documentation IP ranges are non-global, so the burst detector ignores them.
- Deploy order matters (2026-11-27): redeploy the collector **before** restarting a screen. A screen restarted first
  reconnected while the package was being swapped and its `stream` ran the old code, so new stream keys (`f`, `x`)
  were missing until the next reconnect. Both orders are safe for the data; only this order gets the new format
  at once.
- Manual commands against a watched host that rate-limits ssh logins should ride the screen's shared connection
  (`ssh -o ControlMaster=no -o ControlPath=$XDG_RUNTIME_DIR/alm-ssh-%C myserver ...`). A burst of fresh logins
  while testing was refused (`Connection refused`) within a minute.
