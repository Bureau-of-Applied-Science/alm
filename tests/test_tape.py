"""The tape, engine and data side (docs/spec/P8-tape.md, P8a)."""
import asyncio
import json

import pytest

from alm.engine import RainEngine
from alm.entry import Entry, facts, own_entry
from alm.history import History
from conftest import _REAL_SLEEP, cancel_and_reap  # noqa: E402


def rows(h):
    h.flush()
    return h.rows(0, 1e12)


# ---- step 1: landmark kinds ----------------------------------------------------------------------------------
def test_a_burst_is_an_alm_burst_landmark(clock):
    e = RainEngine(mock=False, history=History(":memory:"))
    for i in range(8):
        e.ingest_entry(Entry("info", "ufw", f"block TCP 45.33.32.156 -> :{i}", None, family="security",
                             fields=facts(ip="45.33.32.156", port=i), probe=True))
    (b,) = [r for r in rows(e.history) if r.source == "alm"]
    assert b.kind == "alm:burst" and dict(b.fields) == {"ip": "45.33.32.156", "n": 8}


def test_record_only_kinds_never_spawn(clock):
    e = RainEngine(mock=False, history=History(":memory:"))
    for kind in ("alm:back", "alm:gap"):
        assert e.ingest_entry(own_entry("info", "landmark " + kind, kind)) is None
    assert e.streams == [] and sorted(r.kind for r in rows(e.history)) == ["alm:back", "alm:gap"]


def test_desk_events_carry_their_kind(clock):
    e = RainEngine(mock=False, history=History(":memory:"))
    e.desk("input", "input after 2.1h quiet (touch)")
    (r,) = rows(e.history)
    assert (r.source, r.kind, dict(r.fields)) == ("desk", "desk:input", {"how": "input after 2.1h quiet (touch)"})


async def test_a_lost_link_and_its_return_are_landmarks(monkeypatch):
    from alm import follow
    real = asyncio.sleep
    monkeypatch.setattr(follow.asyncio, "sleep", lambda d: real(min(d, 0.02)))
    e = RainEngine(mock=False, history=History(":memory:"))
    t = asyncio.create_task(follow.follow_command(e, ["sh", "-c", "echo hello"], lambda l: None, "myserver journal",
                                                  link="myserver"))
    for _ in range(250):
        if any(r.kind == "alm:back" for r in rows(e.history)):
            break
        await _REAL_SLEEP(0.02)
    await cancel_and_reap(t)
    kinds = [(r.kind, dict(r.fields)) for r in rows(e.history) if r.source == "alm"]
    assert kinds[:2] == [("alm:lost", {"link": "myserver"}), ("alm:back", {"link": "myserver"})]
    assert not any("is back" in s.message for s in e.streams)     # recorded, never live
