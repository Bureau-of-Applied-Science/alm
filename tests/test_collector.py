"""The collector (alm_collector.py) and the client side that syncs from it."""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from alm import collector as ac  # noqa: E402
from alm import sync  # noqa: E402
from alm.history import History  # noqa: E402
from alm.engine import RainEngine  # noqa: E402
from conftest import cancel_and_reap  # noqa: E402


def caddy_line(ts, uri="/", ip="8.8.8.8", status=200):
    return json.dumps({"ts": ts, "status": status, "request": {"method": "GET", "uri": uri, "client_ip": ip,
                       "headers": {"User-Agent": ["curl/8"]}}})


def test_store_sequences_entries_and_keeps_cursors_with_them(tmp_path):
    s = ac.Store(str(tmp_path / "c.db"))
    s.add(100, "info", "x", "a")
    s.add(101, "warn", "x", "b", quiet=True)
    s.add(100, "info", "x", "a")                       # duplicate: ignored
    s.set_cursor("k", "v1")
    assert s.get_cursor("k") == "v1"                   # visible before the flush
    s.flush()
    assert [(r[0], r[4], r[5]) for r in s.after(0)] == [(1, "a", 0), (2, "b", 1)]
    assert s.after(1)[0][4] == "b" and s.seq_before(101) == 1 and s.seq_before(50) == 0
    s2 = ac.Store(str(tmp_path / "c.db"))
    assert s2.id == s.id and s2.get_cursor("k") == "v1"


def test_store_prunes_by_age_and_row_cap(tmp_path):
    s = ac.Store(str(tmp_path / "c.db"), keep_s=100, max_rows=3)
    for i in range(6):
        s.add(1000 + i, "info", "x", f"m{i}")
    s.add(1, "info", "x", "ancient")
    s.prune(1100)
    assert [r[4] for r in s.after(0)] == ["m3", "m4", "m5"]


def test_sink_raises_a_burst_alert_as_an_entry(tmp_path):
    s = ac.Store(":memory:")
    sink = ac.Sink(s)
    for i in range(10):
        sink.ingest("info", "ufw", f"block TCP 45.33.32.156 -> :{20 + i}", time.time())
    s.flush()
    alerts = [r for r in s.after(0) if r[3] == "alm"]
    assert len(alerts) == 1 and alerts[0][2] == "error" and "45.33.32.156" in alerts[0][4]


def run_stream(db, *extra):
    out = subprocess.run([sys.executable, os.path.join(ROOT, "alm_collector.py"), "stream", "--db", str(db),
                          "--once", *extra], capture_output=True, text=True, timeout=30)
    return [r for r in (json.loads(line) for line in out.stdout.splitlines() if line.strip()) if "hello" not in r]


def test_stream_resumes_after_a_cursor_and_restarts_when_the_store_changed(tmp_path):
    db = tmp_path / "c.db"
    s = ac.Store(str(db))
    for i in range(4):
        s.add(1000 + i, "info", "x", f"m{i}", quiet=(i == 1))
    s.flush()
    rows = run_stream(db)
    assert [r["m"] for r in rows] == ["m0", "m1", "m2", "m3"] and rows[1]["q"] == 1
    assert [r["m"] for r in run_stream(db, "--after", rows[1]["c"])] == ["m2", "m3"]
    assert [r["m"] for r in run_stream(db, "--after", "other:99", "--since", "1002")] == ["m2", "m3"]


def test_parse_collector_lines():
    ok = sync.parse_collector('{"c":"a:1","t":5.0,"l":"warn","o":"sshd","m":"hi","q":0}')
    assert (ok.level, ok.source, ok.message, ok.t) == ("warn", "sshd", "hi", 5.0) and not ok.quiet
    assert sync.parse_collector('{"c":"a:2","t":5.0,"l":"info","o":"caddy","m":"x","q":1}').quiet
    assert sync.parse_collector('{"hb": 1.0}') is None and sync.parse_collector("garbage") is None
    assert sync.collector_cursor('{"c":"a:7","t":1}', None) == "a:7"


