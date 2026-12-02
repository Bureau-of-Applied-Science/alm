# ALM: ambient log monitor

**Your logs, as rain you can read from across the room.**

ALM turns a spare screen into a live window on your server. Log lines drift past: green when all is well, amber for trouble brewing, orange-red when something breaks. No dashboard to build and no query language. You look up, and you know.

![Log lines drifting right to left on a dark screen: routine ones in green, warnings in amber, errors in orange-red](docs/img/hero.webp)

<p align="center">
<a href="#try-it-in-a-minute"><b>Try it</b></a> ·
<a href="#rewind-to-any-moment">Timeline</a> ·
<a href="#touch-a-line-learn-what-it-means">Explanations</a> ·
<a href="#install">Install</a> ·
<a href="#chromebook-screensaver">Chromebook screensaver</a>
</p>

- **Read it at a glance.** Colour shows severity and a shape shows the family (security, web, network, system, jobs and more). Heavy routine traffic is sampled so the screen stays readable. Warnings and errors always get through.
- **Spot the attacker.** An address that hammers your server is called out as its own loud entry.
- **Understand any line.** Tap it for a plain-language explanation of what happened and why.
- **Rewind.** Replay the last 5 minutes or 24 hours as a short reel, or pick any moment from the past week.
- **Sleep without gaps.** A small collector keeps the record on your server, so the morning replay includes the night.
- **Keep it yours.** Self-hosted, no account, no cloud, no telemetry. It reaches your server over your own ssh key and listens only on your machine unless you say otherwise.

Works with journald, sshd, the ufw firewall, fail2ban, Caddy, Postfix and plain or JSON log files. [Adding another](docs/adding-a-feed.md) usually takes one text file.

## Try it in a minute

