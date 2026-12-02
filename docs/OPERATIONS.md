# ALM operations

How the live install is set up, how to run things, and how to debug. For how the code works see `ARCHITECTURE.md`.

## Reference install

| Thing | Value |
|---|---|
| Host | Chromebook, Crostini container (Debian 12, x86_64) |
| Code | `~/code/alm` (git checkout) |
| Python | `.venv/` in the repo (created with `venv --without-pip` + get-pip because `python3-venv` is missing) |
| Service | systemd **user** unit `alm`, installed by `./install.sh --service` (renders `deploy/alm.service` to `~/.config/systemd/user/alm.service`); enabled; user linger is on, so it survives logout |
| Command | `main.py --web-only --port 8000`; the host and token come from `~/.config/alm/alm.env` (`ALM_COLLECTOR=myserver`, optional `ALM_TOKEN`, mode 600). Without a collector: `--ssh myserver --ssh-file myserver:/var/log/caddy/access.log:caddy:sudo` |
| URL | `http://localhost:8000/` (Crostini forwards the port to ChromeOS); screensaver view `http://localhost:8000/?screensaver=1` |
| History | `~/.local/share/alm/history.db` (SQLite, WAL, 7 days, capped at 5M rows (`--max-rows`)) |
| Watched host | `myserver` (Ubuntu server), ssh alias with key auth, user `ubuntu`; Caddy log read with `sudo -n tail` |
| Extension | `extension/` loaded unpacked in ChromeOS Chrome from "Linux files" (code > alm > extension) |


## Everyday commands

```
systemctl --user status alm              # is it up
systemctl --user restart alm             # after any Python change
journalctl --user -u alm -f              # engine stderr/stdout
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/     # expect 200
curl -s http://localhost:8000/api/state | head -c 400               # snapshot (add ?token= if set)
.venv/bin/pytest                          # full suite (several minutes)
.venv/bin/pytest tests/test_engine.py tests/test_playback.py -q     # fast logic tests
```

Reinstalling the unit after editing `deploy/alm.service` (the template; `@REPO@` is filled in by the installer): `./install.sh --service` (add `--no-start` to only write it). Settings edits need only `systemctl --user restart alm`. `./install.sh --check` diagnoses the chain, and `./install.sh --uninstall` removes the unit and keeps your data.

Systemd unit gotcha: comments must be on their own line (a trailing `# ...` after a setting is invalid). `KillMode=control-group` is deliberate: it kills the `ssh ... tail` children with the service, even after a hard kill.

## The demo on GitHub Pages (P10)

`python tools/build_pages.py` writes `pages/` (git-ignored, about 14 MB; the first run fetches Pyodide with `npm pack`
into `temp/pyodide`). Try it: `python -m http.server 8765 -d pages`, open <http://localhost:8765/>; the engine takes
a few seconds to start behind the "Starting the engine" screen. `.github/workflows/pages.yml` runs the fast tier,
builds and deploys on every push to `main`. One-time repo setting: Pages, Source "GitHub Actions". Nothing in the
live service, the collector or the extension is involved. `?hold` on the demo URL freezes the loading card at stage 2, for audits and screenshots. After a change to `web/` or `alm/`, rebuild; to add a
client action, only `alm/dispatch.py` changes.

## Running by hand (development)

```
.venv/bin/python main.py                                  # mock data, TUI + web on 127.0.0.1:8000
.venv/bin/python main.py --web-only --port 8001 --tail /tmp/alm.log      # a second instance on another port
python3 tools/fake_log.py /tmp/alm.log                   # feeds that file
.venv/bin/python main.py --web-only --journal             # local journald
.venv/bin/python main.py --web-only --no-history --ssh myserver   # live, nothing stored
```

Stop the service before binding port 8000 by hand, or use another port. A hand-run instance uses the **real** history DB unless you pass `--no-history` or `--db /tmp/x.db`.

## Flag reference (`main.py`)

| Flag | Default | Meaning |
|---|---|---|
| `--host` | 127.0.0.1 | bind address (warns if non-loopback without a token) |
| `--port` | 8000 | web port |
| `--no-web` / `--web-only` | | TUI only / no TUI |
| `--tail FILE` | | follow a local file (repeatable) |
| `--journal` | off | local journald |
| `--ssh HOST` | | remote journal + `/var/log/fail2ban.log` (repeatable) |
| `--ssh-file HOST:PATH:PARSER[:sudo]` | | one remote file; parsers `caddy`, `fail2ban`, `plain` |
| `--collector HOST` | `ALM_COLLECTOR` (comma separated) | sync from the collector on HOST |
| `--token` | `ALM_TOKEN` | shared secret for `/ws` and `/api/state` |
| `--db` | `~/.local/share/alm/history.db` | history file |
| `--no-history` | | no store, no timeline |
| `--keep-days` | 7 | retention |
| `--max-rows` | 5000000 | history row cap (about 1.5 GB), oldest dropped first |
| `--backfill HOURS` | 24 | first-run journal window, used only until a sync cursor exists; 0 = start from now |

With none of `--tail/--journal/--ssh/--ssh-file` the engine runs in **mock mode** (fake entries, no history).

