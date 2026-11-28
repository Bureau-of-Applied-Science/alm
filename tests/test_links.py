"""Links and meters: the engine state the control module's LINK bank and channel strips show
(docs/spec/P4-module-glass.md section 7)."""
import asyncio

from alm import engine as rain_engine
from alm.engine import RainEngine
from alm.entry import Entry
from conftest import _REAL_SLEEP, cancel_and_reap  # noqa: E402


def drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def test_a_link_opens_retrying_turns_ok_on_a_line_and_retrying_on_loss(clock):
    e = RainEngine(mock=False)
    q = e.subscribe()
    e.link_open("myserver", heartbeat=True)
    assert e.links_state() == {"myserver": {"state": "retrying", "last": None, "version": None}}
    e.link_seen("myserver")
    e.link_seen("myserver")                                   # no event for a line that changes nothing
    e.link_version("myserver", 2)
    e.link_lost("myserver")
    states = [x["links"]["myserver"]["state"] for x in drain(q) if x["type"] == "links"]
    assert states == ["retrying", "ok", "ok", "retrying"]
    assert e.snapshot()["links"]["myserver"]["version"] == 2


def test_a_link_with_heartbeats_goes_down_after_three_missed(clock):
    e = RainEngine(mock=False)
    e.link_open("myserver", heartbeat=True)
    e.link_open("local")
    e.link_seen("myserver"); e.link_seen("local")
    clock.t += 44
    e._reap(clock.t)
    assert e.links["myserver"]["state"] == "ok"
    clock.t += 2
    e._reap(clock.t)
    assert e.links["myserver"]["state"] == "down" and e.links["local"]["state"] == "ok"   # a file has no heartbeat
    e.link_seen("myserver")
    assert e.links["myserver"]["state"] == "ok"


def test_meters_count_by_the_entrys_own_time_live_and_synced(clock):
    e = RainEngine(mock=False)
    now = clock.wall()
    for i in range(30):
        e.ingest_entry(Entry("info", "ufw", f"block {i}", now - i, family="security"))
    for i in range(10):
        e.record_entry(Entry("info", "caddy", f"GET {i}", now - 5, family="web"))        # synced, recent
    for i in range(500):
        e.record_entry(Entry("info", "sshd", f"old {i}", now - 3600, family="security"))  # a backlog: not a rate
    e.record_entry(Entry("info", "CRON", "two days ago", now - 2 * 86400, family="jobs"))  # no strip at all
    e.ingest_entry(Entry("info", "kernel", "no stamp"))                                  # arrival time
    e.ingest("info", "alm", "lost myserver, retrying")                                  # ALM's own: no strip
    assert e.meters() == [{"source": "ufw", "family": "security", "rate": 30.0},
                          {"source": "caddy", "family": "web", "rate": 10.0},
                          {"source": "kernel", "family": "app", "rate": 1.0},
                          {"source": "sshd", "family": "security", "rate": 0.0}]          # quiet, still a strip
    clock.t += 61
    assert [m["rate"] for m in e.meters()] == [0.0] * 4
    clock.t += 86400
    assert e.meters() == [] and e.snapshot()["meters"] == []


def test_sources_of_the_last_day_come_from_history_at_start(clock, tmp_path):
    from alm.history import History
    h = History(tmp_path / "h.db")
    h.add(clock.wall() - 3600, "info", "postfix/smtpd", "x", "postfix", {}, "mail")
    h.add(clock.wall() - 3 * 86400, "info", "old", "x")
    h.add(clock.wall() - 60, "warn", "desk", "input")
    h.flush()
    e = RainEngine(mock=False, history=h)
    assert e.meters() == [{"source": "postfix/smtpd", "family": "mail", "rate": 0.0}]
    assert isinstance(e.snapshot()["screen"], str)


def test_meters_are_broadcast_every_two_seconds_while_someone_listens(clock):
    e = RainEngine(mock=False)
    e.ingest_entry(Entry("info", "ufw", "block", clock.wall(), family="security"))
    e._reap(clock.t)                                          # nobody listening: nothing sent, nothing kept
    q = e.subscribe()
    clock.t += 2.1
    e._reap(clock.t)
    clock.t += 0.5
    e._reap(clock.t)
    (m,) = [x for x in drain(q) if x["type"] == "meters"]
    assert m["sources"][0]["source"] == "ufw" and "links" in m


async def test_follow_command_reports_the_link(monkeypatch):
    from alm import follow
    real = asyncio.sleep
    monkeypatch.setattr(follow.asyncio, "sleep", lambda d: real(min(d, 0.02)))
    e = RainEngine(mock=False)
    t = asyncio.create_task(follow.follow_command(e, ["sh", "-c", "echo hello"], lambda l: None, "fake host",
                                                  link="myserver", heartbeat=True))
    for _ in range(250):
        if e.links.get("myserver", {}).get("state") == "retrying" and e.links["myserver"]["last"]:
            break
        await _REAL_SLEEP(0.02)
    await cancel_and_reap(t)
    assert e.links["myserver"]["last"] is not None and e.links["myserver"]["state"] == "retrying"


def test_the_collector_hello_sets_the_version():
    from alm.sync import CollectorWatch
    e = RainEngine(mock=False)
    e.link_open("myserver", heartbeat=True)
    CollectorWatch(e, "myserver")('{"hello":{"v":2,"store":"x","feeds":[]}}')
    assert e.links["myserver"]["version"] == 2
