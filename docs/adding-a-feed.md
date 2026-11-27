# Adding a feed

Status: built 2026-11-27 (P2b, spec `docs/spec/P2b-pattern-feeds.md`). The worked example is
`feeds/postfix.toml` with `feeds/postfix.sample.log`; read them beside this guide.

This file is written to be followed by a person or by an AI assistant, step by step, with nothing else to
read. Keep it that way: if you had to look elsewhere to finish a feed, add what you needed here.

In a checkout, run every `alm ...` command below as `.venv/bin/python -m alm ...` from the repo root.

## What a feed is

A feed turns lines from one kind of log into ALM entries: a level (`debug`, `info`, `warn`, `error`), a
source name, a one-line message, a family, and a few named facts (`ip`, `user`, `path`...). Most feeds are a
single TOML file of patterns in `feeds/`. Nothing in it runs as code, so anyone can write one and it is safe
to run on a server.

Write a Python feed (`alm/feeds/<name>.py`) only when patterns cannot do it: a binary or multi-line format,
or state across lines (the Caddy feed folds page assets into the view that loaded them). Copy the closest
existing Python feed and follow its docstring.

## Steps

1. **Get a sample and clean it.** Take a few hundred real lines from the source.

   - From the journal, take the **message only**, which is what a journal feed's rules see:

         journalctl -t postfix/smtpd -t postfix/smtp -t postfix/qmgr -o cat --since -1d > /tmp/raw.log

   - From a file, take the lines as they are: `tail -n 500 /var/log/mail.log > /tmp/raw.log`.

   Then sanitise it into the feed's sample file:

       alm feed sample /tmp/raw.log --name postfix > feeds/postfix.sample.log

   This maps every real address to a documentation address (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24,
   2001:db8::/32; the same real address always becomes the same one, so patterns and repeats still line up),
   keeps private and loopback addresses, replaces host names with `myserver` or `hostN.example`, local user
   names with `user1`, `user2`, e-mail addresses with `user@example.com`, and any word you list with
   `--words` or in `ALM_MEDIA_DENY` with `redacted`. Names after "Invalid user" are an attacker's guesses
   and are kept. **Read the result.** The sanitiser knows common log shapes, not every one.
   **Never commit or paste an unsanitised log**, including into an AI chat. Delete `/tmp/raw.log`.

2. **Pick the name and the family.** The name is lowercase letters, digits and dashes, 2 to 31 characters,
   starting with a letter; the file must be called `<name>.toml`. The family is exactly one of these; it
   decides the glyph on the glass and where the feed sits in the module.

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

3. **Write `feeds/<name>.toml`.** The shape, with every key there is (unknown keys are refused, so a typo
   cannot pass silently):

   ```toml
   name   = "postfix"
   title  = "Postfix mail server"                 # under 60 characters
   family = "mail"
   about  = """
   Postfix logs every connection, rejection and delivery through syslog, one identifier per daemon.
   Rejections before queueing (NOQUEUE) are mostly spam sources and are raised to warn.
   """                                           # at least a sentence: what, where from, what is surprising

   [source]
   journal = { SYSLOG_IDENTIFIER = "postfix/*" }  # a trailing * matches every identifier with that prefix
   # or, for a file:
   # file = "/var/log/myapp.log"
   # time = { group = "ts", format = "%Y-%m-%d %H:%M:%S", zone = "host" }   # optional, files only
   # expect_every = "1h"                         # optional: the source should never be quiet this long

   [[rule]]
   match = 'NOQUEUE: reject: RCPT from [^\[]*\[(?P<ip>[0-9a-fA-F.:]+)\]: (?P<status>\d{3})'
   level = "warn"
   say   = "rejected mail from {ip} ({status})"
   probe = true                                  # counts toward burst detection for {ip}; needs an ip group
   what  = "The mail server refused a message before accepting it."
   why   = "Usually a spam source, a blocklisted address or a sender that failed a check."
   # source = "postfix/{daemon}"                 # optional; default is the feed name

   [otherwise]                                   # lines no rule matched; optional
   level = "debug"                               # or: drop = true
   say   = "{line}"

   [[sample]]
   line   = "NOQUEUE: reject: RCPT from unknown[203.0.113.9]: 554 5.7.1 Service unavailable"
   expect = { level = "warn", message = "rejected mail from 203.0.113.9 (554)", ip = "203.0.113.9", status = 554 }
   ```

   How the rules work:
   - Rules are tried in order; the first whose `match` is found anywhere in the line wins (use `^` to anchor
     at the start). Patterns are Python regular expressions. Write them as TOML literal strings in single
     quotes, so backslashes need no doubling.
   - Named groups become fields, and `{name}` in `say` or `source` inserts one. Only plain `{name}` is
     replaced, and `{line}` inserts the whole line. A placeholder must name a group the pattern captures.
   - Use these field names when the fact is there: `ip` (the remote address), `port` (the local port being
     reached), `user`, `path`, `status`, `host`, `proto`. `port` and `status` become numbers. Lenses, trace and
     the burst detector rely on these names; other names are carried along.
   - Each rule is one **kind** of entry: its `what` and `why` are the explanation people see when they catch
     it (DESIGN 5.8). One plain sentence each, about the kind of event, not claims about your server.
   - For a journal feed, the time comes from the journal. For a file feed, give `time` to read it from a
     group: `zone = "host"` means the server's local time (the offset is filled in for you), `"utc"` means UTC.
     Without `time`, a file's lines are stamped on arrival and the file cannot be re-read after an outage.
   - `[otherwise]` lines of a journal feed keep the daemon's identifier as their source.
   - Refused outright: backreferences (`\1`, `(?P=name)`), a repeated group with a repeat inside (`(a+)+`,
     `(\w+\s?)+`), and patterns over 400 characters. They are how a regular expression hangs on one bad line.

