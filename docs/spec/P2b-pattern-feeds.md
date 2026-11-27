# P2b: pattern feeds, families, feed tools, the feed catalogue

Status: built 2026-11-27 (commits e0bb081 families, d44b62e bursts, b80cb39 sanitiser, d2ce405 pattern feeds,
fcfa5f5 CLI, c1639f0 collector, d14e847 hello, plus docs), except the person-plus-AI acceptance test, which is
still to run (see As built 12). Depends on P2a. Blocks P3 (lenses address families) and P4 (glyphs).

## Goal

Anyone, with or without an AI, can add a log source by writing one TOML file and following
`docs/adding-a-feed.md`, and prove it works with one command. Every entry belongs to one of eight
families. Screens learn the feeds a collector runs from the stream itself. The burst detector counts any
entry a feed marks as a probe instead of a hard-coded source list.

**The acceptance test of this phase is a person:** give an AI assistant only `docs/adding-a-feed.md` and a
log sample from a source ALM does not know (suggested: Postfix, nginx access, or PostgreSQL), and it must
produce a feed that passes `alm feed check` without help.

## Non-goals

- No UI for families or glyphs (P4). Entries carry the family; the page ignores it until P4.
- No lenses (P3).
- No third-party Python feeds and no entry-point plugins. Python feeds are in-tree and reviewed.
- No `alm collector`/`alm screen` commands (P5). Only the `feed` group of the CLI exists in this phase.

## Design

### The CLI skeleton

`alm/cli.py` with `alm/__main__.py`, so in a checkout `python -m alm feed ...` works; `pyproject.toml` gains
the console script `alm = "alm.cli:main"` with only the `feed` group. P5 adds the role groups to the same
parser. Commands:

| Command | Does |
|---|---|
| `alm feed list` | every feed: name, family, transport, sources, where it was found (in-tree, `feeds/`, personal) |
| `alm feed sample FILE --name NAME` | prints a sanitised copy of FILE (below) for `feeds/NAME.sample.log` |
| `alm feed check NAME` | the gate in `docs/adding-a-feed.md` step 4; exit 1 on any failure |
| `alm feed try NAME --file FILE` / `--journal` | follows a real source locally and prints entries as they arrive |
| `alm feed new NAME --from EXISTING` | copies a feed file and its sample as a starting point |
| `alm feed compile` | writes every pattern feed as one JSON document (for the collector, below) |

### Pattern feed schema (normative)

One file, `feeds/<name>.toml` in the repo or `~/.config/alm/feeds/<name>.toml` personally. Parsed with
`tomllib` on the machine that runs the tools (Python 3.11+); collectors never parse TOML (below).

| Key | Type | Rule |
|---|---|---|
| `name` | string | `^[a-z][a-z0-9-]{1,30}$`, unique across all feeds, equals the file stem |
| `title` | string | under 60 characters |
| `family` | string | one of `security web network system jobs data mail app` |
| `about` | string | required, at least one sentence; becomes the feed's docstring in `alm feed list -v` |
| `[source]` | table | exactly one of `journal = {FIELD = "value"}` (value may end in `*`) or `file = "/path"` |
| `source.expect_every` | duration string | optional (`"90s"`, `"1h"`, `"24h"`); used by P7 for `SILENT` |
| `source.time` | table | file feeds only, optional: `{ group = "ts", format = "%b %d %H:%M:%S", zone = "host" }` |
| `[[rule]]` | array, 1 to 64 | tried in order, first match wins |
| `rule.match` | string | Python `re` pattern, searched (not anchored); named groups become fields |
| `rule.level` | string | one of the four levels |
| `rule.say` | string | the message; `{name}` is replaced by the named group; `{line}` by the whole line |
| `rule.source` | string | optional; default the feed name; `{name}` allowed (for `postfix/{daemon}`) |
| `rule.probe` | bool | optional; true counts the entry toward burst detection for `{ip}` (requires an `ip` group) |
| `rule.what`, `rule.why` | strings | required; the explanation for this kind (DESIGN 5.8) |
| `[otherwise]` | table | optional: `level` and `say`, or `drop = true`; default `level = "debug"`, `say = "{line}"` |
| `[[sample]]` | array, 1 or more | `line` and `expect` (a table of `level`, `message`, optional `source` and any field) |

Fixed field names, when a pattern has them: `ip`, `port`, `user`, `path`, `status`, `host`, `proto`. Others
are allowed and carried, but only these are used by lenses, trace and bursts.

**Formatting is not `str.format`.** `say` and `source` are filled by
`re.sub(r"\{([a-z_][a-z0-9_]*)\}", lookup, template)`, where `lookup` returns the captured group (or `line`)
and raises a check error for any other name. Attribute access, indexing and format specs are impossible
by construction.

**Pattern safety**, checked by `alm feed check` and again when compiling:
- rejected outright: backreferences (`\1`, `(?P=name)`), nested quantifiers (a quantified group whose body
  ends in a quantifier: `(a+)+`, `(\w*)*`, `(.+)+`), and patterns over 400 characters;
