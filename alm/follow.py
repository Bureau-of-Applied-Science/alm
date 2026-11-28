"""Transports: how lines reach a feed. Following a local file (`tail_file`), the local or a remote journal,
remote files over ssh, and the general long-lived command follower (`follow_command`) with backoff, cursor
sync and child reaping. Parsing is not done here: lines go to the feed that owns them (alm/feed.py).

Standard library only: the collector imports this.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import tempfile
import time

from alm import feed
from alm.entry import Context, Entry, as_entry, own_entry
from alm.feed import route
from alm.feeds import journal, plain


async def tail_file(engine: RainEngine, path: str, from_start: bool = False) -> None:
    pos = 0 if from_start else (os.path.getsize(path) if os.path.exists(path) else 0)
    buf = ""
    engine.link_seen("local")                    # a local file is there or it is not; it has no heartbeat
    while True:
        try:
            size = os.path.getsize(path)
            if size < pos:       # truncated / rotated
                pos = 0
            if size > pos:
                with open(path, "r", errors="replace") as f:
                    f.seek(pos)
                    buf += f.read()
                    pos = f.tell()
                *lines, buf = buf.split("\n")
                for ln in lines:
                    if ln.strip():
                        engine.ingest_entry(plain.parse(ln, Context(path=path)))
        except FileNotFoundError:
            pos = 0
        await asyncio.sleep(0.2)


def parse_journal(line: str, ctx: Context | None = None) -> Entry | None:
    """One `journalctl -o json` record -> an entry from the feed that claims it (alm/feed.py `route`), or None."""
    try:
        d = json.loads(line)
    except ValueError:
        return None
    generic = journal.generic(d)
    if generic is None:
        return None
    return route(generic).parse_record(d, generic, ctx or Context())



# One shared connection per host (ControlMaster): every follower is a channel on it. The server rate-limits
# new ssh connections (ufw LIMIT, MaxStartups), so a reconnect storm of four fresh logins after a laptop wake
# would get refused and could even earn a fail2ban ban. The master dies with the service (KillMode=control-group).
_CTL_DIR = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
SSH_OPTS = ["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            "-o", "ControlMaster=auto", "-o", f"ControlPath={_CTL_DIR}/alm-ssh-%C", "-o", "ControlPersist=60"]


async def _reap(proc) -> None:
    """Stop a child we started. Without this an ssh/tail child outlives the engine."""
    if proc is not None and proc.returncode is None:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), 3)
        except (ProcessLookupError, asyncio.TimeoutError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass


LIVE_WINDOW_S = 60.0             # an entry older than this on arrival is sync (history only), not live
FILE_SYNC_LINES = 20000          # remote files have no --since: re-read this many trailing lines and filter by time
CURSOR_RE = re.compile(r'"__CURSOR"\s*:\s*"([^"]+)"')


def journal_cursor(text: str, rec) -> str | None:
    m = CURSOR_RE.search(text)
    return m.group(1) if m else None


def time_cursor(text: str, rec) -> str | None:
    ts = rec.t if rec else None
    return repr(float(ts)) if isinstance(ts, (int, float)) else None


async def follow_command(engine: RainEngine, argv, parse, label: str, *, key: str | None = None,
                         cursor_of=None, resume: str = "cursor", prepare=None, link: str | None = None,
                         heartbeat: bool = False) -> None:
    """Run a long-lived command, feed each stdout line through `parse` into the engine, and
    restart it with backoff when it dies. Disconnects surface as a warn from source "alm".
    The child is always terminated when this task is cancelled or the engine shuts down.

    Sync: with `key` and a history, the position reached is stored (`cursor_of(text, rec)` -> str) in the same
    flush as the entries, and `argv` may be a callable taking the stored cursor (or None) so every (re)start
    resumes where the last one stopped. Whatever the outage missed arrives first and is older than
    LIVE_WINDOW_S, so it goes to history only; only fresh entries are shown. resume="time" additionally drops
    records at or before the stored epoch (for `tail`, which cannot resume by itself)."""
    delay, announced = 2.0, False
    lost_at = None
    hist = engine.history if key else None
    if link:
        engine.link_open(link, heartbeat)
    while True:
        started = time.monotonic()
        proc = None
        lines = 0
        cur = hist.get_cursor(key) if hist else None
        try:
            if prepare is not None:
                await prepare()
            args = argv(cur) if callable(argv) else argv
            proc = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=1 << 20)
            assert proc.stdout is not None
            async for raw in proc.stdout:
                lines += 1
                if link:
                    engine.link_seen(link)
                if lost_at is not None:                        # the first line after a loss: a landmark, never live
                    engine.record_entry(own_entry("info", f"{label} is back", "alm:back", link=link or label))
                    lost_at = None
                text = raw.decode("utf-8", "replace")
                rec = as_entry(parse(text))
                ts = rec.t if rec else None
                numeric = isinstance(ts, (int, float))
                if hist and resume == "time" and cur and numeric and ts <= float(cur):
                    continue                                   # already have it
                if rec:
                    if rec.quiet or (numeric and ts < time.time() - LIVE_WINDOW_S):
                        engine.record_entry(rec)
                    else:
                        engine.ingest_entry(rec)
                if hist and cursor_of:
                    c = cursor_of(text, rec)
                    if c:
                        hist.set_cursor(key, c)
            await proc.wait()
            if hist and cur and lines == 0 and proc.returncode not in (0, 255, None) and resume == "cursor":
                hist.set_cursor(key, None)       # the journal no longer knows our cursor (vacuumed): start over
        except OSError:
            pass
        finally:
            await asyncio.shield(_reap(proc))
        if time.monotonic() - started > 30:      # it was healthy for a while: reset backoff
            delay, announced = 2.0, False
        if link:
            engine.link_lost(link)
        if not announced:
            engine.ingest_entry(own_entry("warn", f"lost {label}, retrying", "alm:lost", link=link or label))
            announced = True
            lost_at = time.time()
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60.0)


def journal_argv(hours: float, remote: bool):
    """journalctl that resumes after a stored cursor, else loads `hours` back, else starts at now; then follows."""
    def build(cur: str | None) -> list[str]:
        if cur:
            pos = ["--after-cursor", cur]
        elif hours > 0:
            pos = ["--since", f"{hours:g} hours ago"]
        else:
            pos = ["-n", "0"]
        return ["journalctl", "-f", "-o", "json", *pos]
    return build


async def tail_journal(engine: RainEngine, extra_args: list[str] | None = None, backfill_hours: float = 0) -> None:
    """Follow the local journald, resuming from the stored cursor."""
    build = journal_argv(backfill_hours if engine.history else 0, False)
    await follow_command(engine, lambda cur: build(cur) + list(extra_args or []), parse_journal, "local journal",
                         key="journal:local", cursor_of=journal_cursor, link="local")


def ssh_argv(host: str, remote_cmd: str) -> list[str]:
    return ["ssh", *SSH_OPTS, host, remote_cmd]


async def tail_ssh_journal(engine: RainEngine, host: str, backfill_hours: float = 0) -> None:
    build = journal_argv(backfill_hours if engine.history else 0, True)
    await follow_command(engine, lambda cur: ssh_argv(host, shlex.join(build(cur))), parse_journal,
                         f"{host} journal", key=f"journal:{host}", cursor_of=journal_cursor, link=host)


async def host_tz_offset(host: str) -> float | None:
    """The host's offset from UTC in seconds (`date +%z` over ssh), for feeds whose logs stamp local time."""
    try:
        p = await asyncio.create_subprocess_exec(*ssh_argv(host, "date +%z"), stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), 20)
        z = out.decode().strip()
        if re.fullmatch(r"[+-]\d{4}", z):
            return (1 if z[0] == "+" else -1) * (int(z[1:3]) * 3600 + int(z[3:5]) * 60)
    except (OSError, asyncio.TimeoutError):
        pass
    return None



async def tail_ssh_file(engine: RainEngine, host: str, path: str, parser: str, sudo: bool = False) -> None:
    f = feed.get(parser)
    p, ctx = f.line_parser(), Context(host=host, path=path)
    prefix = "sudo -n " if sudo else ""

    def build(cur):
        # timed sources re-read a long tail and let follow_command drop what history already has;
        # the others can only follow from now
        n = FILE_SYNC_LINES if f.is_timed(ctx) else 0
        return ssh_argv(host, f"{prefix}tail -F -n {n} {shlex.quote(path)}")

    async def prepare():
        if "tz_offset" in f.needs:
            ctx.tz_offset = await host_tz_offset(host)
    await follow_command(engine, build, lambda line: p(line, ctx), f"{host}:{path}", key=f"file:{host}:{path}",
                         cursor_of=time_cursor, resume="time", prepare=prepare if f.needs else None, link=host)
