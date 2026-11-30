"""Persistent entry history (SQLite) behind timeline playback, DESIGN 5.6.

Every ingested entry is stored with an epoch timestamp, before display sampling, so playback has the
evidence. Writes are buffered and flushed by the engine's reap loop; duplicates (a journal backfill
overlapping what was already stored or followed live) are ignored by a unique index.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path
from typing import Iterable, Mapping, NamedTuple, Optional, Sequence

from alm.entry import EMPTY, fields_from, fields_json

MAX_MESSAGE = 4000


class Row(NamedTuple):
    """One stored entry, read back whole (P3). The first four stay positional (t, level, source, message), so code
    that indexes rows is unchanged; `family` is filled from the source for rows stored before families existed."""
    t: float
    level: str
    source: str
    message: str
    feed: str = ""
    family: str = ""
    kind: str = ""
    fields: Mapping = EMPTY


def as_row(r) -> Row:
    """A Row from a Row or a plain (t, level, source, message[, ...]) tuple (tests, the demo, add_many)."""
    return r if isinstance(r, Row) else Row(*r)


TRACE_FIELDS = ("ip", "user", "path")


# columns added after the first release, each by an additive migration on open (P2a: feed, fields; P2b: family, kind)
ENTRY_COLUMNS = {name: "TEXT NOT NULL DEFAULT ''" for name in ("feed", "fields", "family", "kind")}


def add_columns(db: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    """Additive migration: add each column the table lacks. SQLite adds a defaulted column without rewriting
    the table, so this is instant even on millions of rows."""
    have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
    for name, decl in columns.items():
        if name not in have:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _row(r: tuple) -> Row:
    t, level, source, message, feed, family, kind, fields = r
    if not family:
        from alm.feeds.journal import family_for_source
        family = family_for_source(source)
    return Row(t, level, source, message, feed, family, kind, fields_from(fields) if fields else EMPTY)


def has_json1() -> bool:
    try:
        return sqlite3.connect(":memory:").execute("SELECT json_extract('{\"a\":1}', '$.a')").fetchone()[0] == 1
    except sqlite3.OperationalError:
        return False


# Two grains: per minute (the spec's rollup, for slices of a minute up to ten) and per ten minutes (rollup10, for
# the long zooms: a week on a 5M-row store groups ten times fewer rows). Same shape, same maintenance.
ROLLUPS = (("rollup", "minute", 60), ("rollup10", "m10", 600))


def _rollup_ddl(table: str, col: str) -> str:
    return (f"CREATE TABLE IF NOT EXISTS {table}({col} INTEGER NOT NULL, source TEXT NOT NULL, family TEXT NOT NULL, "
            f"level TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY ({col}, source, family, level)) WITHOUT ROWID")


def _rollup_add(table: str, col: str, grain: int, where: str) -> str:
    # the family a row counts under: its own, or (rows stored before families existed) guessed from its source;
    # only rows matching `where` are counted, then added to what is there
    return (f"INSERT INTO {table}({col}, source, family, level, n) SELECT CAST(t / {grain} AS INTEGER), source, "
            f"CASE WHEN family = '' THEN fam(source) ELSE family END, level, COUNT(*) FROM entries WHERE {where} "
            f"GROUP BY 1, 2, 3, 4 ON CONFLICT({col}, source, family, level) DO UPDATE SET n = n + excluded.n")


_OWN = [(re.compile(r"^(\S+) hit us (\d+)x"), "alm:burst", lambda m: {"ip": m.group(1), "n": int(m.group(2))}),
        (re.compile(r"^lost (.+?)(?: collector| journal)?, retrying$"), "alm:lost", lambda m: {"link": m.group(1).split(":")[0]}),
        (re.compile(r"^collector on (\S+) is not collecting$"), "alm:stale", lambda m: {"link": m.group(1)}),
        (re.compile(r"^collector on (\S+) is collecting again$"), "alm:fresh", lambda m: {"link": m.group(1)}),
        (re.compile(r"^screensaver opened$"), "desk:opened", lambda m: {"how": m.group(0)}),
        (re.compile(r"^input after "), "desk:input", lambda m: {"how": m.string}),
        (re.compile(r"^dismissed by "), "desk:dismissed", lambda m: {"how": m.string})]


def kind_of(source: str, message: str) -> tuple[str, dict]:
    """The landmark kind an ALM or desk message of before P8 would carry now (and its fields), or ("", {})."""
    for rx, kind, fields in _OWN:
        if kind.startswith(source + ":"):
            m = rx.match(message)
            if m:
                return kind, fields(m)
    return "", {}


class History:
    def __init__(self, path: str | Path = ":memory:", keep_s: float = 7 * 86400, max_rows: int = 5_000_000):
        self.keep_s = keep_s
        self.max_rows = max_rows
        if str(path) != ":memory:":
            Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
            path = str(Path(path).expanduser())
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute("CREATE TABLE IF NOT EXISTS entries("
                         "t REAL NOT NULL, level TEXT NOT NULL, source TEXT NOT NULL, message TEXT NOT NULL, "
                         "feed TEXT NOT NULL DEFAULT '', fields TEXT NOT NULL DEFAULT '', "
                         "family TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '')")
        add_columns(self._db, "entries", ENTRY_COLUMNS)
        self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_entries ON entries(t, source, message)")
        self._db.execute("CREATE TABLE IF NOT EXISTS explanations("
                         "sig TEXT PRIMARY KEY, source TEXT NOT NULL, category TEXT NOT NULL, title TEXT NOT NULL, "
                         "what TEXT NOT NULL, why TEXT NOT NULL, by TEXT NOT NULL, created REAL NOT NULL)")
        self._db.execute("CREATE TABLE IF NOT EXISTS cursors(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self._db.execute("CREATE TABLE IF NOT EXISTS prefs(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        from alm.feeds.journal import family_for_source
        self._db.create_function("fam", 1, family_for_source, deterministic=True)
        for table, col, grain in ROLLUPS:
            new = not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone()
            self._db.execute(_rollup_ddl(table, col))
            if new:
                self._rollup_build(table, col, grain)
        from alm.tape import INDEXES                  # landmarks and rare errors read by the tape (P8)
        for ddl in INDEXES:
            self._db.execute(ddl)
        self._kind_backfill()
        self._db.commit()
        self._buf: list[tuple] = []
        self._cur: dict[str, str | None] = {}       # pending cursor writes, committed with the entries

    def add(self, t: float, level: str, source: str, message: str, feed: str = "", fields=EMPTY,
            family: str = "", kind: str = "") -> None:
        self._buf.append((float(t), level, source, message[:MAX_MESSAGE], feed, fields_json(fields), family, kind))

    def add_many(self, rows: Iterable[Sequence]) -> None:
        """Rows as 4-tuples (t, level, source, message) or whole (Row order: ..., feed, family, kind, fields)."""
        for r in rows:
            r = as_row(r)
            self._buf.append((float(r.t), r.level, r.source, r.message[:MAX_MESSAGE], r.feed, fields_json(r.fields),
                              r.family, r.kind))

    # -- sync cursors: where each source's follower stopped (journal cursor, or last epoch for files) ----------
    def get_cursor(self, key: str) -> str | None:
        if key in self._cur:
            return self._cur[key]
        with self._lock:
            row = self._db.execute("SELECT value FROM cursors WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_cursor(self, key: str, value: str | None) -> None:
        """Buffered like entries, and written in the same transaction, so a cursor never runs ahead of its data."""
        self._cur[key] = value

    def flush(self) -> int:
        with self._lock:
            buf, self._buf = self._buf, []
            cur, self._cur = self._cur, {}
            if not buf and not cur:
                return 0
            if buf:
                before = self._db.execute("SELECT COALESCE(MAX(rowid), 0) FROM entries").fetchone()[0]
                self._db.executemany("INSERT OR IGNORE INTO entries(t, level, source, message, feed, fields, family, kind) "
                                     "VALUES (?,?,?,?,?,?,?,?)", buf)
                # count only the rows really inserted (a re-synced duplicate is ignored above, so it never counts twice)
                for table, col, grain in ROLLUPS:
                    self._db.execute(_rollup_add(table, col, grain, "rowid > ?"), (before,))
            for k, v in cur.items():
                if v is None:
                    self._db.execute("DELETE FROM cursors WHERE key = ?", (k,))
                else:
                    self._db.execute("INSERT OR REPLACE INTO cursors VALUES (?,?)", (k, v))
            self._db.commit()
            return len(buf)

    def rows(self, t0: float, t1: float, *, levels: Optional[Sequence[str]] = None,
             trace: Optional[tuple[str, str]] = None, limit: Optional[int] = None) -> list[Row]:
        """Entries with t0 <= t <= t1, in time order, read back whole.

        `levels` keeps only those levels (in SQL). `trace=(field, value)` keeps rows whose fields hold that value
        (field one of TRACE_FIELDS), using SQLite's JSON1 `json_extract`: instant over a day on a small store; over
        a full 5M-row store it scans the time range (seconds), acceptable for an explicit action."""
        self.flush()
        q = ("SELECT t, level, source, message, feed, family, kind, fields FROM entries WHERE t >= ? AND t <= ?")
        args: list = [t0, t1]
        if levels is not None:
            levels = [l for l in levels if isinstance(l, str)]
            q += " AND level IN (" + ",".join("?" * len(levels)) + ")" if levels else " AND 0"
            args += levels
        if trace is not None:
            field, value = trace
            if field not in TRACE_FIELDS:
                return []
            q += f" AND fields != '' AND CAST(json_extract(fields, '$.{field}') AS TEXT) = ?"
            args.append(str(value))
        q += " ORDER BY t, rowid"
        if limit is not None:
            q += " LIMIT ?"
            args.append(int(limit))
        with self._lock:
            raw = self._db.execute(q, args).fetchall()
        return [_row(r) for r in raw]

    def between(self, t0: float, t1: float, flagged_only: bool = False) -> list[Row]:
        """Alias of `rows` kept for one phase (P3); in-tree callers use `rows`."""
        return self.rows(t0, t1, levels=("warn", "error") if flagged_only else None)

    def sources_since(self, t0: float) -> list[tuple[str, str, float]]:
        """(source, family, last t) for every source with an entry since t0 (the module's channel strips)."""
        self.flush()
        with self._lock:
            raw = self._db.execute("SELECT source, MAX(family), MAX(t) FROM entries WHERE t >= ? GROUP BY source",
                                   (t0,)).fetchall()
        from alm.feeds.journal import family_for_source
        return [(s, f or family_for_source(s), t) for s, f, t in raw]

    def prune(self, now: float) -> int:
        self.flush()
        with self._lock:
            n = self._db.execute("DELETE FROM entries WHERE t < ?", (now - self.keep_s,)).rowcount
            excess = self._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0] - self.max_rows
            if excess > 0:      # row cap: a flood must not outgrow the disk inside the retention window
                n += self._db.execute("DELETE FROM entries WHERE rowid IN "
                                      "(SELECT rowid FROM entries ORDER BY t LIMIT ?)", (excess,)).rowcount
            if n:
                self._rollup_trim()
            self._db.commit()
            return n

    # -- the rollup (docs/spec/P8-tape.md 3.1): entries per minute, source, family and level, for the tape ------
    def _rollup_build(self, table: str, col: str, grain: int) -> None:
        """Once, for a store that existed before the rollup: one GROUP BY over everything (logged with its time)."""
        import logging
        import time as _t
        t0 = _t.monotonic()
        self._db.execute(f"DELETE FROM {table}")
        self._db.execute(_rollup_add(table, col, grain, "1"))
        n = self._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if n:
            logging.getLogger(__name__).warning("%s built: %d rows in %.1f s", table, n, _t.monotonic() - t0)

    def _rollup_trim(self) -> None:
        """After pruning: drop buckets before the oldest entry and recount the oldest bucket, which a cut-off inside
        it left partial."""
        lo = self._db.execute("SELECT MIN(t) FROM entries").fetchone()[0]
        for table, col, grain in ROLLUPS:
            if lo is None:
                self._db.execute(f"DELETE FROM {table}")
                continue
            b = int(lo // grain)
            self._db.execute(f"DELETE FROM {table} WHERE {col} <= ?", (b,))
            self._db.execute(_rollup_add(table, col, grain, "t >= ? AND t < ?"), (b * grain, (b + 1) * grain))

    def _kind_backfill(self) -> int:
        """Give ALM's own entries and desk events stored before P8 their landmark kinds, read from their messages, so
        the tape shows a week of bursts and lost links from the start. Idempotent: only rows without a kind."""
        rows = self._db.execute("SELECT rowid, source, message FROM entries WHERE source IN ('alm', 'desk') AND kind = ''").fetchall()
        n = 0
        for rowid, source, message in rows:
            kind, fields = kind_of(source, message)
            if kind:
                self._db.execute("UPDATE entries SET kind = ?, fields = ? WHERE rowid = ?", (kind, fields_json(fields), rowid))
                n += 1
        return n

    def tape(self, t0: float, t1: float, slices: int, mute=(), now: Optional[float] = None,
             trace: Optional[tuple[str, str]] = None) -> dict:
        """The tape between t0 and t1 in `slices` columns (alm/tape.py, docs/spec/P8-tape.md 3.2)."""
        from alm import tape
        return tape.query(self, t0, t1, slices, mute, now, trace)

    def marks(self, mute=(), now: Optional[float] = None, trace: Optional[tuple[str, str]] = None, down=()) -> dict:
        """Every mark in the record (alm/tape.py, docs/spec/P8d-marks.md 4.1)."""
        from alm import tape
        return tape.marks(self, mute, now, trace, down)

    def rollup_rows(self, table: str = "rollup") -> list[tuple]:
        """(bucket, source, family, level, n), ordered: for tests and tools."""
        col = {t: c for t, c, g in ROLLUPS}[table]
        self.flush()
        with self._lock:
            return self._db.execute(f"SELECT {col}, source, family, level, n FROM {table} ORDER BY 1, 2, 3, 4").fetchall()

    def count(self) -> int:
        self.flush()
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]

    def oldest(self) -> float | None:
        self.flush()
        with self._lock:
            return self._db.execute("SELECT MIN(t) FROM entries").fetchone()[0]

    # -- screen preferences (prefs.py): key -> JSON text. Written at once; they change rarely. ------------------
    def prefs(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT key, value FROM prefs").fetchall())

    def put_pref(self, key: str, value_json: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO prefs VALUES (?,?)", (key, value_json))
            self._db.commit()

    # -- explanations (explain.py): what a kind of entry is and why it is there. Never pruned. ----------------
    _EXPL_COLS = ("sig", "source", "category", "title", "what", "why", "by", "created")

    def explanation(self, sig: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT " + ",".join(self._EXPL_COLS) + " FROM explanations WHERE sig = ?", (sig,)).fetchone()
        return dict(zip(self._EXPL_COLS, row)) if row else None

    def put_explanation(self, sig: str, source: str, category: str, title: str, what: str, why: str,
                        by: str = "claude", created: float | None = None) -> None:
        import time
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO explanations VALUES (?,?,?,?,?,?,?,?)",
                             (sig, source, category, title, what, why, by, created if created is not None else time.time()))
            self._db.commit()

    def explanations(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT " + ",".join(self._EXPL_COLS) + " FROM explanations ORDER BY source, sig").fetchall()
        return [dict(zip(self._EXPL_COLS, r)) for r in rows]

    def close(self) -> None:
        self.flush()
        self._db.close()
