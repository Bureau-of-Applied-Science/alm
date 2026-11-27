# P2a: the feed contract, today's parsers ported unchanged

Status: built 2026-11-27 (commits 3187ba3 corpus, 4a4dbaa entries, b7bf1f0 feeds and router, 0aaf0aa fields and
storage, fa92c9d split, plus docs). Depends on P1. Blocks P2b and P3. Where the code differs from this text, see
"As built" at the end; the code and that section win.

## Goal

One shape for an entry (`Entry`) and one contract for a source (`Feed`), with every parser ALM has today
moved into `alm/feeds/` behind that contract, producing **exactly** the same entries as before. Transports
(following a file, the journal, a command, a collector) are separated from parsing. Entries additionally
carry the feed that made them, a family, and structured `fields` (`ip`, `user`, `path`...), stored in
history and sent over the collector stream, ready for lenses and trace (P3).

## Non-goals

- No pattern feeds, no TOML, no `alm feed` tools, no families on screen, no glyphs (P2b, P4).
- No change to any message text, level, source name or timestamp. Not one.
- The burst detector keeps reading message text exactly as today (`burst.PROBE_SOURCES`, IPv4 regex). Its
  move to `probe` flags and `fields["ip"]` is P2b, as a deliberate, documented behaviour change.
- `explain.signature` is unchanged.
- No new CLI flags. `--file PATH:PARSER[:sudo]` keeps the parser names `caddy`, `fail2ban`, `plain`, which
  become feed names.

## Starting point (2026-11-27, after P1)

`alm/tail.py` (about 520 lines) holds all of these:

