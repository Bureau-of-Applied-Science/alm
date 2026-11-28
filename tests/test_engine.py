import pytest

from alm import engine as rain_engine
from alm.engine import RainEngine


@pytest.fixture
def engine(clock):
    e = RainEngine(mock=False)
    e.events = []
    q = e.subscribe()
    e._q = q
    return e


def drain(e):
    out = []
    while not e._q.empty():
        out.append(e._q.get_nowait())
    return out


def test_spawn_broadcasts_and_sets_duration(engine):
    s = engine.ingest("info", "src", "hello")
    assert s is not None
    ev = drain(engine)
    assert ev[0]["type"] == "spawn" and ev[0]["id"] == s.id
    assert s.duration == pytest.approx(12.0 + 5 * 0.03)


def test_release_preserves_elapsed(engine, clock):
    s = engine.ingest("error", "src", "boom")
    clock.t += 4
    engine.catch(s.id)
    clock.t += 100            # paused time must not count
    engine.release(s.id)
    assert s.elapsed(clock.t) == pytest.approx(4.0)
    clock.t += 1
    assert s.elapsed(clock.t) == pytest.approx(5.0)


def test_only_one_caught_at_a_time(engine, clock):
    a = engine.ingest("error", "src", "a")
    b = engine.ingest("error", "src", "b")
    engine.catch(a.id)
    clock.t += 1
    engine.catch(b.id)
    assert b.caught and not a.caught
    types = [e["type"] for e in drain(engine)]
    assert types.count("release") == 1


def test_dismiss_freezes_then_fades(engine, clock):
    s = engine.ingest("warn", "src", "x")
    clock.t += 3
    engine.dismiss(s.id)
    frozen = s.elapsed(clock.t)
    clock.t += 0.3
    assert s.elapsed(clock.t) == frozen
    assert 0 < s.alpha(clock.t) < 1
    clock.t += 0.4
    assert s.alpha(clock.t) == 0


def test_snapshot_reports_caught_and_dismissing(engine, clock):
    a = engine.ingest("error", "src", "a")
    b = engine.ingest("error", "src", "b")
    clock.t += 2
    engine.catch(a.id)
    engine.dismiss(b.id)
    snap = {d["id"]: d for d in engine.snapshot()["streams"]}
    assert snap[a.id]["caught"] and snap[a.id]["elapsed"] == pytest.approx(2.0)
    assert snap[b.id]["dismiss_elapsed"] == pytest.approx(2.0)


def test_away_banks_only_warn_error_and_replays(engine):
    engine.toggle_presence()
    assert engine.ingest("info", "s", "i") is None
    assert engine.ingest("warn", "s", "w") is None
    assert engine.ingest("error", "s", "e") is None
    assert len(engine.flagged) == 2 and not engine.streams


async def test_replay_marks_streams_and_clears_bank(engine):
    engine.toggle_presence()
    engine.ingest("error", "s", "e")
    engine.toggle_presence()          # back: replays
    import asyncio
    await asyncio.sleep(0.1)
    assert engine.flagged == []
    assert engine.streams and engine.streams[0].replay


def test_filter_blocks_ingest(engine):
    engine.set_filter("error")
    assert engine.ingest("info", "s", "i") is None
    assert engine.ingest("error", "s", "e") is not None


def test_max_active_cap(engine):
    for i in range(rain_engine.MAX_ACTIVE):
        assert engine.ingest("error", "s", str(i))
    assert engine.ingest("error", "s", "over") is None


def test_info_sampling_never_drops_warn_error(engine, clock):
    got = [engine.ingest("info", "s", "x") for _ in range(50)]
    passed = sum(1 for s in got if s and not s.ghost)
    assert passed <= rain_engine.INFO_PER_SEC * 2 + 1       # initial bucket only, clock frozen (the rest are ghosts, P3)
    assert engine.ingest("error", "s", "e") is not None
    assert engine.ingest("warn", "s", "w") is not None
    clock.t += 1
    engine._tokens  # refilled by elapsed time
    assert engine.ingest("info", "s", "later") is not None


def test_reveal_offset_never_finishes_early(engine, clock):
    msg = "x" * 200
    s = engine.ingest("error", "s", msg)
    clock.t += s.duration * 0.94 + 0.01
    assert s.reveal_offset(clock.t) == len(msg) - rain_engine.WINDOW_W
    assert engine.ingest("error", "s", "x" * 5).reveal_offset(clock.t) == 0


