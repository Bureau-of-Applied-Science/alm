# Explaining log entries

How to write the text the inspect view shows under a caught entry (DESIGN 5.8). One explanation covers one
**kind** of entry (its signature, `alm/explain.py`). This file is enough to do a pass from a fresh start.

## A pass

```
export ALM_MEDIA_DENY=myserver,mysite,myname          # your real host, site and user names
.venv/bin/python tools/explain.py todo                # most frequent unexplained kinds (--limit 50 --min 3)
# write new.json (format below)
.venv/bin/python tools/explain.py check new.json
python3 -c 'import sqlite3,os; a=sqlite3.connect(os.path.expanduser("~/.local/share/alm/history.db")); b=sqlite3.connect(os.path.expanduser("~/.local/share/alm/history.db.pre-explain")); a.backup(b)'
.venv/bin/python tools/explain.py import new.json     # the running service picks it up at once
.venv/bin/python tools/explain.py export              # public to knowledge/, private to ~/.config/alm/
git diff knowledge/explanations.json                  # read it: this repo is public
.venv/bin/pytest tests/test_explain.py tests/test_public.py
.venv/bin/pytest -m browser tests/test_legibility.py -k explanation
git commit knowledge/explanations.json
```

## What to write

A JSON list. Take `sig`, `source` and the placeholder names from `todo`.

```json
[{"sig": "sshd|Invalid user <user> from <ip> port <n>", "source": "sshd", "category": "SSH",
  "title": "Login attempt for a missing account",
  "what": "{ip} tried to log in as '{user}', which is not an account on this machine.",
  "why": "Bots cycle through names like admin. It cannot succeed. Repeats get the address banned."}]
```

| Field | Limit | Answers |
|---|---|---|
| `title` | 44 | The event in a few words. One line on screen. |
| `what` | 120 | What happened, using this entry's values. |
| `why` | 180 | Why it appears, whether to care, and what to check if so. |
| `category` | | One of: Admin, ALM, Apps, Desk, Fail2ban, Firewall, Scheduler, Sessions, SSH, System, Tailscale, Web |
| `by` | | `claude` (default), your name, or `local` to keep it out of the repo |

Limits count the stored text. They keep the view from scrolling on a 1366x650 screen under a long log line.
A filled value longer than 48 characters is cut. `{name}` takes the value from the entry; a second value of
the same sort is `{name2}`.

## What makes one useful

- **Give a verdict.** The reader wants to know "do I care?". Say routine, or say what would make it matter.
- **Name the check** when there is one: `docker ps`, `tailscale status`.
- **Do not trust the level.** Plenty of `warn` and `error` lines are harmless; say so. Plenty of `info`
  lines mean the machine rebooted; say that.
- **Read the neighbours.** Look at the entries a few seconds either side before writing: they show the cause
  (a reboot, a deploy, one scanner).
- **Do not repeat the log line** in other words.
- **Claim only what the log shows.** Nothing about this server that the entry cannot know. Say "likely" when
  it is a judgment. If you cannot find out what something is, say that rather than guess.
- Plain words, no em dashes. "The server", never its name.

## Which kinds are worth it

Stop at kinds seen fewer than 3 times: most of the tail is one-off boot lines. Prefer, in order: frequent
kinds, any warn or error, and the siblings of one event (a container stopping prints a dozen kinds).

If one event shows up as many kinds differing only in a name or an ID, fix `signature()` in `alm/explain.py`
(add a test) before writing anything. Changing a signature orphans stored explanations for the old one:
re-key or delete those, in the database and the files.

Entries from pattern feeds (`feeds/`) carry their own explanation on the rule; `todo` skips them
(`docs/adding-a-feed.md`).

## Where they are kept

| Place | Holds | In git |
|---|---|---|
| `history.db`, table `explanations` | all of them; what the screen reads; never pruned | no |
| `knowledge/explanations.json` | public ones | yes |
| `~/.config/alm/explanations.json` | private ones (backup, reloaded at start) | no |

`export` calls a record private when it is marked `by: local`, holds a public address outside the
documentation ranges, a home directory path, or a word from `ALM_MEDIA_DENY`. It cannot know that an app
name or a habit of yours is private: mark those `local`.

At start the service adds any record from the two files that the database lacks. It never overwrites, so an
improved text reaches an existing database only through `import`.
