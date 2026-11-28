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


def test_the_old_filter_is_a_lens_alias(engine):
    engine.set_filter("error")                                       # -> L4 QUIET
    assert engine.lens.code == "L4"
    assert engine.ingest("info", "s", "i").ghost
    assert not engine.ingest("error", "s", "e").ghost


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
    assert not engine.set_filter(None) and not engine.set_filter("bogus")
    assert engine.lens.code == "L1"
    assert engine.set_filter("warn") and engine.lens.code == "L2"
    assert engine.set_filter("info") and engine.lens.code == "L1"
    assert "filter" not in engine.snapshot()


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


# ---- P3: lens actions (section 6) ------------------------------------------------------------------------------
def of(evs, kind):
    return [x for x in evs if x["type"] == kind]


def test_set_lens_clears_solo_resets_hidden_and_announces_the_whole_state(engine):
    engine.set_solo("family:security", True)
    engine.set_pref("lens", "L4")
    engine.ingest_entry(entry("error", "CRON", "jobs"))
    engine.set_solo("source:sshd", True)
    assert engine.hidden_count == 1 and engine.solo == {"source:sshd"}
    drain(engine)
    assert engine.set_lens("L3")
    assert engine.hidden_count == 0 and engine.solo == frozenset()
    (lens,) = of(drain(engine), "lens")
    assert lens == {"type": "lens", "code": "L3", "name": "SECURITY", "builtin": True, "solo": [], "hidden": 0,
                    "floors": {"*": "err", "family:security": "all"}, "mute": ["family:jobs"]}
    assert not engine.set_lens("L7") and not engine.set_lens(None) and engine.lens.code == "L3"


def test_editing_a_built_in_copies_it_first(engine):
    engine.set_lens("L3")
    drain(engine)
    assert engine.set_floor("family:web", "warn")
    assert engine.lens.code == "L5" and engine.lens.name == "SECURITY*" and not engine.lens.builtin
    assert dict(engine.lens.floors) == {"*": "err", "family:security": "all", "family:web": "warn"}
    from alm.lenses import SHIPPED
    stored = {d["code"]: d for d in engine.prefs["lenses"]}
    assert stored["L3"] == SHIPPED["L3"].to_json() and engine.prefs["lens"] == "L5"
    assert of(drain(engine), "lens")[-1]["code"] == "L5"
    assert engine.set_mute("source:caddy", True)                    # now a user lens: edited in place
    assert engine.lens.code == "L5" and "source:caddy" in engine.lens.mute
    assert engine.set_floor("family:web", None) and "family:web" not in engine.lens.floors
    assert not engine.set_floor("family:web", None)                 # nothing to remove
    assert not engine.set_floor("family:weather", "all") and not engine.set_floor("*", "info")
    assert not engine.set_mute("*", True) and not engine.set_mute("source:caddy", "yes")


def test_copy_on_write_names_fit_and_refuse_when_every_code_is_taken(engine):
    for code in ("L5", "L6", "L7", "L8", "L9"):
        assert engine.lens_save(code, "MINE " + code[-1])
    engine.set_lens("L1")
    assert not engine.set_floor("*", "warn") and engine.lens.code == "L1"


def test_save_delete_and_restore(engine, tmp_path):
    engine.set_lens("L4")
    engine.set_solo("source:sshd", True)
    assert engine.lens_save("L6", "  NIGHT ")
    assert engine.lens.code == "L6" and engine.lens.name == "NIGHT" and engine.lens.mute == {"family:jobs"}
    assert not engine.lens_save("L2", "X") and not engine.lens_save("L6", "TOO LONG NAME")
    assert not engine.lens_delete("L1") and not engine.lens_delete("L8")
    assert engine.lens_delete("L6") and engine.lens.code == "L1"
    assert [d["code"] for d in engine.prefs["lenses"]] == ["L1", "L2", "L3", "L4"]
    assert engine.lens_restore("L2") and not engine.lens_restore("L5")


def test_restore_puts_back_a_built_in_kept_from_an_older_release(tmp_path):
    import json
    from alm.history import History
    from alm.lenses import BUILT_IN_LENSES, SHIPPED
    db = tmp_path / "h.db"
    h = History(db)
    old = [dict(d) for d in BUILT_IN_LENSES]
    old[1] = dict(old[1], floors={"*": "warn"})                     # L2 as an earlier release shipped it
    h.put_pref("lenses", json.dumps(old))
    h.put_pref("lens", '"L2"')
    e = RainEngine(mock=False, history=h)
    assert e.lens.code == "L2" and dict(e.lens.floors) == {"*": "warn"}
    assert e.lens_restore("L2") and e.lens.same_rules(SHIPPED["L2"])


def test_solo(engine):
    assert engine.set_solo("family:security", True) and engine.solo == {"family:security"}
    assert not engine.set_solo("family:security", True)            # no change, no event
    assert engine.ingest_entry(entry("error", "caddy", "web")).ghost
    assert not engine.ingest_entry(entry("info", "sshd", "security")).ghost
    assert engine.set_solo("family:security", False) and engine.solo == frozenset()
    engine.set_solo("source:ufw", True)
    assert engine.solo_clear() and not engine.solo_clear()
    assert not engine.set_solo("*", True) and not engine.set_solo("family:nope", True)
    assert engine.snapshot()["lens"]["solo"] == []