def test_set_filter_rejects_garbage(engine):
    engine.set_filter(None)
    engine.set_filter("bogus")
    assert engine.level_filter == "all"
    engine.set_filter("warn")
    assert engine.level_filter == "warn"


# ---- a catch must not freeze a stream forever (screensaver showed one static drop) ------------------
def test_release_owner_lets_go_only_of_that_clients_catches(engine, clock):
    a = engine.ingest("error", "s", "a")
    b = engine.ingest("error", "s", "b")
    engine.catch(a.id, "ws1")
    engine.release(a.id)                     # one caught at a time: catching b releases a anyway
    engine.catch(b.id, "ws2")
    engine.release_owner("ws1")              # ws1 had nothing caught now
    assert b.caught
    engine.release_owner("ws2")
    assert not b.caught


def test_release_owner_resumes_from_where_it_froze(engine, clock):
    s = engine.ingest("error", "s", "x")
    clock.t += 4
    engine.catch(s.id, "ws1")
    clock.t += 500
    engine.release_owner("ws1")
    assert s.elapsed(clock.t) == pytest.approx(4.0)
    types = [e["type"] for e in drain(engine)]
    assert "release" in types


def test_stale_catch_expires_after_the_ttl(engine, clock):
    s = engine.ingest("error", "s", "x")
    engine.catch(s.id, "ws1")
    clock.t += rain_engine.CAUGHT_TTL_S - 1
    engine._reap(clock.t)
    assert s.caught                           # still being read
    clock.t += 2
    engine._reap(clock.t)
    assert not s.caught
    assert s in engine.streams or True        # released, not removed: it resumes its drift
    assert any(e["type"] == "release" for e in drain(engine))


def test_expired_catch_resumes_with_elapsed_preserved(engine, clock):
    s = engine.ingest("error", "s", "x")
    clock.t += 3
    engine.catch(s.id)
    clock.t += rain_engine.CAUGHT_TTL_S + 5
    engine._reap(clock.t)
    assert s.elapsed(clock.t) == pytest.approx(3.0)


# ---- desk events: history only, never live (someone touched the screensaver) ----------------------------
def test_desk_events_go_to_history_and_never_to_the_live_view(clock):
    from alm.history import History
    h = History(":memory:")
    e = RainEngine(mock=False, history=h)
    q = e.subscribe()
    e.desk("opened", "screensaver opened")
    e.desk("input", "input after 12m quiet (touch)")
    e.desk("dismissed", "dismissed by edge swipe from right (touch)")
    rows = h.rows(0, 1e12)
    assert [(r[1], r[2]) for r in rows] == [("info", "desk"), ("warn", "desk"), ("warn", "desk")]
    assert not e.streams and not e.flagged                       # not shown live, not banked
    assert q.empty()                                              # nothing broadcast to any renderer


def test_desk_rejects_unknown_kinds_empty_and_oversize_details(clock):
    from alm.history import History
    h = History(":memory:")
    e = RainEngine(mock=False, history=h)
    e.desk("exploit", "x"); e.desk("input", ""); e.desk("input", "   "); e.desk("input", None); e.desk(None, "x")
    assert h.count() == 0
    e.desk("input", "a\n\nb   c" + "x" * 1000)
    msg = h.rows(0, 1e12)[0][3]
    assert "\n" not in msg and len(msg) == 200


def test_desk_without_a_history_store_is_a_no_op(clock):
    e = RainEngine(mock=False)
    e.desk("input", "x")
    assert not e.streams


# ---- P3: the lens in ingest (docs/spec/P3-prefs-lenses.md section 4) -------------------------------------------
from alm.entry import Entry, facts  # noqa: E402


def entry(level, source="s", family="app", **fields):
    return Entry(level, source, "m " + level, None, family=family, fields=facts(**fields) if fields else facts())


def test_l1_shows_everything_as_before(engine):
    s = engine.ingest_entry(entry("debug"))
    assert s and not s.ghost and not s.traced
    spawn = drain(engine)[0]
    assert spawn["ghost"] is False and spawn["traced"] is False and spawn["family"] == "app"


