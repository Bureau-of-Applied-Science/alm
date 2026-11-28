# ALM: ambient log monitor

![Log entries drifting right to left across a dark screen: green info, amber warnings, red errors](docs/img/hero.webp)

Your logs, as ambient rain you can read. Entries drift right to left across a dedicated screen (a spare monitor, a tablet, a Chromebook screensaver) so a glance tells you whether your server is calm or under attack: a scanner hammering sshd, a ban landing, a deploy going sideways, a burst of 500s. Quiet traffic fades by; warnings and errors stand out. Touch one and it explains itself.

- **Glanceable.** Info drifts, warn glows amber, error burns orange-red. Floods are sampled, so the screen stays readable, and a repeat offender is raised as one loud entry instead of a thousand lines.
- **Self-explaining.** Tap any entry for what it is and why it is there, in plain language, from a shipped catalogue of about 200 kinds of log line.
- **Never misses a thing.** The record lives on your server. Close the laptop for the night, and the morning replay still has every event.
- **Replay on demand.** Play back the last 5 minutes to 24 hours as a short reel, or pick any moment from the week on the [timeline](#timeline).
- **Small.** Python, one process, SQLite, one HTML file. Reads journald, log files, fail2ban and Caddy over ssh.

## Timeline

Anything you missed is still there. ALM keeps 7 days of history, and you can look at it two ways.

**Find a moment.** Open the TP-1 tape (tap the control module at the lower right, then TAPE, or press `Y`). It shows the record drawn as density over time, one track per busy family, warnings and errors capping the bars, and the moments worth finding (bursts, lost links, gaps, rare errors, someone at the desk) marked on it. Zoom from 7 days to 15 minutes, drag the frame along the RECORD strip or go to a date and time. Tap a mark to play it, or drag across the tape to cue a stretch. Live rain carries on above while you look.

![The tape open under the live rain, with a stretch cued](docs/img/tape.webp)

A cue plays at half, normal or double speed (real time for short ranges), fast-forwarding through quiet. The head shows where it is, tapping inside the range seeks, and the box counts what the digest left out.

![The tape playing a cued stretch, the head sweeping across it](docs/img/tape-play.webp)

**Replay a window.** The 5m, 30m, 1h, 6h, 12h and 24h keys play that stretch back as a catch-up reel on warmer scanlines. It is a digest, not a transcript: errors go first, then warnings, then info.

![A 30-minute replay playing through, ending with the clock glitching away](docs/img/replay.webp)

The playback clock shows when each entry actually happened, how far through the window it is, and how many entries the digest skipped.

![The playback clock, zoomed](docs/img/clock-zoom.webp)

When the last replayed entry has drifted off, the clock breaks up and is gone:

![The clock glitching away, zoomed](docs/img/glitch.webp)

While a replay runs, live entries are hidden. Live warnings and errors are counted under `LIVE SINCE`; tap the counter to return to live and see them. **Hold** (or Space) freezes the screen, and resuming after 5 s or more replays everything that arrived, counting down to live. Coming back from away mode replays the warnings and errors since you left.

## Install

You need Linux (or a Chromebook with [Linux turned on](https://support.google.com/chromebook/answer/9145439)), Python 3.11 or newer, and `git`.

### 1. Download and try it

```
git clone https://github.com/Bureau-of-Applied-Science/alm.git
cd alm
./install.sh
.venv/bin/python main.py --demo --web-only
```

Open <http://localhost:8000/>. You are looking at invented traffic with a day of history, so every feature works and nothing real is read or stored. Ctrl+C stops it.

`./install.sh` creates a Python environment in `.venv` inside this folder and changes nothing else.

### 2. Choose what to watch

**This computer:**

```
./install.sh --service
```

Then edit `~/.config/alm/alm.env`, set `ALM_ARGS=--journal`, and run `systemctl --user restart alm`. To see system logs, your user needs to be in the `adm` or `systemd-journal` group.

**A server (recommended).** A small collector runs on the server and keeps the record there, so your screen can sleep or restart and miss nothing. The server needs Linux with systemd and Python 3.10 or newer.

First, make sure you can log in to the server with an ssh key. ALM never asks for a password. In the commands below, replace `myserver` with your server's ssh alias or `user@address`.

```
ssh-keygen -t ed25519                            # only if you have no key yet
ssh-copy-id myserver
ssh myserver 'sudo loginctl enable-linger $USER' # keeps the collector running after you log out
```

Then, from the `alm` folder:

```
deploy/install-collector.sh myserver             # installs the collector on the server
./install.sh --service --collector myserver      # runs ALM here and connects it
./install.sh --check                             # confirms ssh, collector and web page
```

Open <http://localhost:8000/>. ALM now starts by itself as a user service.

To read the server's journal, your user there needs to be in the `adm` or `systemd-journal` group. The collector also finds fail2ban and Caddy logs. To see what it would pick without changing anything, add `--dry-run`. To add another file, add `--file PATH:PARSER` (parsers: `caddy`, `fail2ban`, `plain`; append `:sudo` for a file only root can read, which needs passwordless sudo).

### Update or remove

```
git pull && ./install.sh                         # update
deploy/install-collector.sh myserver             # update the collector first, if you use one
systemctl --user restart alm

./install.sh --uninstall                         # remove the service (keeps settings and history)
deploy/install-collector.sh myserver --remove    # remove the collector (keeps its stored record)
```

If something is not working, run `./install.sh --check`.

## Using ALM

**Watch.** Green is routine, amber is a warning, orange-red is an error. Entries enter on the right and leave on the left at a steady pace. The shape before each entry says where it came from (▲ security, ● web, ◆ network, ■ system, ▬ jobs, ▼ data, ✚ mail, ○ anything else). Everything you operate lives in one small instrument at the lower right, the ALM-1 control module: its lamps say whether the link is up and whether you are live, held or away, and its counter holds warnings that arrived while you were not watching.

![The live view at full size](docs/img/live.webp)

**Inspect.** Tap an entry and it stops. The panel says what kind of line it is and why it is there, with this entry's address and path filled in. Tap outside or press Escape to let it drift on.

![An entry caught, with its explanation](docs/img/detail.webp)

![The explanation, zoomed](docs/img/detail-zoom.webp)

### Controls

Tap the module at the lower right (or press `M`). It has four banks, and folds itself away after a few seconds.

- **TRANSPORT:** hold, live, away, the replay windows and the tape.
- **LENS:** what reaches the screen. Entries below a lens's floor become faint ghosts, so a busy server still looks busy. You can mute, solo and set a floor per family or source.
- **GLASS:** four backgrounds and a dimmer.
- **LINK:** each source and how long since it last spoke.

![The control module, open](docs/img/module-zoom.webp)

| Key | Does |
|---|---|
| Space | hold and resume |
| `L` | next lens |
| `G` | next glass (background) |
| `T` | next replay window |
| `Y` | open the tape |
| `A` | away |
| Escape | fold the module |

While the tape is open its keys come first: `+`/`-` zoom, arrows pan, `[` `]` cue, `G` go to, `N` now, `L` live, Escape close.

Tap an entry to inspect it. **Trace** follows its address, user or path across every source, and **Replay its 24h** plays back just that. Tap outside, press Escape or **Let go** to let it drift on. A picture of your own for the G4 glass goes in `~/.config/alm/glass.webp` (or `.jpg`, `.png`, up to 8 MB).

### Terminal view

`.venv/bin/python main.py` runs ALM in the terminal. `t` cycles live and the replay windows, `p` pauses, `x` returns to live, `1`-`4` pick lenses. Add `--demo` or any source flag from below.

### Screensaver mode

`http://localhost:8000/?screensaver=1` shows the same screen with the cursor hidden when idle. Leave with Escape or a swipe inward from any screen edge. Add `&token=...` if you set a token.

## Chromebook screensaver

The included extension opens ALM fullscreen when the Chromebook goes idle and keeps the display awake until you dismiss it. Install ALM in the Linux container first (above); ChromeOS reaches it at `localhost:8000` with no extra setup.

1. In Chrome, open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and pick the `alm/extension` folder under **Linux files**. If the picker cannot read it, copy that folder into **My files** and pick the copy.
3. Open the extension's options. Set the ALM address (and token, if any) and the idle timeout, click **Save**, then **Test now**.
4. Make the idle timeout shorter than the Chromebook's auto-lock delay, which the options page shows. Otherwise the lock screen wins.

To switch it off for a while, click the ALM toolbar button (pin it from the puzzle-piece menu); a grey `off` badge shows it is disabled. After updating ALM, click the reload arrow on the extension's card. If the screensaver closes when it should not, **Recent activity** on the options page gives the reason.

If ALM runs on another machine, forward its port: `ssh -N -L 8000:127.0.0.1:8000 you@host`.

While the screensaver is up, ALM notes when it opened, the first input after a quiet spell, and how it was dismissed. These desk events appear only in timeline playback (source `desk`) and in **Recent activity**, never on the live screen. They can tell you something touched the machine and when, not who.

## Settings

The service reads `~/.config/alm/alm.env` (created from `deploy/alm.env.example`, mode 600, never overwritten):

```
ALM_COLLECTOR=myserver        # ssh alias of the server running the collector
ALM_ARGS=--journal            # extra main.py flags for sources that need no collector
ALM_TOKEN=change-me           # required if you listen beyond localhost
```

Hosts and secrets live only there, not in the unit file or the repo. Restart after editing: `systemctl --user restart alm`.

To view ALM from another device on your network, add `--host 0.0.0.0` to `ALM_ARGS`, set `ALM_TOKEN`, and open `http://HOST:8000/?token=...`. The connection is not encrypted, so use it only on a network you trust.

## Other ways to feed it

Use these as flags to `.venv/bin/python main.py`, or put them in `ALM_ARGS`. Add `--web-only` when running by hand without the terminal view. With no source at all, ALM shows made-up entries.

| Flag | Watches |
|---|---|
| `--journal` | this machine's journal |
| `--tail /var/log/app.log` | a log file (repeatable) |
| `--collector myserver` | a server running the collector (repeatable) |
| `--ssh myserver` | a server's journal and fail2ban log over ssh, nothing installed there |
| `--ssh-file myserver:/path/access.log:caddy:sudo` | one file on a server; parsers `caddy`, `fail2ban`, `plain` |

- `--ssh` needs key login and a user in `adm` or `systemd-journal`. It picks up where it left off after sleep or a dropped link, and warns while the link is down. `:sudo` runs `sudo -n tail`, so it needs passwordless sudo; giving your user the file's group is tighter. Paths containing `:` are not supported.
- `--tail` understands JSON lines with `level`, `source` and `message`, or `[HH:MM:SS] LEVEL source message`. Anything else shows as info.
- Routine entries are rate-limited so floods stay readable; warnings and errors always get through.
- History is stored in `~/.local/share/alm/history.db` (`--db`) for 7 days (`--keep-days`). The first run loads the last 24 hours (`--backfill HOURS`). `--no-history` turns history and the timeline off.

### Adding a log source

Most sources are one TOML file of patterns in `feeds/`, no code. [docs/adding-a-feed.md](docs/adding-a-feed.md) is written so that a person or an AI assistant can follow it alone. `.venv/bin/python -m alm feed check NAME` says whether it is ready.

## For developers

[ARCHITECTURE.md](ARCHITECTURE.md) is the map of the code and [DESIGN.md](DESIGN.md) the product spec.

### Tests

```
./install.sh --dev && .venv/bin/playwright install chromium
.venv/bin/pytest
```
Engine (fake clock), parsers, a real browser against a real server, and the extension loaded into real Chromium. Real `chrome.idle` transitions are simulated through the extension's message hook.

### Regenerating the media

The pictures and animations in this file come from `tools/screenshots.py`, so they can be redone after any UI change with one command and cannot leak anything real:

```
./install.sh --dev && .venv/bin/playwright install chromium     # once
.venv/bin/python tools/screenshots.py                           # about five minutes, writes docs/img/
.venv/bin/python tools/screenshots.py --only hero,detail        # just some of them (hero, detail, tape, replay)
```

Generic leaks (`/home/`, `/Users/`, `ubuntu@`) always abort; add your own host and user names with `ALM_MEDIA_DENY=myhost,myname` (comma separated) so a stray one can never reach an image. It starts `main.py --demo` (invented data from `demo.py`, seeded so every run looks the same) in memory, drives it with headless Chromium, and checks the page text before every capture: any IP address outside the documentation ranges, or a name on its denylist, aborts the run. Look at the images before committing them. To change what the demo shows, edit the scenarios in `demo.py` (a day of baseline noise plus three incidents); to add a capture, add a step to `main_async` in `tools/screenshots.py`. The replay is recorded in real time, which is why the run is slow.

## License

MIT. See [LICENSE](LICENSE).