async def test_end_to_end_collector_follows_a_file_and_the_client_syncs_it(tmp_path):
    log = tmp_path / "access.log"
    now = time.time()
    log.write_text(caddy_line(now - 7200, "/old") + "\n" + caddy_line(now - 3600, "/wp-login.php", status=404) + "\n")
    db = tmp_path / "c.db"
    env = {**os.environ, "ALM_COLLECTOR_DB": str(db)}
    daemon = await asyncio.create_subprocess_exec(
        sys.executable, os.path.join(ROOT, "alm_collector.py"), "run", "--no-journal", "--file", f"{log}:caddy",
        env=env, stderr=asyncio.subprocess.DEVNULL)
    engine = RainEngine(mock=False, history=History(":memory:"))
    cmd = f"{sys.executable} {os.path.join(ROOT, 'alm_collector.py')}"
    old_env = os.environ.get("ALM_COLLECTOR_DB")
    os.environ["ALM_COLLECTOR_DB"] = str(db)
    task = None
    try:
        async def wait(pred, n=300):
            for _ in range(n):
                if pred():
                    return True
                await asyncio.sleep(0.1)
            return False
        assert await wait(lambda: db.exists() and len(run_stream(db)) >= 2)
        task = asyncio.create_task(sync.tail_collector(engine, None, 24, cmd))
        assert await wait(lambda: engine.history.count() >= 2)
        # the backlog is history, not rain
        assert not [s for s in engine.streams if "wp-login" in s.message]
        # a new line written while both run arrives live
        with open(log, "a") as f:
            f.write(caddy_line(time.time(), "/fresh") + "\n")
        assert await wait(lambda: any("/fresh" in s.message for s in engine.streams))
        assert engine.history.get_cursor("collector:local")
    finally:
        for t in (task,):
            if t:
                await cancel_and_reap(t)
        daemon.terminate()
        await daemon.wait()
        left = subprocess.run(["pgrep", "-f", f"tail -F -n .* {log}"], capture_output=True, text=True).stdout.strip()
        assert not left, "the collector left its tail child behind"
        await asyncio.sleep(0.3)
        if old_env is None:
            os.environ.pop("ALM_COLLECTOR_DB", None)
        else:
            os.environ["ALM_COLLECTOR_DB"] = old_env


def test_collector_watch_warns_once_when_the_daemon_stops_and_again_when_it_returns():
    seen = []

    class E:
        def ingest_entry(self, e):
            seen.append((e.level, e.message, e.kind, dict(e.fields)))
    w = sync.CollectorWatch(E(), "myserver")
    hb = lambda age: json.dumps({"hb": 1.0, "c": "a:1", "age": age})
    for age in (2.0, 90.0, 120.0, 3.0):
        assert w(hb(age)) is None
    assert seen == [("warn", "collector on myserver is not collecting", "alm:stale", {"link": "myserver"}),
                    ("info", "collector on myserver is collecting again", "alm:fresh", {"link": "myserver"})]
    assert w('{"c":"a:2","t":1.0,"l":"info","o":"x","m":"hi","q":0}').message == "hi"


def test_store_liveness_age(tmp_path):
    s = ac.Store(str(tmp_path / "c.db"))
    assert s.alive_age() is None
    s.touch()
    assert 0 <= s.alive_age() < 2


def test_feed_and_fields_travel_the_stream_and_old_lines_still_parse(tmp_path):
    import sqlite3
    db = tmp_path / "c.db"
    old = sqlite3.connect(db)                           # a collector store from before P2a
    old.execute("CREATE TABLE entries(seq INTEGER PRIMARY KEY AUTOINCREMENT, t REAL NOT NULL, level TEXT NOT NULL, "
                "source TEXT NOT NULL, message TEXT NOT NULL, quiet INTEGER NOT NULL DEFAULT 0)")
    old.execute("INSERT INTO entries(t, level, source, message) VALUES (1.0, 'info', 'x', 'before')")
    old.commit(); old.close()
    s = ac.Store(str(db))
    s.add(2.0, "warn", "sshd", "Invalid user x from 198.51.100.7 port 22", feed="sshd",
          fields={"ip": "198.51.100.7", "port": 22, "user": "x"}, family="security", kind="")
    s.flush()
    lines = run_stream(db)
    assert "f" not in lines[0] and "x" not in lines[0]                  # nothing to say: keys left out
    assert lines[1]["f"] == "sshd" and lines[1]["x"] == {"ip": "198.51.100.7", "port": 22, "user": "x"}
    e = sync.parse_collector(json.dumps(lines[1]))
    assert (e.feed, dict(e.fields)) == ("sshd", {"ip": "198.51.100.7", "port": 22, "user": "x"})
    legacy = sync.parse_collector('{"c":"a:1","t":5.0,"l":"warn","o":"sshd","m":"hi","q":0}')
    assert (legacy.feed, dict(legacy.fields)) == ("", {})
    assert lines[1]["g"] == "security" and "k" not in lines[1] and e.family == "security"
    assert legacy.family == "security"                                   # guessed from the source for old collectors
    odd = sync.parse_collector('{"c":"a:1","t":5.0,"l":"info","o":"x","m":"m","g":"nonsense","k":"feed:x:0"}')
    assert (odd.family, odd.kind) == ("app", "feed:x:0")
    assert sync.parse_collector('{"c":"a:1","t":5.0,"l":"info","o":"x","m":"m","x":"not an object"}').fields == {}


