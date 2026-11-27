"""Persistent entry history (SQLite) behind timeline playback, DESIGN 5.6.

Every ingested entry is stored with an epoch timestamp, before display sampling, so playback has the
evidence. Writes are buffered and flushed by the engine's reap loop; duplicates (a journal backfill
overlapping what was already stored or followed live) are ignored by a unique index.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Iterable

from alm.entry import EMPTY, fields_json

MAX_MESSAGE = 4000
Row = tuple[float, str, str, str]       # epoch, level, source, message (feed and fields are stored, read in P3)


# columns added after the first release, each by an additive migration on open (P2a: feed, fields; P2b: family, kind)
ENTRY_COLUMNS = {name: "TEXT NOT NULL DEFAULT ''" for name in ("feed", "fields", "family", "kind")}


def add_columns(db: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    """Additive migration: add each column the table lacks. SQLite adds a defaulted column without rewriting
    the table, so this is instant even on millions of rows."""
    have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
    for name, decl in columns.items():
        if name not in have:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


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
        self._db.commit()
        self._buf: list[Row] = []
        self._cur: dict[str, str | None] = {}       # pending cursor writes, committed with the entries

    def add(self, t: float, level: str, source: str, message: str, feed: str = "", fields=EMPTY,
            family: str = "", kind: str = "") -> None:
        self._buf.append((float(t), level, source, message[:MAX_MESSAGE], feed, fields_json(fields), family, kind))

    def add_many(self, rows: Iterable[Row]) -> None:
        self._buf.extend((float(t), l, s, m[:MAX_MESSAGE], "", "", "", "") for t, l, s, m in rows)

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
                self._db.executemany("INSERT OR IGNORE INTO entries(t, level, source, message, feed, fields, family, kind) "
                                     "VALUES (?,?,?,?,?,?,?,?)", buf)
            for k, v in cur.items():
                if v is None:
                    self._db.execute("DELETE FROM cursors WHERE key = ?", (k,))
                else:
                    self._db.execute("INSERT OR REPLACE INTO cursors VALUES (?,?)", (k, v))
            self._db.commit()
            return len(buf)

    def between(self, t0: float, t1: float, flagged_only: bool = False) -> list[Row]:
        self.flush()
        q = "SELECT t, level, source, message FROM entries WHERE t >= ? AND t <= ?"
        if flagged_only:
            q += " AND level IN ('warn','error')"
        with self._lock:
            return self._db.execute(q + " ORDER BY t, rowid", (t0, t1)).fetchall()

    def prune(self, now: float) -> int:
        self.flush()
        with self._lock:
            n = self._db.execute("DELETE FROM entries WHERE t < ?", (now - self.keep_s,)).rowcount
            excess = self._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0] - self.max_rows
            if excess > 0:      # row cap: a flood must not outgrow the disk inside the retention window
                n += self._db.execute("DELETE FROM entries WHERE rowid IN "
                                      "(SELECT rowid FROM entries ORDER BY t LIMIT ?)", (excess,)).rowcount
            self._db.commit()
            return n

    def count(self) -> int:
        self.flush()
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]

    def oldest(self) -> float | None:
        self.flush()
        with self._lock:
            return self._db.execute("SELECT MIN(t) FROM entries").fetchone()[0]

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
