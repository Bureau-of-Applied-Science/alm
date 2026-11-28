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


# ---- step 2: playback of any range ---------------------------------------------------------------------------
@pytest.fixture
def eng(clock):
    e = RainEngine(mock=False, history=History(":memory:"))
    e._q = e.subscribe()
    return e


def drain(e):
    out = []
    while not e._q.empty():
        out.append(e._q.get_nowait())
    return out


def seed(e, clock, n=60, span=3600, level="warn"):
    w = clock.wall()
    for i in range(n):
        e.history.add(w - span + i * span / n, level, "sshd", f"m{i}", "sshd", {}, "security")
    e.history.flush()


def test_a_range_plays_with_its_kind_and_speed_in_the_event(eng, clock):
    seed(eng, clock)
    w = clock.wall()
    assert eng.play_range(w - 3000, w - 1200)
    ev = [x for x in drain(eng) if x["type"] == "playback"][-1]
    assert (ev["kind"], ev["speed"], ev["from"], ev["to"]) == ("range", "1", w - 3000, w - 1200)
    from alm.playback import playback_duration
    assert eng.playback.duration_s == pytest.approx(playback_duration(1800))


@pytest.mark.parametrize("speed,factor", [("half", 2.0), ("1", 1.0), ("2", 0.5)])
def test_speeds_scale_the_duration_and_keep_the_budget(eng, clock, speed, factor):
    from alm.playback import BUDGET_PER_S, playback_duration
    seed(eng, clock, n=3000, level="info")
    w = clock.wall()
    assert eng.play_range(w - 3600, w, speed=speed)
    pb = eng.playback
    assert pb.duration_s == pytest.approx(playback_duration(3600) * factor)
    assert pb.planned <= BUDGET_PER_S * pb.duration_s + 2               # a slower playback shows a fuller digest


def test_real_time_plays_everything_and_is_refused_over_30_minutes(eng, clock):
    seed(eng, clock, n=200, span=600, level="info")
    w = clock.wall()
    assert not eng.start_playback(3600, speed="real")                  # an hour at 1:1: refused
    assert eng.play_range(w - 600, w, speed="real")
    assert eng.playback.rate == pytest.approx(1.0) and eng.playback.planned == 200


def test_ranges_are_validated_and_clamped(eng, clock):
    seed(eng, clock, span=600)
    w = clock.wall()
    assert not eng.play_range(w - 5, w)                                 # under 10 s
    assert not eng.play_range(w - 100, w, speed="4") and not eng.play_range(w - 100, w, speed=["1"])
    assert not eng.play_range("x", w) and not eng.play_range(w - 100, w, kind="nope")
    assert eng.play_range(w - 86400 * 3, w + 999)                       # clamped to the record and to now
    pb = eng.playback
    assert pb.v_end == w and pb.v_start == pytest.approx(w - 600 - 60)
    assert eng.start_playback(300) and eng.playback.kind == "window" and eng.playback.v_start == w - 300   # windows keep length


def test_window_away_and_trace_kinds(eng, clock):
    seed(eng, clock)
    eng.start_playback(300)
    assert eng.playback.kind == "window"
    eng.start_playback(600, flagged_only=True)
    assert eng.playback.kind == "away"
    eng.set_trace("ip", "198.51.100.7")
    eng.start_playback(86400, trace=True)
    assert eng.playback.kind == "trace"


# ---- step 3: seek and speed ----------------------------------------------------------------------------------
def spawned(e):
    return [x["message"] for x in drain(e) if x["type"] == "spawn"]


def play_through(e, clock, secs, step=0.25):
    for _ in range(int(secs / step)):
        clock.t += step
        e._playback_tick()


def test_a_forward_seek_continues_from_the_target_and_shows_nothing_twice(eng, clock):
    seed(eng, clock, n=40, span=300, level="error")                     # errors: every one is planned
    w = clock.wall()
    eng.start_playback(300)                                              # 30 s at 10x
    play_through(eng, clock, 5)                                          # head at -250
    seen = spawned(eng)
    assert eng.seek_playback(w - 100)
    ev = [x for x in drain(eng) if x["type"] == "playback"][-1]
    assert ev["state"] == "seek" and ev["virtual_now"] == pytest.approx(w - 100)
    play_through(eng, clock, 20)
    later = spawned(eng)
    assert later and not set(seen) & set(later)
    jumped = {f"m{i}" for i in range(40) if w - 250 < w - 300 + i * 7.5 <= w - 100}
    assert not jumped & set(later)                                       # the jumped span is not played
    assert all(int(m[1:]) * 7.5 - 300 > -100 for m in later)            # only what comes after the target


def test_a_backward_seek_replays_from_the_target(eng, clock):
    seed(eng, clock, n=40, span=300, level="error")
    w = clock.wall()
    eng.start_playback(300)
    play_through(eng, clock, 20)                                         # head at -100
    first = spawned(eng)
    shown = eng.playback.shown
    assert eng.seek_playback(w - 250)
    play_through(eng, clock, 2)
    again = spawned(eng)
    assert again and set(again) <= set(first)                            # replayed, on purpose
    assert eng.playback.shown > shown                                    # and counted