- timed: each rule over the sample file repeated to 10,000 lines must finish in under 0.5 s;
- lines are cut to 4,000 characters before matching (as messages already are).

**Kinds and explanations.** A pattern-feed entry's explanation signature is `feed:<name>:<rule index>`. The
explanation lookup tries that first and falls back to `explain.signature` (unchanged for Python feeds).
Explanations therefore ship with the feed; `knowledge/explanations.json` keeps covering Python feeds.

### Sanitising samples

`alm feed sample` is built on the sanitiser in `tools/screenshots.py`, moved to `alm/sanitize.py`:
- IPv4 and IPv6 addresses are mapped **consistently** (the same real address always becomes the same
  documentation address within one run) onto 192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24 and
  2001:db8::/32; private and loopback addresses are kept;
- host names (anything matching `[a-z0-9-]+(\.[a-z0-9-]+)+` that is not a documentation domain, plus the
  machine's own host name) become `myserver` or `host1.example`;
- user names after `user`, `for`, `by`, `uid=...(`, `as` and in `/home/<name>` become `user1`, `user2`...;
- e-mail addresses become `user@example.com`;
- every word in `ALM_MEDIA_DENY` (comma-separated) is replaced with `redacted`.
It prints a summary of what it replaced. `alm feed check` fails on any non-documentation global address
anywhere in the feed or its sample.

### Families

Every `Entry` gets `family`. Pattern feeds declare it. Python feeds: `sshd`, `ufw`, `fail2ban` security;
`caddy` web; `plain` app. The generic `journal` feed maps identifiers through a small table in
`alm/feeds/journal.py`:

| Identifier | Family |
|---|---|
| `sudo`, `su`, `login`, `systemd-logind`, `polkitd` | security |
| `CRON`, `cron`, `anacron`, `systemd-tmpfiles`, `restic`, `borg` | jobs |
| `kernel`, `systemd`, `systemd-*`, `smartd`, `apt`, `dpkg`, `unattended-upgrade` | system |
| `tailscaled`, `NetworkManager`, `systemd-networkd`, `systemd-resolved`, `dnsmasq`, `wg-quick` | network |
| `postgres`, `postgresql`, `mysqld`, `mariadbd`, `redis-server` | data |
| `postfix/*`, `dovecot`, `opendkim` | mail |
| anything else | app |

A pattern feed that claims an identifier overrides the table for its entries.

### Burst detection by probe flag (deliberate behaviour change)

`Entry` gains `probe: bool = False`. Python feeds set it exactly where `burst.PROBE_SOURCES` matched before
(every `ufw` entry; warn and error from `sshd`, `caddy`, `f2b:*`); pattern feeds set it per rule. The
detector counts `probe` entries by `fields["ip"]` and no longer parses message text. Differences from P2a,
documented in the commit and in ARCHITECTURE 11:
- IPv6 attackers are now counted (the old regex was IPv4 only);
- an entry without an `ip` field is never counted;
- the known double count (an sshd probe and the fail2ban "found" for it) is unchanged.
`tests/corpus/burst.expected.jsonl` is regenerated, and the diff is reviewed line by line.

### Entry and wire additions

`Entry` gains `family: str = "app"`, `probe: bool = False` and `kind: str = ""` (the `feed:name:index`
signature for pattern feeds). History and the collector store gain `family` and `kind` columns (same
additive migration as P2a). Stream lines gain `g` (family) and `k` (kind) when set.

### Collectors never parse TOML

`deploy/install-collector.sh` runs `alm feed compile` on the machine it is run from (which has the repo,
`tomllib` and the checker) over `feeds/*.toml` plus `~/.config/alm/feeds/*.toml`, refuses to deploy if any
feed fails `check`, and ships the result as `~/alm-collector/feeds.json`. The collector loads that JSON
(standard library only, Python 3.10 still fine). Personal feeds therefore live where you deploy from.
The collector follows a pattern feed's `file` if it exists and is readable (or with `sudo -n`, as the
installer already detects), and registers its `journal` match with the router ahead of the generic feed.

### The feed catalogue and the handshake

The first line of `stream` becomes:

```json
{"hello": {"v": 2, "store": "3f9c...", "feeds": [
  {"name": "sshd", "title": "OpenSSH server", "family": "security", "kind": "python"},
  {"name": "postfix", "title": "Postfix mail server", "family": "mail", "kind": "pattern", "rev": "a41c09"}]}}
```

`rev` is the first 6 hex digits of the SHA-256 of the compiled feed, so a screen can tell two versions of a
personal feed apart. Old screens ignore the line (`parse_collector` returns None for lines without `m`).
New screens store the catalogue per collector (engine state, in the snapshot as `feeds`) for P3 and P4.

## Compatibility

| Thing | Must still work |
|---|---|
| Every existing entry's text, level, source | unchanged (corpus, except the documented burst differences) |
| Old collector | screen falls back: no `hello`, family from the screen's own journal table, no catalogue |
| Old screen | ignores `hello`, `g`, `k` |
| Collector on Python 3.10 | unchanged requirement |

