# ALM plan: one glass, many feeds, many screens

Status: proposed 2026-11-25, nothing here is built. This is the architecture direction and the order of work.
The product spec for the new surfaces is in `DESIGN.md` 4.8 (Glass), 5.10 (Control module), 5.11 (Lenses) and
5.12 (Tape and playback) and 5.13 (Annunciator), all marked *proposed*. Windows research is in
`docs/windows-research.md`. When a phase lands, move its facts into `ARCHITECTURE.md` and mark the DESIGN
section built.

## 0. Bottom line

1. **Record and view never mix.** The machine side records everything through small, boring contracts. The
   human side chooses what to see. Nothing a person chooses (lens, glass, presence, pause) changes the record.
2. **A feed is one file.** Adding a log source means one Python module plus a sample file. Tests find it,
   the docs list it, and the explanation pass picks up its kinds.
3. **Collectors and screens are many to many.** A collector keeps the record for any number of screens. A
   screen can watch more than one collector. Each screen has a name bound to its own key.
4. **The interface collapses to the glass and one instrument.** The header, filter pills, presence pill,
   status line and timeline column fold into one control module in the lower right, read by lamps.
5. **One command, one-line installs.** `alm` with roles (`collector`, `screen`), the same on Linux and
   Windows, with the Chrome extension as the screen's control panel.

## 1. Principles

The ethos is *design language built for humans against machine feeds*. Applied:

- **The machine side is exhaustive and plain.** Feeds emit every entry with a stable shape. The collector
  keeps all of it. Contracts are code with docstrings and tests, not prose a contributor must interpret.
- **The human side is selective and calm.** One glass, one instrument, lamps over text, stepped motion over
  eased motion, furniture quieter than data (DESIGN 4.7). Every control has a job and a legend.
- **Scope versus lens.** *Scope* is what a screen may receive. It is set on the collector at enrollment and
  is a security decision. A *lens* is what a screen shows. It is set on the screen and is a matter of
  taste. They are never the same setting.
- **Quiet, never silent.** A lens may hide anything, but the module always counts hidden warn and error
  entries. ALM's own messages (source `alm`: burst alerts, lost links) cannot be hidden.
- **Legible, always.** Quiet comes from size, position, weight and hue, never from contrast. Every piece of
  text meant to be read meets the floor in DESIGN 4.10, measured by `tools/legibility.py`.
- **Every extension point is a file with a sample and a test that discovers it.** Feeds, glasses and
  lenses all follow this. An AI or a new contributor should be able to copy a neighbour and be done.

## 2. Review of the current architecture

What holds and must stay:

- The engine as sole authority, thin renderers, positions derived from `elapsed` (DESIGN 7). This is the
  spine and nothing below touches it.
- History before gating, the burst detector before the rate limit, errors never dropped (ARCHITECTURE 17).
- Cursor sync and the collector keeping the record. With a client-held cursor the collector has no
  per-client state, which is exactly what lets one collector serve many screens.

What strains:

1. **Parsers are tangled with transports.** `tail.py` (520 lines) mixes line parsing, journal routing,
   ssh, cursor sync, collector client and Caddy folding. A contributor adding a source has to read all of
   it. Split: transports are core plumbing, feeds are contributions.
2. **Journal routing is implicit.** `parse_journal` special-cases sshd, kernel UFW lines and Caddy's
   service log inline. These are feeds riding on one transport and should be declared as such.
3. **Entries are bare tuples.** `(level, source, message, ts)` plus a `HistoryOnly` subclass. There is no
   room for the feed name, the host, or structured facts (ip, port, user, path). Lenses, the tape and
   explanations would all have to re-parse message text.
4. **The live filter is a single level.** `set_filter{level}` cannot express "everything, but CRON off and
   ufw only when it warns".
5. **Settings are scattered.** CLI flags, `alm.env`, extension `storage.sync`, URL parameters. No place
   for engine-owned preferences (glass, lens) that every client of a screen should share.
6. **The page is one 780-line file** and will grow by the module, glass, lens and tape. No build step is
   a feature; ES modules served as static files keep that and make each concern readable alone.
