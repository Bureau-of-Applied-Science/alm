#!/usr/bin/env python3
"""ALM collector: runs on the watched host and keeps the record, so a screen (the Chromebook) is only a
node that syncs and reviews.

    alm_collector.py run    [--db PATH] [--file PATH:PARSER[:sudo]]... [--no-journal] [--keep-days N]
    alm_collector.py stream [--db PATH] [--after CURSOR] [--since EPOCH] [--once]
    alm_collector.py status [--db PATH]

`run` follows the host's journal and log files with the same feeds ALM uses (alm/feeds/, followed by alm/follow.py), stores every
entry in SQLite with a sequence number, and raises burst alerts (burst.py) as ordinary `alm` entries, so
they exist even while no screen is watching. `stream` is what a client runs over ssh: it prints every
entry after a cursor as one JSON line, then follows. A cursor is `<store id>:<seq>`; a client that
presents a cursor from a different store (the file was reset) is restarted from `--since`.

Needs only Python 3.10+ and the standard library. Deployed as the `alm` package beside the `alm_collector.py`
entry point (deploy/install-collector.sh); the usage lines above run that entry point.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sqlite3
import sys
import time
import uuid

from alm import follow
from alm.burst import BurstDetector
from alm import feed
from alm.entry import EMPTY, Context, Entry, fields_json, own_entry
from alm.history import ENTRY_COLUMNS, add_columns

DEFAULT_DB = os.environ.get("ALM_COLLECTOR_DB", "~/.local/share/alm-collector/collector.db")
MAX_MESSAGE = 4000
HEARTBEAT_S = 15.0


class Store:
    """The collector's database. Also the `history` the followers write their cursors into."""

    def __init__(self, path: str, keep_s: float = 14 * 86400, max_rows: int = 3_000_000) -> None:
        self.keep_s, self.max_rows = keep_s, max_rows
        if path != ":memory:":
            path = os.path.expanduser(path)
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute("CREATE TABLE IF NOT EXISTS entries(seq INTEGER PRIMARY KEY AUTOINCREMENT, "
                         "t REAL NOT NULL, level TEXT NOT NULL, source TEXT NOT NULL, message TEXT NOT NULL, "
                         "quiet INTEGER NOT NULL DEFAULT 0)")
        add_columns(self._db, "entries", ENTRY_COLUMNS)
        self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_entries ON entries(t, source, message)")
        self._db.execute("CREATE INDEX IF NOT EXISTS ix_entries_t ON entries(t)")
        self._db.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        self._db.execute("INSERT OR IGNORE INTO meta VALUES('id', ?)", (uuid.uuid4().hex[:12],))
        self._db.commit()
        self.id = self._db.execute("SELECT v FROM meta WHERE k='id'").fetchone()[0]
        self._buf: list[tuple] = []
        self._cur: dict[str, str | None] = {}

    # -- writing (buffered; flush() commits entries and cursors together) --------------------------------------
    def add(self, t: float, level: str, source: str, message: str, quiet: bool = False, feed: str = "",
            fields=EMPTY, family: str = "", kind: str = "") -> None:
        self._buf.append((float(t), level, source, message[:MAX_MESSAGE], 1 if quiet else 0, feed, fields_json(fields),
                          family, kind))

    def get_cursor(self, key: str) -> str | None:
        if key in self._cur:
            return self._cur[key]
        row = self._db.execute("SELECT v FROM meta WHERE k=?", ("cur:" + key,)).fetchone()
        return row[0] if row else None

    def set_cursor(self, key: str, value: str | None) -> None:
        self._cur[key] = value

    def flush(self) -> int:
        buf, self._buf = self._buf, []
        cur, self._cur = self._cur, {}
        if not buf and not cur:
            return 0
        if buf:
            self._db.executemany("INSERT OR IGNORE INTO entries(t,level,source,message,quiet,feed,fields,family,kind) "
                                 "VALUES (?,?,?,?,?,?,?,?,?)", buf)
        for k, v in cur.items():
            if v is None:
                self._db.execute("DELETE FROM meta WHERE k=?", ("cur:" + k,))
            else:
                self._db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", ("cur:" + k, v))
        self._db.commit()
        return len(buf)

    def prune(self, now: float) -> int:
        self.flush()
        n = self._db.execute("DELETE FROM entries WHERE t < ?", (now - self.keep_s,)).rowcount
        excess = self._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0] - self.max_rows
        if excess > 0:
            n += self._db.execute("DELETE FROM entries WHERE seq IN (SELECT seq FROM entries ORDER BY t LIMIT ?)",
                                  (excess,)).rowcount
        self._db.commit()
        return n

    # -- reading -----------------------------------------------------------------------------------------------
    def after(self, seq: int, limit: int = 5000) -> list[tuple]:
        return self._db.execute("SELECT seq, t, level, source, message, quiet, feed, fields, family, kind FROM entries WHERE seq > ? "
                                "ORDER BY seq LIMIT ?", (seq, limit)).fetchall()

    def seq_before(self, since: float) -> int:
        """The last seq whose entry is older than `since` (so streaming `after` it starts at `since`)."""
        row = self._db.execute("SELECT MAX(seq) FROM entries WHERE t < ?", (since,)).fetchone()
        return row[0] or 0

    def touch(self) -> None:
        """Liveness stamp. `stream` reports its age so a client can tell a dead daemon from a quiet host."""
        self._db.execute("INSERT OR REPLACE INTO meta VALUES('alive', ?)", (repr(time.time()),))
        self._db.commit()

    def alive_age(self) -> float | None:
        row = self._db.execute("SELECT v FROM meta WHERE k='alive'").fetchone()
        return max(0.0, time.time() - float(row[0])) if row else None

    def stats(self) -> dict:
        n, lo, hi, top = self._db.execute("SELECT COUNT(*), MIN(t), MAX(t), MAX(seq) FROM entries").fetchone()
        return {"id": self.id, "entries": n, "oldest": lo, "newest": hi, "seq": top or 0, "alive_age": self.alive_age()}


