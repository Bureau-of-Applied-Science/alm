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


# ---- step 6: the query ---------------------------------------------------------------------------------------
BASE = 1_800_000_000.0


def store(entries):
    h = History(":memory:")
    for t, level, source, family, *rest in entries:
        h.add(t, level, source, rest[0] if rest else f"{source} {t}", "", rest[1] if len(rest) > 1 else {}, family,
              rest[2] if len(rest) > 2 else "")
    h.flush()
    return h


def test_tracks_are_the_four_busiest_families_in_fixed_order_plus_other():
    fams = [("sshd", "security", 50), ("caddy", "web", 40), ("CRON", "jobs", 30), ("pg", "data", 20),
            ("postfix", "mail", 5), ("kernel", "system", 3)]
    h = store([(BASE + i * 30, "info", s, f) for s, f, k in fams for i in range(k)])
    r = h.tape(BASE, BASE + 3600, 60, now=BASE + 3600)
    assert [t["family"] for t in r["tracks"]] == ["security", "web", "jobs", "data", "other"]
    totals = {t["family"]: sum(c[0] for c in t["data"]) for t in r["tracks"]}
    assert totals == {"security": 50, "web": 40, "jobs": 30, "data": 20, "other": 8}
    assert r["slice"] == 60 and r["slices"] == 60 and r["oldest"] == BASE


def test_warn_and_error_are_counted_per_slice():
    h = store([(BASE + 5, "info", "sshd", "security"), (BASE + 6, "warn", "sshd", "security"),
               (BASE + 70, "error", "sshd", "security")])
    (track,) = h.tape(BASE, BASE + 300, 5, now=BASE + 300)["tracks"]
    assert track["data"][:2] == [[2, 1, 0], [1, 0, 1]]


def test_slices_under_a_minute_come_from_the_entries():
    h = store([(BASE + i * 2, "info", "sshd", "security") for i in range(450)])        # 15 minutes
    r = h.tape(BASE, BASE + 900, 900, now=BASE + 900)
    assert r["slice"] == 1 and [c[0] for c in r["tracks"][0]["data"][:4]] == [1, 0, 1, 0]


