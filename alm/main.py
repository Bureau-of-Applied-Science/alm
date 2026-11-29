"""
Runs the terminal UI and the web API side by side, both reading and steering
the same RainEngine. Whatever you catch/dismiss/toggle in one view is visible
and actionable from the other, live.

Usage:
    python3 main.py                  # terminal UI + web UI on :8000
    python3 main.py --no-web         # terminal UI only
    python3 main.py --web-only       # just the web API/UI, no terminal
    python3 main.py --port 8080
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time

import uvicorn

from alm.engine import RainEngine
from alm.history import History
from alm.feed import file_feeds
from alm.follow import tail_file, tail_journal, tail_ssh_file, tail_ssh_journal
from alm.sync import COLLECTOR_CMD, tail_collector
from alm.tui import LogRainApp
from alm.web import create_app


def default_db() -> str:
    """~/.local/share/alm/history.db (under XDG_DATA_HOME if set)."""
    base = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    return os.path.join(base, "alm", "history.db")


def resolve_collectors(cli: list[str], environ=os.environ) -> list[str]:
    """--collector flags win; otherwise ALM_COLLECTOR (comma separated), which is how the service is configured."""
    if cli:
        return cli
    return [h.strip() for h in environ.get("ALM_COLLECTOR", "").split(",") if h.strip()]


async def run(host: str, port: int, use_web: bool, use_tui: bool, tails: list[str],
              journal: bool, token: str | None, ssh_hosts: list[str], ssh_files: list[str],
              history: History | None = None, backfill_hours: float = 0,
              collectors: list[str] | None = None, collector_cmd: str = COLLECTOR_CMD,
              demo: bool = False, demo_pace: float = 1.0) -> None:
    collectors = collectors or []
    real = bool(tails or journal or ssh_hosts or ssh_files or collectors or demo)
    engine = RainEngine(mock=not real, history=history if real else None)
    if demo:
        engine.screen = "desk"          # invented data, invented screen: the README media never show a real host name
        engine.link_seen("myserver")    # and an invented link, lit (demo.feed keeps it fresh)
    if collectors:
        engine.local_bursts = False      # the collector raises the alerts, and they arrive as entries
    if demo:                           # invented data, in memory: the real history is never touched
        from alm import demo as demo_data
        demo_data.seed(history, time.time())
    if history is not None and real:
        from alm.explain import load_catalogue, local_catalogue
        load_catalogue(history)         # the shipped explanations, added if missing (never overwrites)
        if not demo:                    # the owner's private ones never reach the demo screen or its pictures
            load_catalogue(history, local_catalogue())
    await engine.start()
    if demo:
        asyncio.create_task(demo_data.feed(engine, pace=demo_pace))
    for chost in collectors:
        asyncio.create_task(tail_collector(engine, chost, backfill_hours, collector_cmd))
    for path in tails:
        asyncio.create_task(tail_file(engine, path))
    if journal:
        asyncio.create_task(tail_journal(engine, backfill_hours=backfill_hours))
    for remote in ssh_hosts:     # preset: remote journal (sshd, kernel firewall, services) + fail2ban
        asyncio.create_task(tail_ssh_journal(engine, remote, backfill_hours))
        asyncio.create_task(tail_ssh_file(engine, remote, "/var/log/fail2ban.log", "fail2ban"))
    for spec in ssh_files:       # host:path:parser[:sudo]
        remote, path, parser, *rest = spec.split(":")
        if parser not in file_feeds():
            raise SystemExit(f"--ssh-file: unknown parser {parser!r}, choose from {sorted(file_feeds())}")
        asyncio.create_task(tail_ssh_file(engine, remote, path, parser, sudo="sudo" in rest))

    server_task = None
    if use_web:
        api = create_app(engine, token)
        config = uvicorn.Config(api, host=host, port=port, log_level="warning")
        server = uvicorn.Server(config)
        server_task = asyncio.create_task(server.serve())
        if not use_tui:
            print(f"ALM web UI at http://{host}:{port}  (Ctrl+C to quit)")

    if use_tui:
        app = LogRainApp(engine)
        await app.run_async()
        if server_task:
            server.should_exit = True
            await server_task
    elif server_task:
        await server_task


def cli() -> None:
    """Entry point: parse the flags and run. `main.py` at the top of the repo calls this."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-web", action="store_true", help="terminal UI only, no web server")
    parser.add_argument("--web-only", action="store_true", help="no terminal UI, just serve the web app")
    parser.add_argument("--tail", metavar="FILE", action="append", default=[],
                        help="ingest from a log file instead of mock data (repeatable)")
    parser.add_argument("--ssh", metavar="HOST", action="append", default=[],
                        help="follow a remote machine over ssh: its journal and fail2ban log (repeatable)")
    parser.add_argument("--ssh-file", metavar="HOST:PATH:PARSER[:sudo]", action="append", default=[],
                        help="follow one remote file; parser is caddy, fail2ban or plain")
    parser.add_argument("--db", default=default_db(), help="history database (default: %(default)s)")
    parser.add_argument("--no-history", action="store_true", help="do not store history (no timeline)")
    parser.add_argument("--keep-days", type=float, default=7, help="history retention in days (default 7)")
    parser.add_argument("--max-rows", type=int, default=5_000_000,
                        help="history row cap, oldest dropped first (default 5000000, roughly 1.5 GB)")
    parser.add_argument("--backfill", type=float, default=24, metavar="HOURS",
                        help="hours of journal to load on the first run, before any sync cursor exists (default 24, 0 = start at now)")
    parser.add_argument("--collector", action="append", default=[], metavar="HOST",
                        help="sync from an alm collector running on HOST (repeatable; or ALM_COLLECTOR, comma separated); "
                             "replaces --ssh for that host")
    parser.add_argument("--collector-cmd", default=os.environ.get("ALM_COLLECTOR_CMD") or COLLECTOR_CMD,
                        help="command that starts the collector on the host (default: %(default)s)")
    parser.add_argument("--demo", action="store_true",
                        help="invented data with a day of history to replay; nothing real is read or stored")
    parser.add_argument("--demo-pace", type=float, default=1.0, help=argparse.SUPPRESS)
    parser.add_argument("--journal", action="store_true", help="ingest from journald (journalctl -f)")
    parser.add_argument("--token", default=os.environ.get("ALM_TOKEN"),
                        help="shared secret required on /ws and /api/state (or ALM_TOKEN)")
    args = parser.parse_args()
    args.collector = resolve_collectors(args.collector)
    if args.demo:
        args.no_history = False

    if args.host not in ("127.0.0.1", "localhost", "::1") and not args.token:
        print("WARNING: listening on a non-loopback address without --token; anyone who can reach "
              "this port can read your logs and steer ALM.", file=sys.stderr)

    asyncio.run(run(args.host, args.port, use_web=not args.no_web, use_tui=not args.web_only,
                    tails=args.tail, journal=args.journal, token=args.token,
                    ssh_hosts=args.ssh, ssh_files=args.ssh_file,
                    history=History(":memory:") if args.demo else None if args.no_history else History(args.db, args.keep_days * 86400, args.max_rows),
                    backfill_hours=args.backfill, collectors=args.collector, collector_cmd=args.collector_cmd,
                    demo=args.demo, demo_pace=args.demo_pace))