class Sink:
    """Stands in for the engine that follow.follow_command feeds: stores everything, raises burst alerts."""

    def __init__(self, store: Store) -> None:
        self.history = store
        self.burst = BurstDetector()

    def record(self, level: str, source: str, message: str, ts=None, quiet: bool = False) -> None:
        self.record_entry(feed.infer(level, source, message, ts, quiet=quiet))

    def ingest(self, level: str, source: str, message: str, ts=None) -> None:
        self.ingest_entry(feed.infer(level, source, message, ts))

    def record_entry(self, e: Entry) -> None:
        self.history.add(e.t if isinstance(e.t, (int, float)) else time.time(), e.level, e.source, e.message, e.quiet,
                         e.feed, e.fields, e.family, e.kind)

    def ingest_entry(self, e: Entry) -> None:
        self.record_entry(e)
        alert = self.burst.observe(time.monotonic(), e)
        if alert:
            self.record_entry(alert)


async def run(args) -> None:
    store = Store(args.db, args.keep_days * 86400, args.max_rows)
    sink = Sink(store)
    note_gap(store, sink)
    tasks = []
    if not args.no_journal:
        build = follow.journal_argv(args.backfill, False)
        tasks.append(follow.follow_command(sink, build, follow.parse_journal, "journal", key="journal",
                                         cursor_of=follow.journal_cursor))
    for spec in args.file:
        # PATH:PARSER[:sudo]; paths containing ':' are unsupported, as in --ssh-file
        path, parser, *rest = spec.split(":")
        if parser not in feed.file_feeds():
            raise SystemExit(f"--file: unknown parser {parser!r}, choose from {sorted(feed.file_feeds())}")
        tasks.append(_follow_file(sink, path, parser, "sudo" in rest))

    async def housekeeping() -> None:
        last_prune = 0.0
        while True:
            await asyncio.sleep(1.0)
            store.flush()
            store.touch()
            if time.time() - last_prune > 3600:
                store.prune(time.time())
                last_prune = time.time()

    print(f"alm-collector: store {store.id}, db {os.path.expanduser(args.db)}, "
          f"{len(tasks)} source(s)", file=sys.stderr, flush=True)
    main = asyncio.gather(housekeeping(), *tasks)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):       # cancel so every follower reaps its tail/journalctl child
        loop.add_signal_handler(sig, main.cancel)
    try:
        await main
    except asyncio.CancelledError:
        pass
    finally:
        await asyncio.sleep(0.5)                       # let the shielded child reaps finish
        store.flush()


GAP_S = 180.0       # down longer than this: the record has a hole, and the tape says so (docs/spec/P8-tape.md 5)


