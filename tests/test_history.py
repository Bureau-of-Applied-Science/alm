import asyncio
import json

import pytest

from alm.history import History
from alm.engine import RainEngine
from conftest import cancel_and_reap  # noqa: E402


def test_roundtrip_ordering_and_window():
    h = History(":memory:")
    for t, lvl in [(30, "info"), (10, "error"), (20, "warn"), (40, "info")]:
        h.add(t, lvl, "s", f"m{t}")
    assert [r[0] for r in h.rows(0, 100)] == [10, 20, 30, 40]
    assert [r[0] for r in h.rows(15, 35)] == [20, 30]
    assert [r[1] for r in h.rows(0, 100, levels=("warn", "error"))] == ["error", "warn"]


def test_duplicates_are_ignored():
    h = History(":memory:")
    h.add(5, "info", "s", "same")
    h.add(5, "info", "s", "same")
    h.add(5, "info", "s", "different")
    assert h.count() == 2


def test_prune_respects_retention():
    h = History(":memory:", keep_s=100)
    h.add(1000, "info", "s", "old"); h.add(1950, "info", "s", "recent")
    assert h.prune(now=2000) == 1
    assert [r[3] for r in h.rows(0, 9999)] == ["recent"]


def test_prune_row_cap_drops_oldest_first():
    h = History(":memory:", keep_s=1000, max_rows=3)
    for t in (10, 20, 30, 40, 50):
        h.add(t, "info", "s", f"m{t}")
    assert h.prune(60) == 2
    assert [r[0] for r in h.rows(0, 100)] == [30, 40, 50]


def test_persists_across_reopen(tmp_path):
    p = tmp_path / "h.db"
    h = History(p); h.add(1, "error", "s", "kept"); h.close()
    assert [r[3] for r in History(p).rows(0, 10)] == ["kept"]


def test_oversize_message_is_capped():
    h = History(":memory:")
    h.add(1, "info", "s", "x" * 100_000)
    assert len(h.rows(0, 2)[0][3]) == 4000


def test_engine_stores_everything_even_what_sampling_and_presence_drop(clock):
    h = History(":memory:")
    e = RainEngine(mock=False, history=h)
    for i in range(40):                                  # far beyond the info rate limit
        e.ingest("info", "s", f"i{i}")
    e.toggle_presence()                                  # away: nothing displays
    e.ingest("error", "s", "while away")
    e.set_filter("warn")
    e.ingest("info", "s", "filtered out")
    msgs = {r[3] for r in h.rows(0, 1e12)}
    assert {"i0", "i39", "while away", "filtered out"} <= msgs


def test_engine_uses_source_epoch_when_given(clock):
    h = History(":memory:")
    e = RainEngine(mock=False, history=h)
    s = e.ingest("error", "s", "stamped", ts=1_700_000_000.0)
    assert h.rows(1_699_999_999, 1_700_000_001)[0][3] == "stamped"
    assert s.ts.count(":") == 2                           # display label derived from the epoch


def test_engine_stamps_arrival_when_source_has_no_epoch(clock):
    h = History(":memory:")
    e = RainEngine(mock=False, history=h)
    e.ingest("error", "s", "no stamp")
    e.ingest("error", "s", "label only", ts="12:00:00")
    t = clock.wall()
    assert {r[3] for r in h.rows(t - 1, t + 1)} == {"no stamp", "label only"}


def test_record_stores_without_displaying_or_alerting(clock):
    h = History(":memory:")
    e = RainEngine(mock=False, history=h)
    for i in range(20):
        e.record("info", "ufw", f"block TCP 45.33.32.156 -> :{i}", ts=1000 + i)
    assert h.count() == 20 and not e.streams and not e.flagged


async def test_journal_first_sync_loads_the_backlog_into_history_only(monkeypatch, tmp_path):
    from alm import follow
    lines = [json.dumps({"MESSAGE": f"old {i}", "PRIORITY": "3", "SYSLOG_IDENTIFIER": "x", "__CURSOR": f"c{i}",
                         "__REALTIME_TIMESTAMP": str(1_700_000_000_000_000 + i * 1_000_000)}) for i in range(5)]
    script = tmp_path / "fake_journalctl.py"
    script.write_text("import sys\nprint(" + repr("\n".join(lines)) + ")\n")
    seen = []

    real = asyncio.create_subprocess_exec

    async def fake_exec(*argv, **kw):                     # stand in for `journalctl ...`
        seen.append(list(argv))
        return await real("python3", str(script), **kw)
    monkeypatch.setattr(follow.asyncio, "create_subprocess_exec", fake_exec)

    h = History(":memory:")
    e = RainEngine(mock=False, history=h)
    t = asyncio.create_task(follow.tail_journal(e, backfill_hours=24))
    for _ in range(200):
        await asyncio.sleep(0.01)
        if h.get_cursor("journal:local") == "c4":
            break
    await cancel_and_reap(t)
    assert seen[0][seen[0].index("--since") + 1] == "24 hours ago"      # no cursor yet: first-run window
    assert [r[3] for r in h.rows(0, 2e9) if r[2] == "x"] == [f"old {i}" for i in range(5)]
    assert not [s for s in e.streams if s.message.startswith("old")]      # history only, nothing displayed
    assert h.get_cursor("journal:local") == "c4"