## Collector on the watched host (optional, recommended)
Keeps the record on the server so the Chromebook is only a viewer. Install: `deploy/install-collector.sh myserver` (copies the `alm` package and the `alm_collector.py` entry point to `~/alm-collector`, installs a user unit, restarts it; `--remove` undoes it). Check: `ssh myserver 'systemctl --user status alm-collector; python3 ~/alm-collector/alm_collector.py status'`. Store: `~/.local/share/alm-collector/collector.db` on the host (override with `ALM_COLLECTOR_DB`). Switch the client by setting `ALM_COLLECTOR=myserver` in `~/.config/alm/alm.env`. The client's own history keeps working, and its cursor lives in `cursors` as `collector:myserver`. The collector needs `sudo -n tail` for a root-only log and `loginctl enable-linger` for its user. Redeploy after changing `alm_collector.py`, `tail.py` or `burst.py`. If the daemon dies while its store stays readable, the client logs `collector on HOST is not collecting`.

## Extension install and update

1. `chrome://extensions`, Developer mode on, Load unpacked, pick `extension/` from Linux files (if the picker cannot read it, copy the folder into My files; this was not needed so far).
2. After pulling or editing extension files, click the circular reload arrow on its card. The options page title shows the loaded version (currently v0.6.0).
3. Options: ALM address (`http://localhost:8000`), token if set, idle timeout in seconds (minimum 15), Enabled. **Test now** opens the saver, **Stop** closes it.
4. Pin the toolbar icon (puzzle-piece menu). Click it to switch the screensaver off while you watch something; a grey `off` badge shows while it is off. Click again to turn it on.

Checks that only the Chromebook can answer are in the checklist below.

## Checklist only the Chromebook can answer
| Check | Expected | If not |
|---|---|---|
| Options page shows an auto-lock delay | greater than your saver timeout | lower the timeout or raise auto-lock, else the lock screen wins and the saver never shows |
| Wait out the idle timeout | saver window goes fullscreen | check chrome://extensions service worker log |
| Screen stays on while the saver runs | no dim, no lock | `requestKeepAwake` may be blocked by admin policy |
| Swipe inward from a screen edge (or Escape) | saver closes | ChromeOS may claim edge swipes for its own gestures; note which edges |
| Move the mouse, click a drop | saver stays, drop is caught | |
| Lid closed with external monitor | still running | Settings > Device > Power: disable sleep on lid close |
| Stop the tunnel | "alm offline, retrying", recovers on its own | |

## Data notes
Caddy access lines are stored as sentences (`Safari on iPhone viewed / from 1.2.3.4`), not raw JSON; rows from before that cleanup were rewritten in place.

## Explanations (what an entry is and why it is there)
```
.venv/bin/python tools/explain.py todo      # unexplained kinds, most frequent first
.venv/bin/python tools/explain.py check new.json
.venv/bin/python tools/explain.py import new.json
.venv/bin/python tools/explain.py export    # needs ALM_MEDIA_DENY; public to knowledge/, private to ~/.config/alm/
```
The whole procedure, the limits and how to write a useful one: `docs/explaining.md`.

## Troubleshooting

| Symptom | First look | Likely cause / fix |
|---|---|---|
| Saver never appears | options page: auto-lock line | auto-lock is not later than the saver timeout; the lock screen wins. Lower the timeout or raise auto-lock. Also check the toolbar badge is not `off`. |
| Saver closes unexpectedly | options page **Recent activity** | read the reason: `closed by us: page asked {edge-swipe ...}` (a touch in the 24 px edge zone, coordinates included), `screen locked`, or `closed EXTERNALLY` (OS or user). |
| Saver reopens right after closing | activity log "idle state" lines | the idle detector was re-armed. Fixed in 0.3.0+; do not call `setDetectionInterval` without an interval change. |
| Page shows "alm offline, retrying" | `systemctl --user status alm` | service down or container asleep; the page reconnects by itself (backoff to 15 s). |
| No myserver entries, `alm` warn "lost myserver journal, retrying" | `ssh -o BatchMode=yes myserver true` | key or network problem. The follower retries with backoff up to 60 s. |
| No Caddy entries | `ssh myserver 'sudo -n tail -n 1 /var/log/caddy/access.log'` | needs passwordless sudo, or put the user in the `caddy` group and drop `:sudo` |
| Timeline buttons do nothing | startup flags | `--no-history`, or mock mode (history is off). |
| Timeline empty or sparse | `sqlite3 ~/.local/share/alm/history.db 'select count(*), datetime(min(t),"unixepoch") from entries'` | history too young, or sync not caught up yet (ssh down). Cursors: `select * from cursors`; delete a row to resync that source from the `--backfill` window. |
| Orphan `ssh ... tail` processes | `pgrep -af 'ssh.*tail'` | should not happen (children are reaped); if they do, the service was killed outside systemd. Kill them by hand. |
| Container restarted, nothing running | `systemctl --user status alm` | linger must be `yes` (`loginctl show-user $USER -p Linger`). |

Resetting history: stop the service, delete `history.db*` (all three files), start it. The next start syncs the last 24 h again. Do not delete it while the service runs.

## Data and privacy notes

- History holds raw log messages (including client IPs, usernames tried by scanners, request URLs) for 7 days on the Chromebook's disk.
- The web port is loopback-only by default. If you ever bind it elsewhere, set a token.
- The ssh follower uses `BatchMode=yes`, so it never prompts; it relies on key auth.
- The extension stores the ALM token (if any) in `chrome.storage.sync`, which syncs with the Google account.

## Conventions for whoever works on this next

- Git: small commits as work lands, plain messages, no attribution trailers.
- Tone: terse, opinionated, no em dashes in prose; verify by running things rather than assuming, and finish a chunk by saying what runs, how, and what is still unverified.
- Outward-facing or persistent actions (installing services, pushing, sharing) need the maintainer's OK.
- Update `DESIGN.md` when a behavior decision changes, `ARCHITECTURE.md` when structure changes, `docs/TODO.md` when work lands or is found.
