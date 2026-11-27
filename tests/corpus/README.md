# Parser corpus

Synthetic lines covering every branch of ALM's parsers, and in `expected/` what each line became when the
corpus was captured (2026-11-27, from the code just before the feed refactor of `docs/spec/P2a-feed-contract.md`).
`tests/test_corpus.py` holds the current code to these expectations; `tools/characterize.py` explains the
runners, regenerates the expectations and runs the private differential against real lines.

| File | Shape | Runners |
|---|---|---|
| `journal.jsonl` | one `journalctl -o json` record per line: sshd (every probe pattern), kernel UFW (every shape), Caddy through the journal (access and its own log), generic and malformed records | `journal` |
| `caddy.jsonl` | Caddy access log JSON: every verb and status class, bots, tools, browsers, asset folding inside and outside the 10 s window | `caddy` |
| `fail2ban.log` | fail2ban lines, every action, a dashed jail, IPv6, noise | `fail2ban`, `fail2ban+3600` |
| `plain.log` | JSON and `[HH:MM:SS] LEVEL source message` lines, aliases, junk, blanks | `plain`, `local` |
| `collector.jsonl` | collector stream lines, quiet entries, heartbeats, junk | `collector` |
| `burst.jsonl` | `[seconds, level, source, message]` through the burst detector: threshold, cooldown, quadrupled pace, an ignored documentation address, IPv6 | `burst` |

Addresses are documentation ranges, except the burst target: the detector ignores non-global addresses, so
`burst.jsonl` uses scanme.nmap.org (45.33.32.156, 2600:3c01::f03c:91ff:fe18:bb2f), published for this kind of
use. A test enforces both rules.

**Changing an expectation is a behaviour change.** Do it in its own commit, say what changed and why, and
review the diff line by line (P2b's probe-flag bursts are the planned example).
