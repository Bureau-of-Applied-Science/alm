"""Persistent entry history (SQLite) behind timeline playback, DESIGN 5.6.

Every ingested entry is stored with an epoch timestamp, before display sampling, so playback has the
evidence. Writes are buffered and flushed by the engine's reap loop; duplicates (a journal backfill
overlapping what was already stored or followed live) are ignored by a unique index.
"""
from __future__ import annotations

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


ROLLUP_DDL = ("CREATE TABLE IF NOT EXISTS rollup(minute INTEGER NOT NULL, source TEXT NOT NULL, family TEXT NOT NULL, "
              "level TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (minute, source, family, level)) WITHOUT ROWID")
# the family a row counts under: its own, or (rows stored before families existed) guessed from its source
ROLLUP_ADD = ("INSERT INTO rollup(minute, source, family, level, n) SELECT CAST(t / 60 AS INTEGER), source, "
              "CASE WHEN family = '' THEN fam(source) ELSE family END, level, COUNT(*) FROM entries")
ROLLUP_GROUP = " GROUP BY 1, 2, 3, 4"
ROLLUP_UPSERT = " ON CONFLICT(minute, source, family, level) DO UPDATE SET n = n + excluded.n"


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
        new_rollup = not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'rollup'").fetchone()
        self._db.execute(ROLLUP_DDL)
        if new_rollup:
            self._rollup_build()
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
                self._db.execute(ROLLUP_ADD + " WHERE rowid > ? " + ROLLUP_GROUP + ROLLUP_UPSERT, (before,))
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
    def _rollup_build(self) -> None:
        """Once, for a store that existed before the rollup: one GROUP BY over everything (logged with its time)."""
        import logging
        import time as _t
        t0 = _t.monotonic()
        self._db.execute("DELETE FROM rollup")
        self._db.execute(ROLLUP_ADD + " WHERE 1 " + ROLLUP_GROUP + ROLLUP_UPSERT)
        n = self._db.execute("SELECT COUNT(*) FROM rollup").fetchone()[0]
        if n:
            logging.getLogger(__name__).warning("rollup built: %d rows in %.1f s", n, _t.monotonic() - t0)

    def _rollup_trim(self) -> None:
        """After pruning: drop minutes before the oldest entry and recount the oldest minute, which a cut-off
        inside it left partial."""
        lo = self._db.execute("SELECT MIN(t) FROM entries").fetchone()[0]
        if lo is None:
            self._db.execute("DELETE FROM rollup")
            return
        m = int(lo // 60)
        self._db.execute("DELETE FROM rollup WHERE minute <= ?", (m,))
        self._db.execute(ROLLUP_ADD + " WHERE t >= ? AND t < ? " + ROLLUP_GROUP + ROLLUP_UPSERT, (m * 60, (m + 1) * 60))

    def rollup_rows(self) -> list[tuple]:
        """(minute, source, family, level, n), ordered: for tests and tools."""
        self.flush()
        with self._lock:
            return self._db.execute("SELECT minute, source, family, level, n FROM rollup ORDER BY 1, 2, 3, 4").fetchall()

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