def test_an_old_history_file_gains_feed_and_fields_and_keeps_its_rows(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)                          # the schema before P2a
    db.execute("CREATE TABLE entries(t REAL NOT NULL, level TEXT NOT NULL, source TEXT NOT NULL, message TEXT NOT NULL)")
    db.execute("CREATE UNIQUE INDEX ux_entries ON entries(t, source, message)")
    db.execute("INSERT INTO entries VALUES (1.0, 'warn', 'sshd', 'old row')")
    db.commit(); db.close()
    h = History(path)
    h.add(2.0, "warn", "sshd", "new row", "sshd", {"ip": "198.51.100.7", "port": 22})
    assert [r[:4] for r in h.rows(0, 10)] == [(1.0, "warn", "sshd", "old row"), (2.0, "warn", "sshd", "new row")]
    rows = sqlite3.connect(path).execute("SELECT message, feed, fields FROM entries ORDER BY t").fetchall()
    assert rows == [("old row", "", ""), ("new row", "sshd", '{"ip":"198.51.100.7","port":22}')]
    History(path)                                       # opening again migrates nothing twice


def test_the_engine_stores_an_entrys_feed_and_fields():
    import sqlite3  # noqa: F401
    from alm.entry import Entry, facts
    e = RainEngine(mock=False, history=History(":memory:"))
    e.ingest_entry(Entry("warn", "sshd", "Invalid user x from 198.51.100.7 port 22", 5.0, feed="sshd",
                         fields=facts(ip="198.51.100.7", port=22)))
    e.record_entry(Entry("info", "caddy", "quiet asset", 6.0, feed="caddy", fields=facts(verb="loaded"), quiet=True))
    e.history.flush()
    rows = e.history._db.execute("SELECT message, feed, fields FROM entries ORDER BY t").fetchall()
    assert rows == [("Invalid user x from 198.51.100.7 port 22", "sshd", '{"ip":"198.51.100.7","port":22}'),
                    ("quiet asset", "caddy", '{"verb":"loaded"}')]


# ---- P3: rows read back whole ------------------------------------------------------------------
def test_json1_is_available():
    from alm.history import has_json1
    assert has_json1(), "SQLite JSON1 is missing: History.rows(trace=) needs json_extract"


def test_rows_come_back_whole_and_index_like_before():
    from alm.history import Row
    h = History(":memory:")
    h.add(1.0, "warn", "postfix/smtpd", "NOQUEUE: reject", "postfix", {"ip": "198.51.100.7"}, "mail", "feed:postfix:2")
    h.add(2.0, "info", "CRON", "job ran")                          # stored with no family: guessed from the source
    a, b = h.rows(0, 10)
    assert isinstance(a, Row) and a[:4] == (1.0, "warn", "postfix/smtpd", "NOQUEUE: reject")
    assert (a.feed, a.family, a.kind, dict(a.fields)) == ("postfix", "mail", "feed:postfix:2", {"ip": "198.51.100.7"})
    assert b.family == "jobs" and dict(b.fields) == {}
    with pytest.raises(TypeError):
        a.fields["ip"] = "x"                                       # read-only


def test_rows_filter_by_level_and_by_traced_field():
    h = History(":memory:")
    h.add(1.0, "warn", "sshd", "a", "sshd", {"ip": "198.51.100.7", "user": "root"})
    h.add(2.0, "info", "sshd", "b", "sshd", {"ip": "198.51.100.8"})
    h.add(3.0, "error", "caddy", "c", "caddy", {"ip": "198.51.100.7", "status": 500})
    h.add(4.0, "info", "caddy", "d")
    assert [r.message for r in h.rows(0, 9, levels=("warn", "error"))] == ["a", "c"]
    assert [r.message for r in h.rows(0, 9, levels=())] == []
    assert [r.message for r in h.rows(0, 9, trace=("ip", "198.51.100.7"))] == ["a", "c"]
    assert [r.message for r in h.rows(0, 9, trace=("user", "root"))] == ["a"]
    assert h.rows(0, 9, trace=("status", "500")) == []            # only ip, user, path can be traced
    assert [r.message for r in h.rows(0, 9, limit=2)] == ["a", "b"]
    assert [r.message for r in h.between(0, 9, flagged_only=True)] == ["a", "c"]   # alias for one phase


def test_add_many_takes_four_or_eight_tuples():
    from alm.history import Row
    h = History(":memory:")
    h.add_many([(1.0, "info", "x", "short"), Row(2.0, "warn", "y", "whole", "f", "web", "k", {"path": "/a"})])
    a, b = h.rows(0, 9)
    assert a.message == "short" and (b.family, b.kind, dict(b.fields)) == ("web", "k", {"path": "/a"})
