# Adding a feed

Status: **target instructions, written before the code** (phase P2b, spec `docs/spec/P2b-pattern-feeds.md`).
The commands below do not exist yet. P2b is done when an AI given only this file and a sample of a log can
produce a feed that passes `alm feed check`. Until then, adding a source means a Python feed in `alm/feeds/`
(ARCHITECTURE 18).

In a checkout without ALM installed, run every `alm ...` command below as `.venv/bin/python -m alm ...`.

This file is written to be followed by a person or by an AI assistant, step by step. Keep it that way.

## What a feed is

A feed turns lines from one kind of log into ALM entries: a level (`debug`, `info`, `warn`, `error`), a
source name, a one-line message and a few named facts (`ip`, `user`, `path`...). Most feeds are a single
TOML file of patterns in `feeds/`. Nothing in it runs as code, so anyone can write one and it is safe to
run on a server.

Write a Python feed (`alm/feeds/<name>.py`) only when patterns cannot do it: a binary or multi-line format,
or state across lines (the Caddy feed folds page assets into the view that loaded them). Copy the closest
existing Python feed and follow its docstring.

## Steps

1. **Get a sample and clean it.** Take a few hundred real lines from the log, then:

       alm feed sample /path/to/sample.log --name postfix > feeds/postfix.sample.log

   This replaces every address with a documentation address (the same address always maps to the same
   replacement, so patterns still line up), host names with `myserver`, user names with `user1`, `user2`,
   e-mail addresses with `user@example.com`, and home directories with `/home/user`. Read the result
   anyway. **Never commit or paste an unsanitised log**, including into an AI chat.

2. **Pick the family.** Exactly one, from this fixed list. It decides the glyph on the glass and where the
   feed sits in the module.

   | Family | For | Glyph |
   |---|---|---|
   | `security` | logins, firewalls, bans, intrusion detection | ▲ |
   | `web` | HTTP servers, proxies, CDNs | ● |
   | `network` | VPN, DNS, DHCP, interfaces | ◆ |
   | `system` | kernel, init, disks, hardware, packages | ■ |
   | `jobs` | cron, timers, backups, CI runners | ▬ |
   | `data` | databases, queues, object stores | ▼ |
   | `mail` | MTAs, IMAP, spam filters | ✚ |
   | `app` | anything else, including your own programs | ○ |

3. **Write `feeds/<name>.toml`.** Start from this shape:

   ```toml
   name   = "postfix"                 # lowercase, also the default source name
   title  = "Postfix mail server"
   family = "mail"
   about  = """
   Postfix logs every connection, rejection and delivery through syslog as postfix/<daemon>.
   Rejections before queueing (NOQUEUE) are mostly spam sources and are raised to warn.
   """

   [source]
   journal = { SYSLOG_IDENTIFIER = "postfix/*" }   # or: file = "/var/log/mail.log"
   # expect_every = "1h"                           # optional: raise SILENT if nothing arrives this long

   [[rule]]
   match   = 'NOQUEUE: reject: RCPT from [^\[]*\[(?P<ip>[0-9a-fA-F.:]+)\]: (?P<code>\d{3})'
   level   = "warn"
   say     = "rejected mail from {ip} ({code})"
   probe   = true                      # counts toward burst detection for {ip}
   what    = "The mail server refused a message before accepting it."
   why     = "Usually a spam source, a blocklisted address or a sender that failed checks."

   [[rule]]
   match   = 'to=<(?P<to>[^>]+)>.*status=sent'
   level   = "info"
   say     = "delivered mail to {to}"
   what    = "A message left this server and the receiving server accepted it."
   why     = "Normal outgoing or relayed mail."

   [otherwise]                         # lines no rule matched
   level = "debug"                     # or: drop = true
   say   = "{line}"

   [[sample]]
   line   = "postfix/smtpd[1234]: NOQUEUE: reject: RCPT from unknown[203.0.113.9]: 554 5.7.1 Service unavailable"
   expect = { level = "warn", message = "rejected mail from 203.0.113.9 (554)", ip = "203.0.113.9" }
   ```

   Rules are tried in order; the first match wins. Each rule is one **kind** of entry, so its `what` and
   `why` become the explanation shown when someone catches it (DESIGN 5.8).

4. **Check it.**

       alm feed check postfix

   It parses `feeds/postfix.sample.log` and every `[[sample]]`, and fails on any of these:
   - an `expect` that does not match;
   - an address outside the documentation ranges anywhere in the file or sample;
   - a family not in the list, a level not in the four;
   - a rule with no `what` or `why`, or with a `say` that names a group the pattern does not capture;
   - a pattern that is slow on the sample (nested repeats such as `(a+)+` are rejected outright);
   - a rule that no sample line exercises;
   - more than 5% of sample lines falling through to `[otherwise]` (warning only).

   It then prints level counts, the share of lines each rule caught, and five example messages per rule.
   Read them as a person at the screen would: short, plain sentences, the important word early.

5. **Try it live** (optional): `alm feed try postfix --file /var/log/mail.log` prints entries as they
   arrive, or `alm demo --feed postfix` drips the sample onto a demo glass.

6. **Open a pull request** with `feeds/postfix.toml` and `feeds/postfix.sample.log`, nothing else. To use a
   feed without sharing it, put it in `~/.config/alm/feeds/` on the machine you deploy collectors from:
   `deploy/install-collector.sh` checks and compiles every feed there and in `feeds/`, refuses to deploy a
   failing one, and ships them to the collector as JSON (collectors never parse TOML).

## Writing good messages

- Lead with what happened, then who: `rejected mail from {ip}`, not `NOQUEUE reject RCPT from ...`.
- Keep it under 80 characters where possible; the glass shows about 44 at a time.
- Drop process ids, queue ids and timestamps; they are noise on the glass and the record keeps the line.
- Levels: `error` when something failed that someone should fix, `warn` for refusals, probes and anything
  unusual, `info` for normal work, `debug` for chatter. Daemons that log probes at info should be raised
  to warn, with a sentence in `about` saying so.
- Capture `ip`, `user`, `path`, `port`, `status` under those exact names when present; lenses, trace and
  the burst detector rely on them.