7. **The chrome speaks web app, not hardware.** Rounded pills, an active filter filled with info green
   (a chassis control in a data colour, against DESIGN 4.7), a sentence-case status line. The clock module
   already shows the right grammar; the rest has not caught up (TODO E2).
8. **The local history DB is not only a cache.** It also holds desk events and the explanation catalogue.
   A screen's DB must keep those even if the record could be re-synced from the collector.
9. **The full suite takes over ten minutes.** That is a wall for contributors. A fast tier (no browser)
   should run in about a minute and be the default.

## 3. Topology: many to many

```
  collectors (each keeps a record)            screens (each has a name and a cursor per collector)
 +---------------------------+   ssh, forced   +---------------------------------------------+
 | myserver                  |   command, one  | desk (Chromebook)   lens L2, glass G1       |
 |  feeds -> record (SQLite) |---channel per-->| hall (Windows mini PC)  lens L3, glass G3   |
 |  bursts raised once       |   screen        | laptop (Linux)      lens L1, glass G2       |
 |  registry: screens, scope |                 +---------------------------------------------+
 +---------------------------+                           ^
 +---------------------------+                           |  a screen may follow several collectors;
 | web1                      |---------------------------+  sources then carry their host
 +---------------------------+
```

- **Identity is bound on the collector, not claimed by the screen.** Enrollment writes one
  `authorized_keys` line per screen:
  `restrict,command="alm collector stream --screen desk" ssh-ed25519 AAAA... alm:desk`.
  The screen's requested arguments (its cursor) arrive in `SSH_ORIGINAL_COMMAND` and are parsed strictly:
  only `--after` and `--since`, validated. A stolen screen key can read the stream and nothing else.
- **Registry**: the collector records each screen's last connect, cursor and protocol version. `alm
  collector list` shows them; `revoke` removes the key line and the row.
- **Scope**: optional per screen, a list of feeds it may receive (default all). Enforced in `stream`
  before a line is written. A screen in a shared room can be enrolled without auth logs.
- **Handshake**: the first line of a stream is `{"hello": {"v": 2, "store": "...", "screen": "desk",
  "scope": [...]}}`. A screen that sees a newer or older major version shows one `alm` warn telling you
  which side to update.
- **Load**: each screen is one long-lived ssh session. Reconnects use the existing backoff plus random
  jitter so a collector reboot does not bring every screen back in the same second (servers rate-limit
  new logins per source address).
- **Bursts** are raised once, on the collector (already true). Screens never run their own detector when
  following a collector.
- **Desk events** stay on the screen that saw them. They are about that screen.

## 4. The feed contract

### Entry

One shape everywhere: parser output, collector record, stream line, screen history, engine spawn.

```python
@dataclass(frozen=True, slots=True)
class Entry:
    level: str                 # debug | info | warn | error
    source: str                # short display name: sshd, ufw, caddy, f2b:sshd
    message: str               # one line, a plain sentence where possible, capped at 4000
    t: float | None = None     # epoch seconds from the log itself; None means arrival time
    feed: str = ""             # the feed that produced it: "fail2ban"
    host: str = ""             # filled by the collector, never by a parser
    fields: Mapping[str, str | int] = EMPTY   # structured facts: ip, port, user, path, status, jail
    quiet: bool = False        # history only (a folded Caddy asset)
```

`fields` is what lenses, the tape and explanations use instead of re-reading text. The explanation
placeholders (`{ip}`, `{user}`, `{path}`) fill from `fields` first and fall back to today's regexes.
Wire format for the stream gains optional `f` (feed), `h` (host) and `x` (fields). Old clients ignore them.
History gains `feed`, `host` and `fields` (JSON) columns through a one-time migration.

### Feed

```python
# alm/feeds/fail2ban.py
"""fail2ban jails: matches (warn), bans (error), unbans (info) from /var/log/fail2ban.log.

Timestamps are server-local; the file transport converts them with the host's UTC offset (ctx.tz_offset).
"""
from alm.feed import Entry, Feed, Context

def parse(line: str, ctx: Context) -> Entry | None:
    ...