| Piece | What it does today |
|---|---|
| `parse_line` | local `--tail` files: a JSON object or `[HH:MM:SS] LEVEL source message`, else info/`log` |
| `parse_journal` | one `journalctl -o json` record; priority to level; identifier to source; **inline special cases**: `caddy` (access JSON through the journal, else Caddy's own service log via `caddy_service`), `kernel` with `[UFW ` (`parse_ufw`), `sshd` info lines matching `SSHD_BAD` raised to warn |
| `parse_caddy`, `_caddy`, `who_caddy`, `CaddyFold` | Caddy access JSON to a sentence; `CaddyFold` is stateful (assets within 10 s of a view become `HistoryOnly`) |
| `caddy_service` | Caddy's own JSON log to `logger: msg · subject` |
| `parse_fail2ban`, `Fail2ban` | fail2ban lines; `Fail2ban` converts server-local stamps with the host offset from `date +%z` (`prepare_for`) |
| `Plain` | `parse_line` for remote plain files |
| `FILE_PARSERS` | `{"caddy": CaddyFold, "fail2ban": Fail2ban, "plain": Plain}` (factories; one instance per followed file) |
| `HistoryOnly` | tuple subclass meaning "record, do not display" |
| `follow_command`, `_reap`, `ssh_argv`, `SSH_OPTS`, cursors, `tail_file`, `tail_journal`, `tail_ssh_*` | transports and sync |
| `parse_collector`, `CollectorWatch`, `tail_collector` | the collector client |

Entries travel as tuples `(level, source, message, ts)` into `RainEngine.ingest(level, source, message, ts=None)`
and `RainEngine.record(...)`. The collector stores `entries(seq, t, level, source, message, quiet)` and
streams `{"c","t","l","o","m","q"}`; the screen stores `entries(t, level, source, message)`.

## Design

### Modules

```
alm/entry.py            Entry, LEVELS, ALIASES, Context
alm/feed.py             Feed, the registry (discover, get, journal routing)
alm/feeds/__init__.py   docstring only
alm/feeds/journal.py    generic journal records (priority -> level, identifier -> source); the router's fallback
alm/feeds/sshd.py       journal, SYSLOG_IDENTIFIER=sshd; SSHD_BAD probes raised to warn
alm/feeds/ufw.py        journal, kernel lines containing "[UFW "
alm/feeds/caddy.py      file (access log) and journal (identifier caddy): access lines, then the service log; state CaddyFold
alm/feeds/fail2ban.py   file; needs ctx.tz_offset
alm/feeds/plain.py      file; parse_line (local --tail and remote plain files)
alm/follow.py           follow_command, _reap, ssh_argv, SSH_OPTS, cursors, tail_file, tail_journal, tail_ssh_*
alm/sync.py             parse_collector, CollectorWatch, tail_collector, COLLECTOR_CMD
alm/tail.py             removed at the end of this phase (step 6); callers import from the modules above
```

Each feed module opens with a docstring: what the source is, where its lines come from, what is
surprising (for sshd: "probes are logged at info and raised to warn"; for fail2ban: "stamps are
server-local and need the host offset"; for caddy: "assets are folded into the page view").

### `Entry` (normative)

```python
LEVELS = ("debug", "info", "warn", "error")

@dataclass(frozen=True, slots=True)
class Entry:
    level: str                                   # one of LEVELS
    source: str                                  # display name, unchanged from today
    message: str                                 # unchanged from today
    t: float | None = None                       # epoch from the log, else None (arrival time is used)
    feed: str = ""                               # "sshd", "caddy", "fail2ban", "plain", "journal", "ufw"
    fields: Mapping[str, str | int] = EMPTY      # structured facts; see the table below
    quiet: bool = False                          # history only (replaces HistoryOnly)
```

`EMPTY` is a module-level empty `MappingProxyType`. `Entry` is hashable only through its scalar fields; do
not put entries in sets.

Fields each ported feed extracts (names are fixed; P3 and P2b rely on them):

| Feed | fields |
|---|---|
| sshd | `ip`, `user`, `port` where present |
| ufw | `ip`, `port`, `proto`, `action` (`block`, `allow`, `audit`) |
| caddy access | `ip`, `path`, `status`, `who`, `verb` |
| caddy service | `subject` |
| fail2ban | `ip`, `jail`, `action` (`found`, `ban`, `unban`, `restore`) |
| journal, plain | none |

### `Context` and `Feed` (normative)

```python
@dataclass
class Context:                     # one per followed source, owned by the transport
    host: str | None = None        # ssh alias, None for local
    path: str | None = None        # followed file, if any
    tz_offset: float | None = None # seconds east of UTC, for feeds that need it (fail2ban)

@dataclass(frozen=True)
class Feed:
    name: str                                   # lowercase; equals the parser name used by --file
    title: str
    parse_line: Callable[[str, Context], Entry | None] | None = None     # file and command transports
    parse_record: Callable[[dict, Context], Entry | None] | None = None  # journal transport (decoded JSON)
    match: Mapping[str, str] = EMPTY            # journal: field -> value, `*` suffix allowed ("postfix/*")
    claims: Callable[[dict], bool] | None = None  # journal: extra test when `match` is not enough (ufw)
    state: type | None = None                   # stateful parsing: a class whose instance is called instead
    needs: tuple[str, ...] = ()                 # context the transport must fill: ("tz_offset",)
    timed: bool = True                          # lines carry their own time (file sync may re-read)
```

The registry (`alm.feed`) imports every module in `alm/feeds/` and collects its `FEED` (or `FEEDS`, a list).
`get(name)` returns a feed; `route(record)` returns the first journal feed whose `match` and `claims` fit,
in this fixed order: `ufw` (identifier `kernel` plus `[UFW `), `sshd`, `caddy`, then the generic `journal`.

### The journal router replaces the special cases

`parse_journal` today decodes the record, then branches on the identifier. After P2a the journal transport
decodes once (including the byte-array `MESSAGE` case and `__REALTIME_TIMESTAMP`) and calls
`route(record).parse_record(record, ctx)`. The generic feed applies priority and identifier exactly as
today. The three branches move into their feeds, with their order preserved: for `caddy`, try the access
parser, then `caddy_service`, then fall back to the generic result.

### Engine and history

- `RainEngine.ingest(entry)` and `RainEngine.record(entry)` take an `Entry`. The four-argument form stays as
  `ingest_parts(level, source, message, ts=None)` for ALM's own messages (`alm` source) and tests, and is
  documented as internal.
- `follow_command` passes `Entry` objects through; `quiet` replaces the `HistoryOnly` check.
- History (screen) gains columns `feed TEXT NOT NULL DEFAULT ''` and `fields TEXT NOT NULL DEFAULT ''`
  (JSON, empty string when none). Migration: on open, `PRAGMA table_info(entries)`; `ALTER TABLE ADD COLUMN`
  for each missing column. SQLite adds a defaulted column without rewriting the table, so a 5M-row file
  migrates instantly. The unique index stays `(t, source, message)`.
- Collector store: same two columns, same migration.
- `History.between` returns rows with the new columns; `playback.Row` gains `feed` and `fields` with
  defaults so existing constructors keep working.

### The collector stream

Lines gain optional keys, written only when non-empty: `f` (feed) and `x` (fields, a JSON object). Old
screens ignore unknown keys (they read `c`, `t`, `l`, `o`, `m`, `q`), so no handshake is needed yet; the
versioned `hello` line is P2b.

## Compatibility

| Thing | Must still work |
|---|---|
| Message text, levels, sources, timestamps | byte-identical on the corpus (Acceptance) |
| Live screen history DB | migrates in place on first start; back it up first (`cp history.db history.db.pre-p2a`) |
| Deployed collector, old version | new screen reads its lines; `feed`/`fields` stay empty for its entries |
| New collector, old screen | old screen ignores `f` and `x` |
| Burst alerts | identical (detector untouched) |
| Explanations | identical signatures, so every catalogued kind still resolves |
| `--file PATH:PARSER[:sudo]`, `--tail`, `--journal`, `--ssh`, `--ssh-file`, `--collector` | unchanged |

## Steps

1. **Corpus first, against the old code.** Add `tests/corpus/` with synthetic, documentation-address lines
   for every parser and every branch listed in "Starting point": journal records (sshd ok and every
   `SSHD_BAD` pattern, kernel UFW block/allow with and without `DPT`, Caddy access through the journal,
   Caddy service lines with and without a subject, a byte-array `MESSAGE`, missing `PRIORITY`, missing
   identifier), Caddy access JSON (every verb, bots, tools, browsers, a page plus assets inside and outside
   the 10 s fold, 4xx and 5xx), fail2ban (Found, Ban, Restore Ban, Unban, with and without an offset), local
   plain and JSON lines. Add `tools/characterize.py` that runs the **current** parsers over the corpus and
   writes `tests/corpus/<parser>.expected.jsonl` (`level`, `source`, `message`, `t`, `quiet`). Commit corpus,
   tool and expectations together, before any refactor. Also feed the corpus through the burst detector and
   store the alerts it raises (`tests/corpus/burst.expected.jsonl`).
2. **`Entry` and the engine.** `alm/entry.py`; `ingest`/`record` take entries; `ingest_parts` for internal
   use; `HistoryOnly` replaced by `quiet`. Every test green.
3. **`Feed` and the ported feeds.** Move each parser's code **verbatim** into its feed module, wrapped by
   `parse_line`/`parse_record`; `FILE_PARSERS` resolves through the registry. `tests/test_corpus.py`
   compares the new path with the stored expectations. Green.
4. **The journal router.** Replace the branches in the journal transport with `route`. Corpus green.
5. **Fields and storage.** Each feed fills `fields` per the table; migrations for both stores; `f` and `x` on
   the stream and read by `parse_collector`. Corpus green (fields checked by separate assertions in
   `test_corpus.py`, not added to the old expectation files).
6. **Split `tail.py`** into `follow.py` and `sync.py`, update imports and `install-collector.sh`'s file list
   (it copies the whole `alm/` package as of P1, so only the dry-run text changes), delete `tail.py`.
7. **Docs**: ARCHITECTURE 3, 4, 9, 10 and 18 ("Add a log source" now points to P2b's guide or a Python
   feed); AGENTS.md table. Then back up and restart the live service, redeploy the collector, watch a
   live stream for ten minutes and play a 1 h timeline.

## Acceptance

- `tests/test_corpus.py`: every corpus line produces the same `(level, source, message, t, quiet)` as the
  stored expectation, and the burst alerts match.
- **Private differential run** (manual, nothing committed): capture an hour of raw lines from your own
  host (`journalctl -o json --since -1h`, the Caddy and fail2ban files), run
  `tools/characterize.py --compare OLD_COMMIT FILES...`, and expect zero differences. Delete the capture.
- Full suite green; fast tier time recorded.
- The screen's `history.db` has the two new columns; old rows read back with empty `feed`/`fields`.
- `python -c "import alm.collector"` on 3.10 still imports no screen-only dependency.
- A one-hour timeline on the live service looks like it did (by eye), and `explain` still resolves a
  caught sshd probe and a Caddy probe.

## Risks

- **Silent output drift** during the move: the corpus is captured first from the old code, and step 3 moves
  code verbatim. Anything not covered by the corpus is covered by the private differential run.
- **Router order** changes which feed claims a record: the order is fixed and tested (a kernel line that
  is not UFW must reach the generic feed; a Caddy line that is neither access nor service must too).
- **Migration on the live DB**: additive only, backed up first, tested on a copy of a 5M-row synthetic DB
  for timing.
- **Collector version skew**: both directions covered in Compatibility; `test_collector.py` gains a case
  for a stream line with and without `f`/`x`.

## Open questions

None.

## As built (differences from the text above, and why)

1. **Engine methods.** The engine keeps `ingest(level, source, message, ts)` and `record(...)` for ALM's own
   entries, the demo and tests, and gained `ingest_entry(entry)` / `record_entry(entry)`, which transports and
   feeds use. Same separation as `ingest_parts`, without touching some sixty call sites in tests.
2. **`parse_record(record, generic, ctx)`.** The journal transport decodes a record once into the generic entry
   (`feeds/journal.generic`) and hands both to the feed, instead of every feed decoding again.
3. **Routing matches the derived identifier** (`match={"identifier": ...}`: `SYSLOG_IDENTIFIER`, else `_COMM`, else
   `journal`), not the raw `SYSLOG_IDENTIFIER` field. The old inline branches tested that derived source, so a
   record known only by `_COMM=sshd` was still raised to warn; matching the raw field would have changed that.
   A test pins it.
4. **`History.between` and `playback.Row` are unchanged** (4-tuples). Feed and fields are stored now; reading them
   back arrives with P3, which is the first phase that needs them.
5. **`Entry.t` may also be a `HH:MM:SS` label** (plain text lines), as tuples allowed before.
6. **`Entry` is not hashable** (its `fields` is a read-only mapping). Nothing hashes entries.
7. **Steps 3 and 4 landed together**: the router was needed for the corpus to pass once the parsers moved.
8. **Migration timing**: 5M synthetic rows migrated in 0.03 s (columns with defaults are metadata only in SQLite).