def test_long_spans_use_the_ten_minute_rollup():
    h = store([(BASE + i * 600, "info", "sshd", "security") for i in range(7 * 144)])
    r = h.tape(BASE, BASE + 7 * 86400, 1000, now=BASE + 7 * 86400)
    assert r["slice"] == 600 and sum(c[0] for c in r["tracks"][0]["data"]) == 7 * 144
    assert h.rollup_rows("rollup10")[0][0] == int(BASE // 600)


def test_muted_entries_are_left_out_and_counted():
    h = store([(BASE + i, "info", "CRON", "jobs") for i in range(10)] + [(BASE + i, "info", "sshd", "security") for i in range(4)])
    r = h.tape(BASE, BASE + 600, 10, mute=frozenset({"family:jobs"}), now=BASE + 600)
    assert [t["family"] for t in r["tracks"]] == ["security"] and r["muted"] == 10
    r = h.tape(BASE, BASE + 600, 10, mute=frozenset({"source:sshd"}), now=BASE + 600)
    assert [t["family"] for t in r["tracks"]] == ["jobs"] and r["muted"] == 4


def test_landmarks_gaps_and_rare_errors():
    burst = lambda t, ip: (t, "error", "alm", "app", f"{ip} hit us 9x", {"ip": ip, "n": 9}, "alm:burst")
    e = [burst(BASE + 100, "198.51.100.7"), burst(BASE + 110, "198.51.100.8"), burst(BASE + 1900, "198.51.100.9"),
         (BASE + 500, "warn", "alm", "app", "no data for 5m", {"from": int(BASE + 200), "to": int(BASE + 500)}, "alm:gap"),
         (BASE + 700, "warn", "desk", "app", "input after 2h quiet", {"how": "x"}, "desk:input"),
         (BASE + 800, "warn", "alm", "app", "lost myserver, retrying", {"link": "myserver"}, "alm:lost")]
    e += [(BASE + 1000 + i, "error", "sshd", "security", f"kex failed {i}") for i in range(10)]    # common: not rare
    e += [(BASE + 1200, "error", "kernel", "system", "nvme0: I/O timeout")]                       # rare
    h = store(e)
    r = h.tape(BASE, BASE + 3600, 60, now=BASE + 3600)
    marks = [(m["type"], m["n"], m["detail"]) for m in r["landmarks"]]
    assert ("burst", 2, "198.51.100.7") in marks and ("burst", 1, "198.51.100.9") in marks    # merged per slice
    assert ("gap", 1, "5M") in marks and ("desk", 1, "input") in marks and ("lost", 1, "myserver") in marks
    assert [m for m in marks if m[0] == "error"] == [("error", 1, "kernel nvme0: I/O timeout")]
    assert r["gaps"] == [{"from": int(BASE + 200), "to": int(BASE + 500)}]
    assert sum(c[0] for t in r["tracks"] for c in t["data"]) == 11          # ALM's own and desk are not density


def test_landmarks_are_capped_keeping_the_rarest_types():
    from alm import tape
    e = [(BASE + i * 10, "warn", "alm", "app", f"lost l{i}", {"link": f"l{i}"}, "alm:lost") for i in range(300)]
    e += [(BASE + 5, "warn", "alm", "app", "gap", {"from": int(BASE), "to": int(BASE + 5)}, "alm:gap")]
    h = store(e)
    r = h.tape(BASE, BASE + 3000, 2000, now=BASE + 3000)
    assert len(r["landmarks"]) == tape.MAX_LANDMARKS and any(m["type"] == "gap" for m in r["landmarks"])


# ---- the marks reel (docs/spec/P8d-marks.md) ------------------------------------------------------------------
def own(t, kind, **fields):
    return (t, "warn", "alm", "app", f"{kind} {t}", fields, kind)


def reel(h, **kw):
    kw.setdefault("now", BASE + 86400)
    return [(m["type"], m["n"], m["detail"]) for m in h.marks(**kw)["marks"]]


def test_marks_cover_the_record_and_bursts_merge_only_by_address():
    h = store([own(BASE + 10, "alm:burst", ip="198.51.100.7", n=9), own(BASE + 20, "alm:burst", ip="198.51.100.8", n=9),
               own(BASE + 30, "alm:burst", ip="198.51.100.7", n=9), own(BASE + 50000, "alm:burst", ip="198.51.100.7", n=9)])
    r = h.marks(now=BASE + 86400)
    assert [(m["detail"], m["n"], m["t"]) for m in r["marks"]] == [
        ("198.51.100.7", 2, BASE + 10), ("198.51.100.8", 1, BASE + 20), ("198.51.100.7", 1, BASE + 50000)]
    assert len({m["key"] for m in r["marks"]}) == 3 and r["oldest"] == BASE + 10 and r["trace_marks"] is None


def test_a_loss_and_its_return_are_one_mark_with_its_length():
    h = store([own(BASE + 100, "alm:back", link="old"),                                    # its loss is not recorded
               own(BASE + 1000, "alm:lost", link="myserver"), own(BASE + 1245, "alm:back", link="myserver"),
               own(BASE + 3000, "alm:stale", link="myserver"), own(BASE + 3005, "alm:fresh", link="myserver"),
               own(BASE + 5000, "alm:lost", link="myserver"),                              # never returned: restarted
               own(BASE + 9000, "alm:lost", link="myserver")])
    assert reel(h) == [("link", 1, "myserver 4M"), ("stale", 1, "myserver 5S"), ("lost", 1, "myserver"),
                       ("lost", 1, "myserver")]
    assert reel(h, down=["myserver"])[-2:] == [("lost", 1, "myserver"), ("link", 1, "myserver DOWN")]
    assert h.marks(now=BASE + 86400)["marks"][0]["to"] == BASE + 1245


def test_rare_errors_are_rare_in_the_record_and_muted_ones_are_absent(monkeypatch):
    from alm import tape
    e = [(BASE + 1000 + i * 4000, "error", "sshd", "security", f"kex failed {i}") for i in range(10)]
    e += [(BASE + 1200, "error", "kernel", "system", "nvme0: I/O timeout")]
    h = store(e)
    assert reel(h) == [("error", 1, "kernel nvme0: I/O timeout")]          # sshd's are 4000 s apart, still common
    assert reel(h, mute=frozenset({"family:system"})) == [] == reel(h, mute=frozenset({"source:kernel"}))
    monkeypatch.setattr(tape, "RARE_SCAN", 3)                             # only the newest errors are looked at
    assert len(reel(h)) == 3


def test_the_cap_keeps_the_rare_types_and_the_newest():
    from alm import tape
    e = [own(BASE + i * 400, "alm:lost", link="myserver") for i in range(tape.MAX_MARKS + 20)]
    e += [own(BASE + 5, "alm:burst", ip="198.51.100.7", n=9)]
    h = store(e)
    m = h.marks(now=BASE + 10 ** 7)["marks"]
    assert len(m) == tape.MAX_MARKS and m[0]["type"] == "burst"
    assert m[-1]["t"] == BASE + (tape.MAX_MARKS + 19) * 400 and m[1]["t"] > BASE + 400 * 15


def test_the_traced_values_first_and_last_appearance_in_the_record():
    e = [(BASE + 100 + i * 4000, "warn", "sshd", "security", f"m{i}", {"ip": "198.51.100.7"}) for i in range(4)]
    h = store(e)
    r = h.marks(now=BASE + 86400, trace=("ip", "198.51.100.7"))
    assert [(m["key"], m["t"]) for m in r["trace_marks"]] == [("trace:first", BASE + 100), ("trace:last", BASE + 12100)]
    assert h.marks(now=BASE + 86400, trace=("ip", "198.51.100.9"))["trace_marks"] == []


@pytest.mark.filterwarnings("ignore::DeprecationWarning", "ignore::UserWarning")
def test_the_marks_query_answers_the_asking_socket(clock):
    from fastapi.testclient import TestClient
    from alm.web import create_app
    e = RainEngine(mock=False, history=store([own(BASE, "alm:burst", ip="198.51.100.7", n=9)]))
    with TestClient(create_app(e)) as client, client.websocket_connect("/ws") as a:
        a.receive_json()
        a.send_json({"action": "tape_marks", "id": 3})
        while (m := a.receive_json())["type"] != "tape_marks":
            pass
        assert m["id"] == 3 and m["marks"][0]["detail"] == "198.51.100.7"


@pytest.mark.filterwarnings("ignore::DeprecationWarning", "ignore::UserWarning")
def test_the_tape_query_answers_only_the_asking_socket(clock):
    from fastapi.testclient import TestClient
    from alm.web import create_app
    e = RainEngine(mock=False, history=store([(BASE + i, "info", "sshd", "security") for i in range(5)]))
    with TestClient(create_app(e)) as client, client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
        a.receive_json(); b.receive_json()
        a.send_json({"action": "tape_query", "id": 7, "from": BASE, "to": BASE + 600, "slices": 10})
        while (m := a.receive_json())["type"] != "tape":
            pass
        assert m["id"] == 7 and m["tracks"][0]["family"] == "security"
        b.send_json({"action": "set_pref", "key": "dim", "value": 2})          # b hears its own events, never a tape
        while (x := b.receive_json())["type"] != "prefs":
            assert x["type"] != "tape"


@pytest.mark.slow
def test_a_week_on_a_five_million_row_store_answers_in_about_a_tenth_of_a_second(tmp_path):
    """The budget of docs/spec/P8-tape.md 3.2 on a synthetic worst case: 5M entries over 7 days, 23 sources active
    every minute (measured 2026-11-27: about 100 to 130 ms; the test allows 300 ms for a slower machine)."""
    import sqlite3
    import time as _t
    db = tmp_path / "big.db"
    History(db).close()
    c = sqlite3.connect(db)
    c.execute("""WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 4999999)
        INSERT INTO entries(t, level, source, message, feed, fields, family, kind)
        SELECT ? + i * 0.12096, CASE i % 20 WHEN 0 THEN 'error' WHEN 1 THEN 'warn' ELSE 'info' END, 'src' || (i % 23),
               'm' || i, '', '', CASE i % 23 WHEN 0 THEN 'security' WHEN 1 THEN 'web' WHEN 2 THEN 'jobs' ELSE 'app' END, ''
        FROM n""", (BASE - 7 * 86400,))
    c.execute("DROP TABLE rollup")
    c.execute("DROP TABLE rollup10")
    c.commit(); c.close()
    h = History(db)                                        # builds both rollups once
    best = min(_timed(lambda: h.tape(BASE - 7 * 86400, BASE, 1000, now=BASE)) for _ in range(3))
    assert best < 0.3, best


@pytest.mark.slow
def test_the_marks_of_a_five_million_row_store_answer_quickly(tmp_path):
    """docs/spec/P8d-marks.md 7: under 100 ms without trace; the test allows 300 ms for a slower machine."""
    import sqlite3
    db = tmp_path / "big.db"
    History(db).close()
    c = sqlite3.connect(db)
    c.execute("""WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 4999999)
        INSERT INTO entries(t, level, source, message, feed, fields, family, kind)
        SELECT ? + i * 0.12096, CASE i % 20 WHEN 0 THEN 'error' WHEN 1 THEN 'warn' ELSE 'info' END, 'src' || (i % 23),
               'm' || i, '', '', 'app', '' FROM n""", (BASE - 7 * 86400,))
    c.commit(); c.close()
    h = History(db)
    best = min(_timed(lambda: h.marks(now=BASE)) for _ in range(3))
    print(f"marks on 5M rows: {best * 1000:.0f} ms")
    assert best < 0.3, best


def _timed(fn):
    import time as _t
    t = _t.perf_counter()
    fn()
    return _t.perf_counter() - t


def test_the_trace_density_and_its_first_and_last_appearance():
    e = [(BASE + 100 + i * 60, "warn", "sshd", "security", f"m{i}", {"ip": "198.51.100.7" if i % 2 else "198.51.100.8"})
         for i in range(10)]
    h = store(e)
    r = h.tape(BASE, BASE + 3600, 60, now=BASE + 3600, trace=("ip", "198.51.100.7"))
    assert sum(r["trace"]) == 5
    tr = [m for m in r["landmarks"] if m["type"] == "trace"]
    assert [m["detail"] for m in tr] == ["first 198.51.100.7", "last 198.51.100.7"]
    assert h.tape(BASE, BASE + 3600, 60, now=BASE + 3600)["trace"] is None


def test_landmark_play_centres_on_the_moment(eng, clock):
    seed(eng, clock)
    w = clock.wall()
    assert eng.landmark_play(w - 1000, 300)
    pb = eng.playback
    assert (pb.kind, pb.v_start, pb.v_end) == ("landmark", w - 1150, w - 850)
    assert not eng.landmark_play("x", 300) and not eng.landmark_play(w, -1)


# ---- fast-forward through quiet (asked for during P8) ----------------------------------------------------------
def test_playback_fast_forwards_through_quiet_and_says_how_far(eng, clock):
    w = clock.wall()
    for t in (w - 3500, w - 3490, w - 600):                              # two early, then fifty quiet minutes
        eng.history.add(t, "error", "sshd", f"e{t}", "sshd", {}, "security")
    eng.history.flush()
    eng.start_playback(3600)                                             # 90 s at 40x
    play_through(eng, clock, 3)                                          # the first two appear
    assert len(spawned(eng)) == 2
    drain(eng)
    play_through(eng, clock, 2.5)                                        # a breath of quiet, then the jump
    evs = drain(eng)
    skips = [x for x in evs if x["type"] == "playback" and x["state"] == "skip"]
    assert skips[0]["skip_to"] == pytest.approx(w - 600 - 0.75 * 40)   # 1 h in 90 s: 40x
    assert skips[0]["virtual_now"] == pytest.approx(skips[0]["skip_to"], abs=1)
    assert [x["message"] for x in evs if x["type"] == "spawn"] == [f"e{w - 600}"]   # within seconds, not after 70
    assert skips[-1]["skip_to"] == pytest.approx(w)                      # and the empty tail is skipped to the end


def test_fast_forward_is_a_preference(eng, clock):
    w = clock.wall()
    eng.history.add(w - 3500, "error", "sshd", "early")
    eng.history.add(w - 600, "error", "sshd", "late")
    eng.set_pref("skip_quiet", False)
    eng.start_playback(3600)
    play_through(eng, clock, 5)
    assert not [x for x in drain(eng) if x.get("state") == "skip"]
    assert eng.playback.virtual_now(clock.t) == pytest.approx(w - 3600 + 5 * eng.playback.rate)


def test_old_alm_and_desk_entries_get_their_kinds_once(tmp_path):
    import sqlite3
    db = tmp_path / "h.db"
    History(db).close()
    c = sqlite3.connect(db)
    for i, (src, msg) in enumerate([("alm", "198.51.100.7 hit us 8x in 60s (caddy)"), ("alm", "lost myserver collector, retrying"),
                                    ("alm", "collector on myserver is not collecting"), ("desk", "screensaver opened"),
                                    ("desk", "input after 2m quiet (touch)"), ("desk", "dismissed by Escape"),
                                    ("alm", "something else"), ("sshd", "198.51.100.7 hit us 8x")]):
        c.execute("INSERT INTO entries(t, level, source, message) VALUES (?, 'warn', ?, ?)", (BASE + i, src, msg))
    c.commit(); c.close()
    h = History(db)
    got = [(r.source, r.kind, dict(r.fields)) for r in h.rows(0, 1e12)]
    assert got[:6] == [("alm", "alm:burst", {"ip": "198.51.100.7", "n": 8}), ("alm", "alm:lost", {"link": "myserver"}),
                       ("alm", "alm:stale", {"link": "myserver"}), ("desk", "desk:opened", {"how": "screensaver opened"}),
                       ("desk", "desk:input", {"how": "input after 2m quiet (touch)"}),
                       ("desk", "desk:dismissed", {"how": "dismissed by Escape"})]
    assert got[6][1] == "" and got[7][1] == ""
    assert h._kind_backfill() == 0