4. **Check it.**

       alm feed check postfix

   It runs every `[[sample]]` and `feeds/<name>.sample.log`, and fails, saying where and how to fix it, on:
   - anything the schema above does not allow: a bad name, family or level, an unknown key, a missing
     `what` or `why`, a placeholder the pattern does not capture, a probe without an `ip` group;
   - an `expect` that does not match exactly (every key you list is compared);
   - **a rule that no sample line exercises**: every rule needs at least one line, in a `[[sample]]` or in the
     sample file, that it matches;
   - a real global address anywhere in the feed or its sample (documentation, private and loopback
     addresses are fine), or a word from your `ALM_MEDIA_DENY` list;
   - a refused pattern, or a rule slower than 0.5 s over the sample repeated to 10,000 lines (the timing runs
     in a separate process and gives up after 10 s, which also fails);
   - a journal identifier a built-in Python feed already handles (`sshd`, `kernel`, `caddy`): such a feed
     would never see a line.

   It warns, without failing, when more than 5% of the sample file falls through to `[otherwise]`.
   It then prints the level counts, the share of lines each rule caught and five example messages per rule.
   Read them as a person at the screen would: short, plain sentences, the important word early.

5. **Try it live** (optional), on the machine that has the log:

       alm feed try postfix --journal
       alm feed try myapp --file /var/log/myapp.log

   Each prints entries as they arrive, with their fields, until Ctrl+C.

6. **Ship it.** For everyone: open a pull request with `feeds/<name>.toml` and `feeds/<name>.sample.log`,
   nothing else. For yourself only: put both files in `~/.config/alm/feeds/` on the machine you deploy
   collectors from. Either way `deploy/install-collector.sh HOST` checks and compiles every feed, refuses to
   deploy a failing one, ships them to the collector as JSON (collectors never parse TOML), and follows the
   files that file feeds name when they exist on the host. Redeploy the collector before restarting screens.
   `alm feed list` shows every feed ALM knows, and screens learn the collector's feeds from its stream.

## Writing good messages

- Lead with what happened, then who: `rejected mail from {ip}`, not `NOQUEUE reject RCPT from ...`.
- Keep it under 80 characters where possible; the glass shows about 44 at a time.
- Drop process ids, queue ids and timestamps; they are noise on the glass and the record keeps the line.
- Levels: `error` when something failed that someone should fix, `warn` for refusals, probes and anything
  unusual, `info` for normal work, `debug` for chatter. Daemons that log probes at info should be raised
  to warn, with a sentence in `about` saying so.
- Mark a rule `probe = true` when the line is someone outside trying something (a refused login, a blocked
  connection, a scanner's request). Bursts of probes from one address become one alert.
