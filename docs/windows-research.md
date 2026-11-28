# ALM on Windows: research and plan

Status: research, nothing implemented. Written 2026-11-25. The direction it serves is `docs/PLAN.md` (sections 3 and
10); this file keeps the evidence and the Windows-only details. Every claim is tagged **verified** (read in
the code or in a source linked below), **reported** (a secondary source says so, not tested) or **unknown**
(needs a spike on a real Windows machine). Do not promote a tag without evidence.

Goal: the same engine and the same `web/index.html` on Windows, with the Chrome extension acting as the
control surface (idle trigger, keep-awake, and start/stop/status of the engine). Not a true `.scr`.

## 1. What carries over unchanged

| Piece | Why | Tag |
|---|---|---|
| `web/index.html` | Plain web page; mouse gestures use pointer events. Screensaver exit is an inward drag from any edge (mouse-drag included) or Escape; plain mouse movement and clicks do not leave (`web/index.html`, "screensaver exit"). | verified |
| Extension flow | Uses only `idle`, `power`, `storage`; it never closes on `active`, so the saver keeps full mouse control until the page asks to dismiss. | verified (code) |
| Engine, history, playback, burst | Pure Python, SQLite, asyncio. No `fcntl`, `pwd`, `os.fork`, `killpg`, `add_signal_handler` in the client path (only `alm_collector.py`, which runs on the server). | verified (grep) |
| Event loop | `main.py` runs uvicorn as a task inside `asyncio.run`, so the default loop applies. Since Python 3.8 that is Proactor on Windows, which supports subprocesses. Nothing forces a Selector loop. | verified (code) + [Python docs](https://docs.python.org/3.11/library/asyncio-platforms.html) |
| Record keeping | The collector on the server keeps the record; the client only streams from a cursor. Laptop sleep on Windows is the same problem already solved. | verified |

## 2. What breaks or differs

1. **ssh multiplexing.** `tail.py` `SSH_OPTS` sets `ControlMaster/ControlPath/ControlPersist`. Windows OpenSSH
   does not multiplex: it accepts the options and makes no master (reported; tracked upstream as
   PowerShell/Win32-OpenSSH #405, status not checked). See
   [StackHarbor](https://stackharbor.com/en/knowledge-base/ssh-connection-multiplexing-controlmaster/),
   [Lima PR 4275](https://github.com/lima-vm/lima/pull/4275).
   Impact is small: in collector mode there is **one** ssh channel per host (`tail_collector`, "One ssh
   channel carries the lot"); multiplexing only mattered for the legacy `--ssh` mode with four followers.
   Decision: on `win32` omit the three Control options and support collector mode only. Reconnect backoff
   already exists in `follow_command`.
2. **Paths.** `main.py default_db` uses `XDG_DATA_HOME` / `~/.local/share`; `tail.py _CTL_DIR` uses
   `XDG_RUNTIME_DIR`. Windows falls back to `%LOCALAPPDATA%\alm` (data) and `%APPDATA%\alm` (settings).
3. **Settings file.** systemd's `EnvironmentFile` reads `alm.env`; Windows has no equivalent. The Windows
   launcher must parse `KEY=VALUE` lines itself (same file format, new location).
4. **Service.** No systemd. Options: Startup-folder shortcut, or a Task Scheduler "at logon" task via
   `schtasks`. Both run in the user session (needed: Chrome is per-user). Task Scheduler gives restart on
   failure and no console window with `pythonw.exe`. unknown: pythonw and asyncio subprocess pipes (the ssh
   child) behave, since pythonw has no stdio. Test it.
5. **TUI.** Always run `--web-only` on Windows. Textual is imported at top of `main.py`; confirm the import
   alone is harmless there (unknown) or make it lazy.
6. **ssh client availability.** OpenSSH client is an optional Windows feature (preinstalled on current
   Windows 10/11, reported). Key auth with `BatchMode=yes` needs an unencrypted key or a running ssh-agent
   service, which is disabled by default (reported). Document and have `doctor` check it.
7. **Tests.** Several tests assume POSIX tools or spawn the collector locally (`tests/test_collector.py`,
   `test_tail.py`, `test_install.py` drives `install.sh`). They need `skipif(win32)` or a Windows variant.
8. **Two Windows screensaver/lock layers.** If Windows' own screensaver or "require sign-in" timer fires
   before the extension's timeout, `chrome.idle` reports `locked` and ALM never shows (same trap as
   ChromeOS auto-lock). `chrome.idle.getAutoLockDelay()` is ChromeOS-only
   ([idle docs](https://developer.chrome.com/docs/extensions/reference/api/idle)), so the options page needs
   a platform guard and cannot show the Windows delay.

## 3. Keep-awake on Windows

Chromium's Windows power blocker maps `display` to `ES_DISPLAY_REQUIRED` and `system` to `ES_SYSTEM_REQUIRED`
via `SetThreadExecutionState` (reported, from old `power_save_blocker_win.cc`;
[source](https://chromium.googlesource.com/chromium/src/+/87cd0848a0d1453e7553a72b0686d42fabf8ff3a/device/power_save_blocker/power_save_blocker_win.cc)).
Microsoft documents `ES_DISPLAY_REQUIRED` as resetting the display idle timer
([docs](https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-setthreadexecutionstate)).
**Unknown**: whether it also holds off Windows' own screensaver and the inactivity lock policy. Microsoft
says it cannot stop a user-initiated sleep. This is the Windows twin of the ChromeOS item in `docs/OPERATIONS.md`
that only hardware can verify. Spike S2.

## 4. Native messaging (the "manage from the extension" part)

Facts from the [Chrome docs](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging)
and [Eric Lawrence's note on host launching](https://textslashplain.com/2023/03/16/improving-native-message-host-reliability-on-windows/):

- Host registered at `HKCU\Software\Google\Chrome\NativeMessagingHosts\<name>`, default value = full path to a
  manifest JSON (per user, no admin). Manifest `path` may be relative to the manifest on Windows. Fields:
  `name`, `description`, `path`, `type: "stdio"`, `allowed_origins` (exact extension IDs, no wildcards). (verified, docs)
- Chrome starts the host with its working directory set to the host binary's folder. Messages: host to Chrome
  max 1 MB, Chrome to host max 64 MiB. (verified, docs)
- Non-`.exe` hosts (a `.bat`/`.cmd`, a Python script) are launched through `cmd.exe`. Direct launch of `.exe`
  hosts shipped behind a flag and a policy (`NativeHostsExecutablesLaunchDirectly`), not necessarily default. (reported)
- **Chrome may call `TerminateProcess` on the host about two seconds after the pipes close.** Hosts must not
  depend on their process tree and must expect to be killed. A host that must outlive the browser should
  start a separate process. (reported, Lawrence)
- `sendNativeMessage` starts a fresh host per call and uses only the first reply; `connectNative` keeps the
  host until the port closes. A live `connectNative` port keeps an MV3 service worker alive since Chrome 105,
  but forum reports are mixed on reliability ([lifecycle docs](https://developer.chrome.com/docs/extensions/develop/concepts/service-workers/lifecycle)).
- ChromeOS: not confirmed either way in the docs I could read. The extension must feature-detect
  (`chrome.runtime.connectNative` present and the permission granted) instead of assuming. (unknown)

Design consequences:

1. **The engine never depends on the host.** It starts at logon (section 2.4) and the extension talks to it
   over HTTP/WebSocket as today. This preserves the invariant that the engine owns state.
2. **The host is one-shot.** Use `sendNativeMessage` with commands `status`, `start`, `stop`,
   `autostart on|off`, `version`. No long-lived port, so no service-worker keepalive, and no reliance on how
   long Chrome lets a host live. `start` spawns the engine detached (`DETACHED_PROCESS |
   CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`, plus `CREATE_BREAKAWAY_FROM_JOB` tried first and dropped on
   failure) and exits. A pid file in the data dir tracks it.
3. **`nativeMessaging` is an optional permission**, requested from the options page only when
   `navigator.userAgent` says Windows. The Chromebook install keeps its current permission set and prompt.
4. **Extension ID must be stable** for `allowed_origins`: add a fixed `key` to `manifest.json` (or use the
   Web Store ID later). Without it the ID changes per unpacked load path. (reported, standard practice; confirm)
5. **Status without the host**: the options page can probe `http://127.0.0.1:8000/api/state`; the host is only
   needed to start, stop, and toggle autostart.
6. **Security**: the host accepts only the fixed command set, takes no paths or argv from the extension, and
   never echoes the token. `allowed_origins` is the only gate, so keep it to our one ID.

## 5. Phases

Each phase ships on its own and leaves the Chromebook install untouched.

- **P0, spikes on a real Windows machine** (cannot be done from here; list is the acceptance gate for P1+):
  - S1 `ssh <host> python3 ~/alm-collector/alm_collector.py stream` from Windows PowerShell with key auth; sleep/wake reconnect.
  - S2 `chrome.idle` fires at the configured timeout; `chrome.power.requestKeepAwake('display')` blocks the
    display-off timer, Windows screensaver and lock-on-idle (test each separately).
  - S3 a stub host via `sendNativeMessage`: `.bat` to `python host.py` (cmd.exe path) vs a PyInstaller `.exe`;
    hidden console, stdout framing intact, detached child survives the host exit and Chrome closing.
  - S4 fullscreen `chrome.windows.create` hides the taskbar; edge-drag and Escape dismissal work with a mouse;
    multi-monitor behaviour.
  - S5 `pythonw.exe` running the engine with an ssh child under Task Scheduler.
- **P1, engine portability**: platform-aware paths and ssh options, env-file loader, lazy TUI import,
  `skipif(win32)` where needed, and a `windows-latest` CI job running the fast test set (the remote is on
  GitHub, so CI is the only way to test Windows from here; adding it is a push, so ask first).
- **P2, install**: `install.ps1` mirroring `install.sh` (`-Service`, `-Check`, `-Uninstall`): venv, settings
  file, Task Scheduler entry, doctor checks (ssh client, agent, port, collector reachable). Tests like `tests/test_install.py`.
- **P3, extension control**: host + registration (written by `install.ps1`, HKCU only), optional permission,
  options-page section (status, start, stop, autostart), platform guard on the auto-lock line, fixed `key`.
- **P4, optional**: single-file packaging (PyInstaller or an embeddable Python bundle). PyInstaller
  binaries are often flagged by antivirus (reported); only do this if "install Python" is unacceptable.

## 6. Confidence

| Area | Confidence | Why |
|---|---|---|
| Web UI and extension flow work on Windows | high | standard Chromium APIs, no platform code |
| Engine runs on Windows after P1 | medium-high | code audit clean, but never run there |
| Dropping multiplexing is safe | high | collector mode is one channel |
| Native-messaging control via one-shot host | medium | docs clear, launch/teardown behaviour is version-dependent, needs S3 |
| Keep-awake stops Windows screensaver and lock | low | not documented, needs S2 |
| Detached engine survives host/Chrome exit | medium | no job object reported for Chromium, needs S3 |
| `.scr` alternative | not pursued | adds nothing the extension lacks; lock-desktop behaviour unknown |

## 7. Open questions

1. Is a Windows machine available for the P0 spikes (and is Chrome or Edge the target)?
2. Is "install Python and a venv" acceptable, or must it be a single installer?