## Steps

1. Families and `probe`/`kind` on `Entry`; storage and wire; journal family table; corpus green.
2. Burst detector by probe flag; regenerate and review `burst.expected.jsonl`.
3. `alm/sanitize.py` (moved from `tools/screenshots.py`, which then imports it); tests for consistent
   mapping and each replacement class.
4. Pattern feed loader, formatter, pattern lint and timing; schema validation with precise error messages
   (file, line, key, what is wrong, how to fix).
5. CLI skeleton and `alm feed list/sample/check/try/new/compile`.
6. Collector: `feeds.json`, file and journal registration; installer compiles and gates.
7. Handshake `hello` and the catalogue in engine state.
8. Write one real pattern feed as the worked example and test bed (suggested `feeds/postfix.toml` with a
   generated sample), then run the person-plus-AI acceptance test below and fix the guide wherever the AI
   stumbled. Update `docs/adding-a-feed.md` (it was written before the code; the code wins only where the
   guide was wrong, and the guide is corrected in the same commit).

## Acceptance

- Unit tests: schema errors (one per rule in the table), the formatter refuses anything but `{name}`, every
  rejected pattern shape, timing failure on a deliberately slow pattern, sanitiser mappings.
- `alm feed check` passes on every in-tree pattern feed in CI.
- Collector end to end (extends `test_collector.py`): a compiled pattern feed over a real file produces
  entries with feed, family, kind, fields and probe; a burst over a pattern feed's probes raises one alert.
- Handshake: a new screen stores the catalogue; an old-format stream (no `hello`) still works.
- **The guide test**: a fresh AI session given only `docs/adding-a-feed.md` and a sanitised sample writes a
  passing feed. Record what it got wrong first in the commit message.
- Legibility: not applicable (no UI change).

## Risks

- **A slow regex on a busy collector**: lint plus timing at check and at compile; a per-feed counter of
  time spent is logged by the collector every hour so a slow feed can be found.
- **Unsanitised samples**: the checker refuses global addresses; reviewers check names. The guide says it
  twice.
- **Family table drift**: the table is data in one place with a test that every identifier in
  `tests/corpus` maps where the table says.

## Open questions

1. Should `alm feed check` also require that every rule matches at least one sample line? Proposed: yes,
   a rule no sample exercises is untested.

## As built (differences from the text above, and why)

1. **Routing order.** Python feeds keep their places (ufw 10, sshd 20, caddy 30); journal pattern feeds route at
   50, before the generic feed. `alm feed check` refuses a pattern feed whose identifier a Python feed already
   handles, because it would never see a line.
2. **Timing runs in a child process** with a 10 s limit: Python cannot interrupt a running regular expression, so
   an in-process time budget alone could hang the checker on a pathological pattern. The lint is also broader
   than "a group whose body ends in a quantifier": any unbounded repeat inside an unboundedly repeated group is
   refused (`(\w+\s?)+`), and `(?:\.\d+)?` style optional groups stay allowed.
3. **`port` means the local port reached.** sshd's fields drop the client's source port (P2a extracted it); ufw's
   `port` is the destination port. That keeps the burst note "N ports" what it was.
4. **Bursts.** Exactly one expectation line changed (an IPv6 address hammering sshd now alerts). Caddy's own
   service-log lines no longer count (no `ip` field). Entries that bypass feeds (ALM's own, the demo, tests) get
   `probe` and the burst fields from `feed.infer`, which applies the old source rules once, outside the detector.
5. **Explanations of pattern-feed kinds** use the family as category and the feed title as title. Streams carry
   `kind`; replays rebuild streams from history rows, which do not return `kind` until P3, so a replayed
   pattern-feed entry falls back to the signature lookup.
6. **Screens load pattern feeds too** (TOML from `feeds/` and `~/.config/alm/feeds/`): a file pattern feed is a
   PARSER for `--file`/`--ssh-file`, and a journal one claims lines from `--journal`/`--ssh`.
7. **`pyproject.toml`** exists with an empty dependency list (the collector role) and a `screen` extra; the `alm`
   script has only the `feed` group.
8. **The sanitiser** keeps names after "Invalid user" (an attacker's guesses, not local accounts), maps
   `/home/<name>`, and leaves the generic media denylist (`/home/`, `ubuntu@`) to the media check only.
   `alm feed sample` redacts `ALM_MEDIA_DENY` plus `--words`.
9. **The catalogue** is kept per collector link in engine state (snapshot `feeds`, event `feeds`). Old
   collectors send no hello, so their link has no catalogue.
10. **Journal feed samples are the message only** (`journalctl -o cat`); the guide says how to take one.
11. **Open question 1 decided:** a rule that no sample line exercises fails the check.
12. **Acceptance test pending:** "a fresh AI session given only `docs/adding-a-feed.md` and a sanitised sample
    writes a passing feed" needs a second, independent session and has not been run.