def test_a_held_playback_seeks_and_stays_held(eng, clock):
    seed(eng, clock, n=40, span=300, level="error")
    w = clock.wall()
    eng.start_playback(300)
    play_through(eng, clock, 3)
    eng.pause_playback()
    assert eng.seek_playback(w - 50)
    pb = eng.playback
    assert pb.paused and pb.virtual_now(clock.t + 100) == pytest.approx(w - 50)
    assert not eng.seek_playback(w + 10) and not eng.seek_playback("x") and not eng.seek_playback(True)


def test_a_speed_change_keeps_the_head(eng, clock):
    seed(eng, clock, n=40, span=300, level="error")
    eng.start_playback(300)
    play_through(eng, clock, 6)
    head = eng.playback.virtual_now(clock.t)
    assert eng.set_playback_speed("half")
    pb = eng.playback
    assert pb.virtual_now(clock.t) == pytest.approx(head) and pb.rate == pytest.approx(5) and pb.speed == "half"
    assert [x["state"] for x in drain(eng) if x["type"] == "playback"][-1] == "speed"
    assert eng.set_playback_speed("real") and pb.rate == pytest.approx(1)
    eng.start_playback(3600)
    assert not eng.set_playback_speed("real") and not eng.set_playback_speed("9")


# ---- step 4: the cue -----------------------------------------------------------------------------------------
def test_the_cue_is_validated_shared_and_can_track_now(eng, clock):
    seed(eng, clock, span=3600)
    w = clock.wall()
    assert eng.set_cue(w - 1800, w - 600)
    assert eng.snapshot()["cue"] == {"in": w - 1800, "out": w - 600}
    assert [x for x in drain(eng) if x["type"] == "cue"] == [{"type": "cue", "in": w - 1800, "out": w - 600}]
    assert eng.set_cue(w - 300, "now") and eng.cue["out"] == "now"
    assert eng.set_cue(w - 300, w) and eng.cue["out"] == "now"           # a cue reaching now tracks it
    for bad in [(w - 100, w - 200), (w - 100, w + 60), (w - 7200, w - 100), ("x", w), (w - 100, "later"), (True, w)]:
        assert not eng.set_cue(*bad), bad
    assert eng.cue_clear() and eng.cue is None and not eng.cue_clear()
    assert [x for x in drain(eng) if x["type"] == "cue"][-1] == {"type": "cue", "in": None}


# ---- step 5: the rollup --------------------------------------------------------------------------------------
def rollup_truth(h):
    from alm.feeds.journal import family_for_source
    out = {}
    for t, level, source, family in h._db.execute("SELECT t, level, source, family FROM entries"):
        k = (int(t // 60), source, family or family_for_source(source), level)
        out[k] = out.get(k, 0) + 1
    return sorted(k + (n,) for k, n in out.items())


def test_the_rollup_equals_a_group_by_after_inserts_resyncs_pruning_and_the_row_cap():
    import random
    rnd = random.Random(5)
    h = History(":memory:", keep_s=3 * 3600, max_rows=1500)
    base = 1_800_000_000.0
    sources = [("sshd", "security"), ("caddy", "web"), ("CRON", ""), ("kernel", "system"), ("postfix/smtpd", "mail")]
    batches = []
    for b in range(12):
        batch = []
        for _ in range(rnd.randint(50, 400)):
            t = base + rnd.uniform(0, 5 * 3600)
            src, fam = rnd.choice(sources)
            batch.append((round(t, 3), rnd.choice(["info", "warn", "error", "debug"]), src, f"m{rnd.randint(0, 40)}", "", fam))
        batches.append(batch)
        for t, lv, src, msg, feed, fam in batch + (batches[b - 1][:60] if b else []):   # re-synced duplicates
            h.add(t, lv, src, msg, feed, {}, fam)
        h.flush()
        assert h.rollup_rows() == rollup_truth(h), f"after batch {b}"
        if b in (4, 8):
            h.prune(base + 5 * 3600)                                    # retention, then the row cap
            assert h.rollup_rows() == rollup_truth(h), f"after prune {b}"
    h.prune(base + 5 * 3600)
    assert h.count() <= 1500 and h.rollup_rows() == rollup_truth(h)


def test_the_rollup_is_built_once_for_an_existing_store(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    h = History(db)
    for i in range(500):
        h.add(1_800_000_000 + i * 7, "info", "sshd", f"m{i}", "sshd", {}, "security")
    h.close()
    c = sqlite3.connect(db)
    c.execute("DROP TABLE rollup")                                     # a store from before P8
    c.commit(); c.close()
    h = History(db)
    assert h.rollup_rows() == rollup_truth(h) and sum(r[4] for r in h.rollup_rows()) == 500
    h.add(1_800_010_000, "warn", "sshd", "new", "sshd", {}, "security")
    h.close()
    h = History(db)                                                    # not rebuilt, still exact
    assert h.rollup_rows() == rollup_truth(h)