FEED = Feed(
    name="fail2ban",
    title="fail2ban jails",
    transport="file",                     # file | journal | command
    default_path="/var/log/fail2ban.log",
    sources=("f2b:*",),                   # names it emits, for lens keys and docs
    parse=parse,
)
```

Journal feeds declare what they claim instead of a path:

```python
FEED = Feed(name="sshd", title="OpenSSH server", transport="journal",
            match={"SYSLOG_IDENTIFIER": "sshd"}, parse=parse_record)
```

The journal transport reads one stream and hands each record to the first feed whose `match` fits, else
to the generic `journal` feed (priority to level, identifier to source). UFW (kernel lines with `[UFW`)
and Caddy's own service log become two small feeds instead of branches inside `parse_journal`.

Rules a feed must follow, checked by tests:

1. Pure: `parse(line, ctx)` has no I/O and no global state. A feed that must remember (the Caddy fold)
   declares `state=CaddyFold` and gets a fresh instance per followed source.
2. Standard library only. Feeds run on collectors, which install nothing else.
3. A module docstring that says what the source is, where it lives and anything surprising about it.
4. A sample: `alm/feeds/samples/<name>.log` (real-shaped lines, documentation addresses only:
   192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32) and `<name>.expected.jsonl`. The test
   suite parametrizes over every feed and compares. `alm feed test <name> --update` rewrites the
   expectation so the diff is reviewed, not hand-typed.
5. Levels map onto exactly four. Probing that a daemon logs at info may be raised to warn (as sshd does)
   and the docstring says so.

### Discovery and tools

- In-tree feeds are found by scanning `alm/feeds/*.py` for a `FEED`. Third-party packages can register
  through the `alm.feeds` entry-point group later; not needed yet.
- `alm feed list` shows every feed, its transport and sources.
- `alm feed new <name> --from fail2ban` scaffolds a module, sample and expectation from a neighbour.
- `alm feed test <name> [FILE]` runs a feed over a real file and prints entries, level counts and kinds
  with no explanation yet. This is the loop a contributor (or an AI) uses to write a parser.

### Pattern feeds (most contributions)

Most log formats need a few regexes, a level per regex and a sentence. A **pattern feed** is one TOML file
in `feeds/` holding all of it: identity, family, where the lines come from, rules (pattern, level, `say`
template, `probe`, and the explanation `what`/`why`), a fallback, and inline samples with expectations.
The contributor-facing instructions are `docs/adding-a-feed.md`, written before the code as P2's
acceptance test: an AI given only that file and a log sample must produce a passing feed.

- **No code runs.** `say` is filled by a minimal formatter that replaces `{name}` with a captured group and
  nothing else (Python's `str.format` would allow `{ip.__class__}` attribute walks). Patterns are linted
  (no nested quantifiers, no backreferences) and timed on the sample by `alm feed check`. Lines are capped
  at 4000 characters before matching.
- **One rule is one kind.** The explanation lives on the rule, so a new feed arrives already explained and
  `explain.py` stops growing per-source special cases (today it hard-codes Caddy and sudo shapes). The
  signature of a pattern-feed entry is `feed:rule-index`.
- **Two homes.** `feeds/*.toml` in the repo (reviewed, shared) and `~/.config/alm/feeds/*.toml` on a
  collector (personal, no pull request). Same format, same checker.
- **Samples are sanitised by a tool**, `alm feed sample`, built from the media sanitiser in
  `tools/screenshots.py`: a consistent mapping of real addresses to documentation ranges, host names to
  `myserver`, users to `user1..`, plus the contributor's own deny words. People will paste real logs into
  an AI; the tool makes the safe path the easy one.
- Python feeds remain for what patterns cannot do (journal routing, UFW kernel lines, the Caddy fold).

### Scaling to many sources

Today's design quietly assumes about five sources. Where it breaks, and the fix:

| Assumes few sources | Fix |
|---|---|
| Lens built-ins name sources (`sshd`, `ufw`) | Lenses address **families** first, sources as overrides |
| One channel strip per source in the module | Strips per family (at most eight); a family folds out into its sources |
| The burst detector hard-codes `PROBE_SOURCES` | Rules mark `probe = true` and capture `ip`; the detector counts any probe entry |
| The digest is fair across sources, so forty sources each get a sliver | Fair across families first, then across sources within a family |
| A source is recognised only by its small text label | A **family glyph** in the stream head, a shape channel beside the colour channels (DESIGN 4.9) |
| A screen knows only the parsers it has code for | The collector's handshake carries a **feed catalogue** (name, title, family, sources, version), so a screen can name and group feeds it has never seen, including personal ones |
| Explanations are written in a separate pass per signature | Shipped on each rule |

Families are a fixed list of eight, not user-extensible: the glyph vocabulary has to stay small enough to
read peripherally, and a ninth family is always better as `app`.

What does **not** scale and should not try to: readable throughput. The glass shows about two readable
entries a second however many sources exist. More sources means each gets a smaller share of attention;
ghosts, families, lenses and the annunciator are how that share is spent well, not more lanes.

### Collector configuration

Feeds a collector follows move from flags to a file, `~/.config/alm/collector.toml`:

```toml
[collector]
keep_days = 14

[[feed]]
use = "journal"                 # sshd, ufw, caddy-service and the generic journal ride on it

[[feed]]
use = "fail2ban"                # default_path from the feed

[[feed]]
use = "caddy"
path = "/var/log/caddy/access.log"
sudo = false
```

The collector moves to the same uv-installed package as screens (`alm[collector]`, standard library only
at runtime), which also lifts today's Python 3.10 floor so `tomllib` is available (P5). Until then, and for
pattern feeds always, TOML is read and checked where you deploy from and shipped to the collector as JSON
(`docs/spec/P2b-pattern-feeds.md`).

## 5. Configuration: three homes

| Kind | Examples | Lives in | Changed by |
|---|---|---|---|
| Install | collectors to follow, port, token, data dir, screen name | `alm.toml` in the config dir | installer, `alm screen pair`, hand edit |
| Preferences | glass, active lens, lens definitions, dim, module behaviour | the screen's DB, table `prefs` | the module, the extension options page, `alm pref set` |
| Browser | idle timeout, saver on/off, engine URL | extension `storage.sync` | the extension (as today) |

- Preferences are **engine-owned** (DESIGN 7.3): a tab and the screensaver window on one screen always
  agree. They arrive in `snapshot.prefs`; a change is the action `set_pref{key, value}` and the event
  `prefs{...}`. The engine validates against one table in `alm/prefs.py` (key, type, default, choices,
  one-line doc). The page, the TUI, the extension options page and `docs/prefs.md` all read that table, so
  there is one list of settings and it documents itself.
- `alm pref export > desk.json` and `import` let a screen copy another's look and lenses.
- `set_filter{level}` stays as a compatibility alias that selects a built-in lens.

## 6. Lenses (filtering)

Spec: DESIGN 5.11. Architecture:

- A lens is per source a **floor** (`err | warn | all`) and a **mute** flag, plus a `*` default. Solo is
  transient engine state, not part of a saved lens. Example
  `L3 SECURITY = {floors: {"*": "err", "sshd": "all", "ufw": "all", "f2b:*": "all"}, mute: ["CRON"]}`.
- The engine gives every arriving entry one verdict: `show`, `ghost` or `hide`. Placement in `ingest`
  (ARCHITECTURE 4): after history and burst, **before** the info rate limit. Order becomes history, burst,
  lens, rate limit, banking, cap, spawn. Ghosts have their own small budget (about 4/s) and hold a lane
  for less time, so they texture the glass without crowding readable streams.
- **The rate limiter feeds the ghosts.** Info entries the token bucket refuses today simply vanish. They
  become ghosts instead (within the ghost budget), so a flood looks like a flood and 10/s no longer looks
  the same as 1000/s. This fixes a saturation the current design has independent of lenses.
- `spawn` gains `ghost: true`. A lens change emits `lens_applied{ghost: [ids], dismiss: [ids]}` computed by
  the engine, so clients restyle what is already on the glass without deciding anything themselves.
- Playback and catch-up plan their digest over `show` rows; ghosts spend no budget. A lens change during
  playback replans from the playback head (`Playback` gains `replan(rows_from_head)`).
- Muted warn and error increment a counter carried in `snapshot` and a `lens_hidden` event. Source `alm`
  always shows from warn up.
- **Trace** is a transient filter on `fields` (`ip`, later `user`, `path`): `trace{field, value}` and
  `trace_clear`, event `trace`, snapshot field. Matching spawns carry `traced: true`. Without structured
  fields (P2) trace would have to regex messages, so it waits for P2.
- Built-in lenses ship in `alm/lenses.py` and are copied into preferences on first run. Users edit their
  own; built-ins can be restored.

## 7. Glass (background chooser)

Spec: DESIGN 4.8. Architecture:

- A glass is CSS only: a class on `body` and a block of custom properties for the ground, scanlines,
  vignette, nameplate opacity and an optional image. Data colours are never part of a glass.
- Built-ins live in `web/glass/*.css`, one file each, with a header comment giving code, name and intent.
  Adding a glass is adding a file and a line in the preference choices.
- Acceptance test per glass, automated: a mid-lane stream renders at 90% or more of full contrast for
  every level (the DESIGN 4.6 check), and the clock and module stay legible.
- A user image glass stores the image in the config dir (`glass.webp|jpg|png`), served by the engine, always
  beneath a fixed darkening and desaturating layer so the contrast test still holds. Choosing it from the module
  is P4b (`docs/spec/P4b-glass-picture.md`).

## 8. The control module (the collapse)

Spec: DESIGN 5.10. Architecture:

- `web/js/module.js` owns the module. It renders from engine state only (playback, presence, live pause,
  banked count, lens, prefs, link health) and sends actions. No state of its own beyond open or folded.
- Link health becomes engine state: per followed collector, `ok | retrying | down` and lag, from
  `CollectorWatch`. It goes in the snapshot and a `links` event.
- The header and footer go away in every mode. Normal mode and screensaver mode are the same surface; the
  only differences left are cursor hiding and the exit swipe.

## 9. The tape, playback and the annunciator

Spec: DESIGN 5.12, 5.13. Build now so they are not foreclosed:

- `Playback` takes `(start, end)` instead of a window ending now. Windows become a special case.
- `History.density(t0, t1, bucket_s, lens)` returns counts per bucket per level, plus landmarks (burst
  alerts, desk events, link lost and back) and gaps. `GET /api/density`. History needs an index on
  `source` beside the one on `t`.
- The digest records **what** it skipped per source, not only how many (`playback_stats.skipped_by`).
- Older ranges than the screen's retention can be fetched from the collector with `stream --since
  --until` into a scratch store. Later.
- **Baselines live on the collector**, because it sees every entry while screens sleep: per source, a
  rate by hour of week (a small table updated hourly) and, for sources declared periodic in their feed
  (`Feed(expect_every="24h")`), the time of the last arrival. The collector raises `SILENT` as an
  ordinary `alm` entry with a fixed message shape, exactly as it raises bursts.
- **Latching** is engine state on the screen: a short list of conditions (`BURST`, `SILENT`, `LINK`),
  each `new | acked | clear`, in the snapshot and an `ann` event; `ack{id}` records a desk event.

## 10. One command, installs and platforms

- One package, `alm`, one CLI: `alm collector install|enroll|list|revoke|status`, `alm screen
  install|pair|start|stop|status|doctor`, `alm feed list|new|test`, `alm pref get|set|export|import`,
  `alm demo`. Platform differences (systemd user units, Task Scheduler, paths, key permissions) sit
  behind `alm/platform/`.
- Bootstraps are thin: `curl -fsSL <url>/install.sh | sh -s -- screen myserver`, the same with
  `collector` on the server, and `irm <url>/install.ps1 | iex` on Windows. Each installs `uv`, then the
  package, then runs `alm <role> install`.
- Pairing: the screen makes its own key, enrolls it over existing ssh access, or prints one line to paste
  on the collector. Until the first stream arrives the glass shows a pairing card (DESIGN 5.10) instead of
  an empty screen.
- Windows details, the native messaging host, and the spikes only real hardware can answer:
  `docs/windows-research.md`.

## 11. Readable by people and by AI

- `AGENTS.md` (committed, generic): read order, invariants, where to change what, how to run the fast
  tests. `CLAUDE.md` stays private and points to it for everything that is not about one person's hosts.
- Each module opens with a docstring: what it owns, what it must not do, which invariants it touches.
- Contracts in code: `alm/protocol.py` declares every event and action (TypedDicts). A test asserts the
  engine emits only declared events and `rain_web` dispatches only declared actions; `tools/` renders
  `docs/protocol.md` from it so ARCHITECTURE 6 cannot drift.
- `web/` split into ES modules with no build step: `index.html` (markup and tokens), `js/socket.js`,
  `js/rain.js`, `js/inspect.js`, `js/clock.js`, `js/module.js`, `js/lens.js`, `glass/*.css`.
- About 400 lines per file as a soft budget; split by responsibility before that.
- Test tiers: `pytest` (fast, no browser, about a minute) by default; `pytest -m browser` for Playwright
  and the extension. CI runs both.
- `CONTRIBUTING.md` with three paths, each with a worked example: add a feed, add a glass, explain kinds.

## 12. Phases

Each phase ships alone, keeps `python main.py` and the live service working, and ends with its test.
The detailed specs (scope, non-goals, steps, acceptance, risks) are in `docs/spec/`; a phase starts only
when its spec says `ready`. Legibility (DESIGN 4.10) is a rule for every phase that touches text, and a
test from P4.

| # | Phase | Proves it |
|---|---|---|
| P0 | This plan, DESIGN proposals, `AGENTS.md`, module mockup (`docs/mockups/module.html`) | review |
| P1 | Package move behind a `main.py` shim; test tiers; collector deploy ships the package | full suite green, collector dry run |
| P2a | `Entry` and `Feed`; port every parser to `alm/feeds/` with a corpus captured **before** the refactor; fields stored and streamed | corpus identical to old output; private differential run clean |
| P2b | Pattern feeds, families, `alm feed sample/check/compile`, catalogue in the handshake, probe-flag bursts | an AI writes a passing feed from `docs/adding-a-feed.md` alone |
| P3 | Preferences table and protocol; lenses replace the level filter; digest honours lens | engine and playback tests, `set_filter` alias test |
| P4 | Control module and glasses in the page; header and footer removed; link health in the engine | Playwright per glass contrast, module states, screensaver exit unchanged |
| P4b | The G4 picture added, changed and removed from the module (draft spec) | web tests, Playwright, a pick from "My files" on the device |
| P5 | `alm` CLI, enrollment with forced command, registry, scope, handshake v2, Linux one-liners | collector and install tests, enroll on myserver by hand |
| P6 | Windows: platform layer, `install.ps1`, native host, extension panel (research doc spikes first) | Windows CI job plus the spikes on hardware |
| P7 | Annunciator and baselines: collector rate tables, `SILENT`, latching and ack | collector baseline tests with a fake clock, Playwright on tiles |
| P8 | Tape: range playback, density API, landmarks, named skips, tape UI | playback tests over ranges, Playwright on the tape |
| P9 | HTTPS transport, only if a screen without an ssh route is wanted | not planned |

P2 and P4 are the two that change how ALM feels to work on and to look at. P3 sits between them because
the module needs lenses and preferences to have something to control.

## 13. What was missing

Found while working through playback and filtering. Each is now in DESIGN or the phases above, or listed
here as open.

1. **Filtering fights the metaphor.** Density is the signal; deleting entries makes the screen lie.
   Answer: ghosts below the floor, mute only by choice (DESIGN 5.11).
2. **Silence is not calm.** Rain cannot draw absence. A dead web server or a backup that never ran looks
   like a quiet night. Answer: per-source baselines on the collector and a `SILENT` tile (DESIGN 5.13).
3. **Nothing latches.** An error that crossed the screen while nobody looked is gone, unless you were
   away. Answer: the annunciator, with acknowledgement recorded as a desk event.
4. **The glass saturates.** About two readable info entries a second; 10/s and 1000/s look identical.
   Answer: rate-limited entries become ghosts, strips and tape show true rates.
5. **No correlation.** The burst detector links an address across sources; a person cannot. Answer:
   trace, and "replay its 24h" (DESIGN 5.11). Needs structured fields (P2).
6. **The digest's silence is unexplained.** `+412` says how much, not what. Answer: name the top skipped
   sources (DESIGN 5.12).
7. **Time on the glass is not linear during playback.** Answer: never draw a time ruler on the glass; time
   lives on the counter and tape (DESIGN 5.12).
8. **A shared glass shows addresses and user names.** A screen in a hallway or a screenshot leaks them.
   Open: a `redact` flag in the collector's per-screen scope, so it cannot be undone at the screen,
   masking addresses and users in the stream itself.
9. **Feeds are code that runs on servers.** A third-party feed is a supply-chain risk on every collector.
   Decided: Python feeds in-tree and reviewed only; everyone else writes **pattern feeds** (section 4),
   which execute nothing.
10. **The module is detachable.** Because the engine owns state, a phone can be the remote: a `/remote`
    page that is only the module, sending the same actions. Cheap once P4 exists; needs the token on any
    non-loopback bind (already enforced).
11. **Sound.** Peripheral vision only works while you face the screen. Open: one optional, quiet relay
    click when an annunciator tile latches, nothing else. Off by default.
12. **Night.** Glass and dim by time of day (G2 and DIM 3 after 23:00) as a preference schedule. Small.
13. **Accessibility.** Level is carried by the text tag as well as colour, which holds. Add a check that
    the folded module and lamps meet a minimum contrast, and keep every stepped animation behind
    `prefers-reduced-motion`.
14. **The design assumed five sources.** Lenses, strips, burst detection, digest fairness and source
    recognition all break at forty. Answer: families, glyphs, a feed catalogue in the handshake (section 4).

## 14. Open

1. A screen with no ssh route to its collector (a phone, a TV that is not yours): yes or no decides P9.
2. Explanations: ship the catalogue in the package and keep local additions in each screen's DB, or let
   collectors serve it so every screen benefits from one pass. Leaning toward the package plus local.
3. Lens per screen (engine-owned) is the proposal. Per-viewer lenses would break "a tab and the saver
   agree" and are not planned.

## 15. Test speed-up: running in parallel (analysed 2026-11-28, not built)

Inspection only: nothing was installed and the suite has not been run in parallel, so gains are estimates.
Turning it on is about two lines; the work is in timing flakes.

**Now**: the fast tier takes about 37 s (362 tests), everything over ten minutes, mostly waiting in browser tests.

**Already safe**: test servers take free ports and use `tmp_path` for logs and databases (`--no-history` or a temp
`--db`); the extension tests use a temp browser profile; fake clocks and environment changes are per process, and
xdist workers are processes; the one module-scoped fixture (`browser`) just means a Chromium per worker. No test
was seen writing real config or data (some may read `~/.config/alm`).

**Steps**
1. Add `pytest-xdist` to `requirements-dev.txt` and install it.
2. `pytest -m "not slow" -n 3`, then `pytest -m slow` alone: the slow test builds a 5M-row database and asserts a
   0.3 s query, so it must not share the machine.
3. Run it several times. Replace the sleeps behind each flake with condition waits (`wait_for_function`,
   `wait_for_selector`), which also makes the tests faster.

**Risks**
- Timing, the main one: 123 literal `time.sleep` calls (plus loops), animation position checks, tight tolerances.
  Chromium instances competing for CPU will likely make intermittent failures more common.
- The development machine has 4 cores, 6.4 GB and no swap, and each browser worker also runs a server: start at
  `-n 3`.
- `free_port()` releases the port before the server binds it, so a worker could (rarely) talk to another's server.
  Checking that the child is still alive after connecting narrows this without closing it.

**Estimate**: full run 4 to 5 minutes with three workers; the fast tier gains little. A test time scale would cut
more but touches app code: later, if ever.

**Known flake to fix first**: `test_tape_ui.py::test_the_overview_frame_moves_and_resizes_the_view` fails now and
then in serial runs (the frame about 4% of the strip where about 25% is expected) and passes alone. Cause not
traced. It may be a real race in how the record strip narrows to the record (`queryOverview`, `overNarrowed` in
`web/js/tape.js`) rather than a bad test.