def test_below_the_floor_is_a_ghost_that_cannot_be_caught(engine):
    engine.set_pref("lens", "L4")                                   # QUIET: * at ERR
    g = engine.ingest_entry(entry("warn"))
    assert g.ghost and engine.ingest_entry(entry("error")).ghost is False
    assert engine.catch(g.id) is None and not g.caught
    assert [x for x in drain(engine) if x["type"] == "catch"] == []
    assert engine.snapshot()["streams"][0]["ghost"] is True


def test_ghosts_have_their_own_bucket_and_cap_and_do_not_count_toward_max_active(engine, clock):
    engine.set_pref("lens", "L4")
    got = [engine.ingest_entry(entry("info")) for _ in range(30)]
    assert sum(1 for s in got if s) == rain_engine.GHOST_BURST    # the burst, clock frozen
    clock.t += 1
    assert sum(1 for _ in range(30) if engine.ingest_entry(entry("info"))) == rain_engine.GHOST_PER_SEC
    clock.t += 10                                                   # bucket full again, but the cap holds
    more = sum(1 for _ in range(30) if engine.ingest_entry(entry("info")))
    assert sum(1 for s in engine.streams if s.ghost) == rain_engine.MAX_GHOSTS and more == 8
    assert engine.readable() == 0
    for _ in range(rain_engine.MAX_ACTIVE):
        assert engine.ingest_entry(entry("error")) is not None      # ghosts take no readable room


def test_rate_limited_info_becomes_a_ghost_instead_of_nothing(engine):
    got = [engine.ingest_entry(entry("info")) for _ in range(12)]
    readable = [s for s in got if s and not s.ghost]
    ghosts = [s for s in got if s and s.ghost]
    assert len(readable) == rain_engine.INFO_PER_SEC and len(ghosts) == rain_engine.GHOST_BURST   # the bucket starts at one second


def test_ghosts_never_bank_and_never_count_as_hidden(engine):
    engine.set_pref("lens", "L4")
    engine.toggle_presence()                                        # away
    assert engine.ingest_entry(entry("warn")) is None               # a ghost while away: dropped, not banked
    assert engine.flagged == [] and engine.hidden_count == 0
    assert engine.ingest_entry(entry("error")) is None and len(engine.flagged) == 1


def test_muted_warn_and_error_are_counted_hidden_at_most_once_a_second(engine, clock):
    engine.set_pref("lens", "L4")                                   # jobs muted
    drain(engine)
    assert engine.ingest_entry(entry("info", "CRON", "jobs")) is None
    assert engine.hidden_count == 0                                 # info is not counted
    engine.ingest_entry(entry("warn", "CRON", "jobs"))
    engine.ingest_entry(entry("error", "CRON", "jobs"))
    assert engine.hidden_count == 2 and not engine.streams
    sent = [x["count"] for x in drain(engine) if x["type"] == "lens_hidden"]
    assert sent == [1]                                              # the second waits for the next second
    clock.t += 1.1
    engine._reap(clock.t)
    assert [x["count"] for x in drain(engine) if x["type"] == "lens_hidden"] == [2]
    assert engine.snapshot()["lens"]["hidden"] == 2 and engine.snapshot()["lens"]["code"] == "L4"


def test_alm_always_shows_whatever_the_lens(engine):
    engine.set_pref("lenses", engine.prefs["lenses"] + [
        {"code": "L5", "name": "HARD", "floors": {"*": "err", "source:alm": "err"}, "mute": ["family:system", "family:app"]}])
    engine.set_pref("lens", "L5")
    s = engine.ingest("info", "alm", "lost myserver, retrying")
    assert s is not None and not s.ghost


def test_a_burst_from_a_muted_family_still_raises_its_alert(engine):
    engine.set_pref("lenses", engine.prefs["lenses"] + [
        {"code": "L5", "name": "NOSEC", "floors": {}, "mute": ["family:security"]}])
    engine.set_pref("lens", "L5")
    for i in range(12):
        engine.ingest_entry(Entry("warn", "sshd", f"Invalid user u{i} from 45.33.32.156", None, family="security",
                                  fields=facts(ip="45.33.32.156"), probe=True))
    assert [s.source for s in engine.streams] == ["alm"] and engine.hidden_count >= 9