async def test_a_collector_follows_a_file_with_a_compiled_pattern_feed(tmp_path):
    from alm import pattern
    toml = (Path(ROOT) / "feeds" / "postfix.toml").read_text()
    toml = toml.replace('name   = "postfix"', 'name   = "mailfile"').replace(
        'journal = { SYSLOG_IDENTIFIER = "postfix/*" }', f'file = "{tmp_path}/mail.log"')
    (tmp_path / "mailfile.toml").write_text(toml)
    spec = pattern.compile_spec(pattern.load(tmp_path / "mailfile.toml"))
    (tmp_path / "feeds.json").write_text(json.dumps({"feeds": [spec]}))
    log = tmp_path / "mail.log"
    log.write_text("")
    db = tmp_path / "c.db"
    env = {**os.environ, "ALM_COLLECTOR_DB": str(db), "ALM_FEEDS_JSON": str(tmp_path / "feeds.json")}
    daemon = await asyncio.create_subprocess_exec(
        sys.executable, os.path.join(ROOT, "alm_collector.py"), "run", "--no-journal", "--file", f"{log}:mailfile",
        env=env, stderr=asyncio.subprocess.DEVNULL)
    try:
        await asyncio.sleep(1.0)
        with open(log, "a") as f:
            f.write("NOQUEUE: reject: RCPT from unknown[203.0.113.9]: 554 5.7.1 blocked\n")
        for _ in range(100):
            rows = run_stream(db) if db.exists() else []
            if rows:
                break
            await asyncio.sleep(0.1)
        assert rows and rows[0]["m"] == "rejected mail from 203.0.113.9 (554)"
        assert (rows[0]["f"], rows[0]["g"], rows[0]["k"], rows[0]["x"]["status"]) == ("mailfile", "mail", "feed:mailfile:0", 554)
    finally:
        daemon.terminate()
        await daemon.wait()


def test_the_stream_opens_with_a_hello_that_names_the_collectors_feeds(tmp_path):
    db = tmp_path / "c.db"
    ac.Store(str(db)).flush()
    out = subprocess.run([sys.executable, os.path.join(ROOT, "alm_collector.py"), "stream", "--db", str(db), "--once"],
                         capture_output=True, text=True, timeout=30).stdout.splitlines()
    first = json.loads(out[0])["hello"]
    assert first["v"] == 2 and first["store"] == ac.Store(str(db)).id
    names = {f["name"]: f for f in first["feeds"]}
    assert names["sshd"] == {"name": "sshd", "title": "OpenSSH server", "family": "security", "kind": "python"}
    assert names["postfix"]["kind"] == "pattern" and len(names["postfix"]["rev"]) == 6


def test_a_screen_keeps_the_catalogue_and_warns_once_about_a_newer_collector():
    from alm.engine import RainEngine
    e = RainEngine(mock=False)
    w = sync.CollectorWatch(e, "myserver")
    hello = {"hello": {"v": 2, "store": "abc", "feeds": [{"name": "postfix", "title": "Postfix mail server",
                                                          "family": "mail", "kind": "pattern", "rev": "eab68e"}]}}
    assert w(json.dumps(hello, separators=(",", ":"))) is None
    assert e.snapshot()["feeds"] == {"myserver": [{"name": "postfix", "title": "Postfix mail server", "family": "mail",
                                                   "kind": "pattern", "rev": "eab68e"}]}
    newer = json.dumps({"hello": {"v": 3, "feeds": []}}, separators=(",", ":"))
    w(newer)
    w(newer)
    assert [s.message for s in e.streams if s.source == "alm"] == [
        "collector on myserver speaks protocol 3, this screen 2: update this screen"]
    assert w('{"hello": "garbage"}') is None


def test_a_collector_started_after_downtime_records_one_gap(tmp_path):
    from alm.collector import Sink, Store, note_gap
    st = Store(str(tmp_path / "c.db"))
    sink = Sink(st)
    assert not note_gap(st, sink)                                  # a new store: no stamp, no gap
    st._db.execute("INSERT OR REPLACE INTO meta VALUES('alive', ?)", (repr(time.time() - 3900),))
    st._db.commit()
    assert note_gap(st, sink)
    (row,) = [r for r in st.after(0) if r[3] == "alm"]
    seq, t, level, source, message, quiet, feed_name, fields, family, kind = row
    f = json.loads(fields)
    assert kind == "alm:gap" and message.startswith("no data for 1h05") and 3895 <= f["to"] - f["from"] <= 3905
    assert not note_gap(st, sink)                                  # stamped again: once per start
    st.touch()
    assert not note_gap(st, sink)