def note_gap(store: "Store", sink: "Sink", now: float | None = None) -> bool:
    """On start: if the last liveness stamp is over GAP_S old, record one `alm:gap` landmark covering the hole.
    Recorded and streamed like any entry; screens never show it live (entry.RECORD_ONLY)."""
    now = time.time() if now is None else now
    age = store.alive_age()
    if age is None or age <= GAP_S:
        return False
    start = now - age
    mins = int(age // 60)
    dur = f"{mins // 60}h{mins % 60:02d}" if mins >= 60 else f"{mins}m"
    sink.record_entry(own_entry("warn", f"no data for {dur}: the collector was not running", "alm:gap", t=now,
                                **{"from": int(start), "to": int(now)}))
    store.flush()
    store.touch()
    return True


def _follow_file(sink: Sink, path: str, parser: str, sudo: bool):
    f = feed.get(parser)
    p, ctx = f.line_parser(), Context(path=path)
    if "tz_offset" in f.needs:                    # fail2ban stamps this host's local time
        ctx.tz_offset = float(time.localtime().tm_gmtoff)

    def build(cur):
        n = follow.FILE_SYNC_LINES if f.is_timed(ctx) else 0
        return [*(["sudo", "-n"] if sudo else []), "tail", "-F", "-n", str(n), path]
    return follow.follow_command(sink, build, lambda line: p(line, ctx), path, key=f"file:{path}",
                               cursor_of=follow.time_cursor, resume="time")


PROTOCOL = 2        # 1: entry lines and heartbeats; 2: adds this hello line and the optional f, x, g, k keys


def hello(store: "Store") -> dict:
    """The first line of every stream: the protocol version, the store, and the feeds this collector runs, so a
    screen can name and group feeds it has no code for (docs/spec/P2b-pattern-feeds.md). Screens that predate
    it ignore it: it has no `m`."""
    feeds = [{"name": f.name, "title": f.title, "family": f.family, "kind": f.kind,
              **({"rev": f.spec["rev"]} if f.spec else {})} for f in sorted(feed.all_feeds().values(), key=lambda f: f.name)]
    return {"hello": {"v": PROTOCOL, "store": store.id, "feeds": feeds}}


def stream(args) -> None:
    """Print entries after the cursor as JSON lines, then follow. Heartbeats show the link is alive."""
    path = os.path.expanduser(args.db)
    if not os.path.exists(path):
        print(json.dumps({"hb": time.time(), "error": "no store yet", "age": None}), flush=True)
    store = Store(args.db)            # opening creates it if absent; harmless, and the daemon then fills it
    seq = None
    if args.after and ":" in args.after:
        sid, _, n = args.after.partition(":")
        if sid == store.id and n.isdigit():
            seq = int(n)
    if seq is None:
        seq = store.seq_before(args.since) if args.since else 0
    print(json.dumps(hello(store), separators=(",", ":")), flush=True)
    last_beat = 0.0
    while True:
        rows = store.after(seq)
        for s, t, level, source, message, quiet, feed_name, fields, family, kind in rows:
            seq = s
            line = {"c": f"{store.id}:{s}", "t": t, "l": level, "o": source, "m": message, "q": quiet}
            if feed_name:
                line["f"] = feed_name                  # optional keys: older screens ignore them
            if fields:
                line["x"] = json.loads(fields)
            if family:
                line["g"] = family
            if kind:
                line["k"] = kind
            print(json.dumps(line, separators=(",", ":")), flush=True)
        if len(rows) < 5000:
            if args.once:
                return
            if time.time() - last_beat >= HEARTBEAT_S:
                print(json.dumps({"hb": time.time(), "c": f"{store.id}:{seq}", "age": store.alive_age()}), flush=True)
                last_beat = time.time()
            time.sleep(1.0)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "stream", "status"):
        p = sub.add_parser(name)
        p.add_argument("--db", default=DEFAULT_DB)
    r = sub.choices["run"]
    r.add_argument("--file", action="append", default=[], metavar="PATH:PARSER[:sudo]")
    r.add_argument("--no-journal", action="store_true")
    r.add_argument("--backfill", type=float, default=48, metavar="HOURS",
                   help="journal window on the very first run (default 48)")
    r.add_argument("--keep-days", type=float, default=14)
    r.add_argument("--max-rows", type=int, default=3_000_000)
    s = sub.choices["stream"]
    s.add_argument("--after", default="")
    s.add_argument("--since", type=float, default=0.0)
    s.add_argument("--once", action="store_true", help="exit after the backlog (tests)")
    args = ap.parse_args()
    try:
        if args.cmd == "run":
            asyncio.run(run(args))
        elif args.cmd == "stream":
            stream(args)
        else:
            print(json.dumps(Store(args.db).stats()))
    except (KeyboardInterrupt, BrokenPipeError):
        pass


if __name__ == "__main__":
    main()