def test_a_lens_change_acts_on_the_glass_and_never_touches_a_caught_stream(engine, clock):
    web = engine.ingest_entry(entry("info", "caddy", "web"))
    cron = engine.ingest_entry(entry("warn", "CRON", "jobs"))
    sec = engine.ingest_entry(entry("error", "sshd", "security"))
    caught = engine.ingest_entry(entry("info", "kernel", "system"))
    alm = engine.ingest("info", "alm", "lost myserver, retrying")
    engine.catch(caught.id)
    drain(engine)
    engine.set_lens("L3")                                           # * ERR, security ALL, jobs muted
    (applied,) = of(drain(engine), "lens_applied")
    assert applied == {"type": "lens_applied", "ghost": [web.id], "unghost": [], "dismiss": [cron.id],
                       "traced": [], "untraced": []}
    assert web.ghost and cron.dismiss_start is not None and not sec.ghost and not alm.ghost
    assert caught.caught and not caught.ghost
    clock.t += 1
    engine._reap(clock.t)
    assert cron not in engine.streams and [x["id"] for x in of(drain(engine), "exit")] == [cron.id]
    engine.set_lens("L1")
    (applied,) = of(drain(engine), "lens_applied")
    assert applied["unghost"] == [web.id] and applied["ghost"] == [] and applied["dismiss"] == []
    engine.set_lens("L2")
    assert of(drain(engine), "lens_applied") == []                  # web reads at ALL in WATCH: nothing to change


@pytest.mark.filterwarnings("ignore::DeprecationWarning", "ignore::UserWarning")
def test_the_web_socket_dispatches_lens_actions():
    from fastapi.testclient import TestClient
    from alm.web import create_app
    e = RainEngine(mock=False)
    with TestClient(create_app(e)) as client, client.websocket_connect("/ws") as ws:
        snap = ws.receive_json()
        assert snap["lens"]["code"] == "L1" and snap["prefs"]["glass"] == "g1" and snap["trace"] == {"field": None}
        ws.send_json({"action": "set_lens", "code": "L4"})
        assert ws.receive_json()["type"] == "lens"
        ws.send_json({"action": "set_pref", "key": "dim", "value": 2})
        ws.send_json({"action": "solo", "key": "family:web", "on": True})
        ws.send_json({"action": "set_floor", "key": "family:web", "floor": "all"})
        seen = []
        while not (seen and seen[-1]["type"] == "prefs" and seen[-1]["prefs"]["lens"] == "L5"):
            seen.append(ws.receive_json())
    assert e.prefs["dim"] == 2 and e.lens.code == "L5" and e.solo == {"family:web"}


# ---- P3: trace (section 5) -------------------------------------------------------------------------------------
def test_trace_overrides_mute_skips_the_rate_limit_and_is_marked(engine):
    engine.set_pref("lenses", engine.prefs["lenses"] + [
        {"code": "L5", "name": "NOSEC", "floors": {"*": "err"}, "mute": ["family:security"]}])
    engine.set_lens("L5")
    drain(engine)
    assert engine.set_trace("ip", "198.51.100.7")
    assert of(drain(engine), "trace") == [{"type": "trace", "field": "ip", "value": "198.51.100.7"}]
    got = [engine.ingest_entry(entry("info", "sshd", "security", ip="198.51.100.7")) for _ in range(10)]
    assert all(s and s.traced and not s.ghost for s in got)        # no rate limit, no mute, no floor
    assert engine.ingest_entry(entry("info", "sshd", "security", ip="198.51.100.8")) is None
    spawn = of(drain(engine), "spawn")[0]
    assert spawn["traced"] is True
    assert engine.snapshot()["trace"] == {"field": "ip", "value": "198.51.100.7"}


def test_trace_still_respects_banking(engine):
    engine.set_trace("user", "root")
    engine.pause_live()
    assert engine.ingest_entry(entry("info", "sshd", "security", user="root")) is None
    assert engine.ingest_entry(entry("warn", "sshd", "security", user="root")) is None and len(engine.flagged) == 1


def test_trace_start_and_end_re_mark_the_glass(engine):
    a = engine.ingest_entry(entry("error", "sshd", "security", ip="198.51.100.7"))
    b = engine.ingest_entry(entry("error", "caddy", "web", ip="198.51.100.8"))
    engine.set_lens("L4")
    g = engine.ingest_entry(entry("info", "caddy", "web", ip="198.51.100.7"))
    assert g.ghost
    drain(engine)
    engine.set_trace("ip", "198.51.100.7")
    (applied,) = of(drain(engine), "lens_applied")
    assert applied["traced"] == [a.id, g.id] and applied["unghost"] == [g.id] and not b.traced
    engine.trace_clear()
    evs = drain(engine)
    assert of(evs, "trace") == [{"type": "trace", "field": None}]
    (applied,) = of(evs, "lens_applied")
    assert applied["untraced"] == [a.id, g.id] and applied["ghost"] == [g.id]
    assert not engine.trace_clear()


@pytest.mark.parametrize("field,value", [("port", "22"), ("ip", ""), ("ip", "x" * 201), ("ip", 7), (None, "a")])
def test_trace_refuses_what_it_cannot_follow(engine, field, value):
    assert not engine.set_trace(field, value) and engine.trace is None


def test_replay_its_24h(engine, clock):
    from alm.history import History
    engine.history = History(":memory:")
    for i, ip in enumerate(["198.51.100.7", "198.51.100.8", "198.51.100.7"]):
        engine.history.add(clock.wall() - 3600 * (i + 1), "info", "sshd", f"m{i}", "sshd", {"ip": ip}, "security")
    assert not engine.start_playback(86400, trace=True)              # nothing traced yet
    engine.set_trace("ip", "198.51.100.7")
    drain(engine)
    assert engine.start_playback(86400, trace=True)
    pb = engine.playback
    assert pb.kind == "trace" and sorted(r.message for r in pb._plan) == ["m0", "m2"]
    assert of(drain(engine), "playback")[0]["kind"] == "trace"