**In a browser, nothing to install:** the [live demo](https://bureau-of-applied-science.github.io/alm/) runs the real engine in your browser on invented data, tape included. The first load downloads about 7 MB and takes a few seconds.

Or on your own machine:

No server and no setup needed. On Linux, or a Chromebook with [Linux turned on](https://support.google.com/chromebook/answer/9145439), with Python 3.11+ and `git`:

```
git clone https://github.com/Bureau-of-Applied-Science/alm.git
cd alm
./install.sh
.venv/bin/python main.py --demo --web-only
```

Open <http://localhost:8000/>. This is invented traffic with a day of history, including a few incidents to find. Nothing real is read or stored. `./install.sh` only creates `.venv` inside the folder. Ctrl+C stops the demo, and deleting the folder removes it.

## Rewind to any moment

*Something happened at 3 a.m. Find it in a few taps.*

Open the tape (tap the control box at the lower right, then **TAPE**, or press `Y`). Your history appears as activity over time, one track per kind of source, with bursts, dropped connections, gaps and rare errors already marked. The marks run in a row under the tape that moves with you; swipe it to travel, tap a mark to play it, or drag across the tape to choose a stretch. Zoom from 7 days down to 15 minutes. The live screen keeps running above.

![The timeline tape open below the live screen: a day of activity in four tracks, two bursts marked, and a two-hour stretch selected](docs/img/tape.webp)

Playback runs at half, normal or double speed and skips through the quiet parts:

![The selected stretch playing, with the playhead sweeping across the tape](docs/img/tape-play.webp)

In a hurry? Tap **5m**, **30m**, **1h**, **6h**, **12h** or **24h** to get a highlight reel of that window, errors first. A clock shows when each line really happened.

![A 30-minute replay: the clock appears, past entries drift by, and the clock glitches away at the end](docs/img/replay.webp)

## Touch a line, learn what it means

`Invalid user test from 192.0.2.170` tells you little if you don't run servers all day. Tap it. ALM stops the line and says what happened and why you are seeing it, from a built-in catalogue of nearly 200 kinds of log line.

![A caught warning with its explanation: a login attempt as an account that does not exist, why bots do this, and a button to trace the address](docs/img/detail.webp)

Press **Trace** to follow that address, user or path across every source, then replay its last 24 hours.

## Tune it from one corner

Everything lives in a small control box at the lower right. Tap it, or press `M`.

![The control box open: replay keys, four lenses with a fader per family, four backgrounds, and connection status](docs/img/module-zoom.webp)

- **Transport:** hold the screen, go back to live, mark yourself away, replay, or open the tape. Come back from a hold or from away and ALM replays what you missed.
- **Lens:** decide what stands out. Filtered lines fade to faint ghosts, so a busy server still looks busy. Mute or solo any source.
- **Glass:** four backgrounds and a dimmer. For the fourth, save your own picture as `~/.config/alm/glass.webp` (or `.jpg`, `.png`, up to 8 MB).
- **Link:** each connection and how long since it last spoke.

<details>
<summary><b>Keyboard shortcuts</b></summary>

| Key | Does |
|---|---|
| Space | hold and resume |
| `M` | open the control box |
| `L` | next lens |
| `G` | next background |
| `T` | next replay window |
| `Y` | open the tape |
| `A` | away |
| Escape | close or let go |

While the tape is open: `+` and `-` zoom, arrows pan, `[` and `]` select, `G` goes to a time, `N` to now, `L` to live, Escape closes.

</details>

## How it works

```mermaid
flowchart LR
    subgraph server [Your server]
        logs[logs] --> collector[ALM collector<br>keeps the record]
    end
    subgraph here [Your computer]
        alm[ALM<br>local history]
        alm --> web[Browser or screensaver]
    end
    collector -- ssh --> alm
```

The collector is optional. ALM can also watch the computer it runs on, read local files, or follow a server over ssh with nothing installed there. It is plain Python and SQLite, with no database server and no build step.

## Install

First [try the demo](#try-it-in-a-minute), which downloads ALM. Run the commands below from the `alm` folder, then pick **one** of these.

### Watch a server (recommended)

You need ssh access to a Linux server with systemd and Python 3.10+. Replace `myserver` with its ssh alias or `user@address`.

**1. Prepare the server** (once). ALM logs in with an ssh key and never asks for a password.

```
ssh-keygen -t ed25519                                          # only if you have no key yet
ssh-copy-id myserver
ssh -t myserver 'sudo usermod -aG systemd-journal $USER'       # lets you read the system log
ssh -t myserver 'sudo loginctl enable-linger $USER'            # keeps the collector running after logout
```

**2. Install and connect.**

```
deploy/install-collector.sh myserver             # installs the collector on the server
./install.sh --service --collector myserver      # runs ALM here, now and at startup
./install.sh --check                             # confirms ssh, collector and web page
```

Open <http://localhost:8000/>. That's it. If no system log lines appear, reboot the server once so the new group membership takes effect.

The collector picks up the journal, fail2ban and Caddy logs by itself. Add `--dry-run` to preview without changing anything (it does not search for files), or `--file PATH:PARSER` to add a file (parsers: `caddy`, `fail2ban`, `plain`; add `:sudo` for a root-only file, which needs passwordless sudo).

### Watch this computer

```
./install.sh --service
```

Then set `ALM_ARGS=--journal` in `~/.config/alm/alm.env` and run `systemctl --user restart alm`. Open <http://localhost:8000/>. To see system logs, your user needs to be in the `adm` or `systemd-journal` group.

### Update or remove

```
git pull && ./install.sh                         # update
deploy/install-collector.sh myserver             # update the collector (repeat any --file flags)
systemctl --user restart alm

./install.sh --uninstall                         # remove the service (keeps settings and history)
deploy/install-collector.sh myserver --remove    # remove the collector (keeps its record)
```

Something not working? `./install.sh --check` says what.

## Other ways to view it

### In the terminal

`.venv/bin/python main.py` runs ALM in the terminal. `t` cycles live and the replay windows, `p` pauses, `x` returns to live, `1`-`4` pick lenses. Add `--demo` or any [source flag](#sources).

### As a screensaver in any browser

`http://localhost:8000/?screensaver=1` shows the same screen with the cursor hidden when idle. Leave with Escape or a swipe inward from any screen edge. Add `&token=...` if you set a token.

## Chromebook screensaver

The included extension opens ALM fullscreen when the Chromebook goes idle and keeps the display awake until you dismiss it. Install ALM in the Linux container first (above); ChromeOS reaches it at `localhost:8000` with no extra setup.

1. In Chrome, open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and pick the `alm/extension` folder under **Linux files**. If the picker cannot read it, copy that folder into **My files** and pick the copy.
3. Open the extension's options. Set the ALM address (and token, if any) and the idle timeout, click **Save**, then **Test now**. The same page can make the control menu close by itself (off unless you tick it).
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

## Sources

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
- History is stored in `~/.local/share/alm/history.db` (`--db`) for 7 days (`--keep-days`); the collector keeps 14 days on the server. The first run loads the last 24 hours (`--backfill HOURS`). `--no-history` turns history and the timeline off.

### Adding a log source

Most sources are one TOML file of patterns in `feeds/`, no code. [docs/adding-a-feed.md](docs/adding-a-feed.md) is written so that a person or an AI assistant can follow it alone. `.venv/bin/python -m alm feed check NAME` says whether it is ready.

## For developers

Issues and pull requests are welcome. [ARCHITECTURE.md](ARCHITECTURE.md) is the map of the code and [DESIGN.md](DESIGN.md) the product spec.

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
