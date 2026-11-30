"""The tape in the real page (docs/spec/P8-tape.md 6 and the additions asked for during the build): open and close,
cue by tap and drag, play, seek, marks, go to a date and time, the overview frame, fast-forward, keys, legibility."""
import json
import time

import pytest

from alm.history import Row, History
from test_browser import Server, browser, page_for  # noqa: F401  (browser is a fixture)
from test_legibility import GROUND, LEG

DAY = 86400


@pytest.fixture
def server(tmp_path):
    db = tmp_path / "h.db"
    h = History(db)
    now = time.time()
    rows = []
    for i in range(1200):                                            # a day of traffic, with a 40-minute hole
        t = now - DAY + i * 72
        if now - 3 * 3600 - 2400 < t < now - 3 * 3600:
            continue
        rows.append(Row(t, "warn" if i % 25 == 0 else "info", "sshd" if i % 3 else "caddy", f"line {i}", "",
                        "security" if i % 3 else "web"))
    rows.append(Row(now - 6 * 3600, "error", "alm", "198.51.100.7 hit us 9x in 60s (sshd)", "alm", "app", "alm:burst",
                    {"ip": "198.51.100.7", "n": 9}))
    rows.append(Row(now - 3 * 3600, "warn", "alm", "no data for 40m", "alm", "app", "alm:gap",
                    {"from": int(now - 3 * 3600 - 2400), "to": int(now - 3 * 3600)}))
    for i in range(12):                                              # overflows the reel; one pair at the same instant
        rows.append(Row(now - DAY + 1800 + i * 7000, "error", "alm", f"198.51.100.{20 + i} hit us 9x in 60s (sshd)",
                        "alm", "app", "alm:burst", {"ip": f"198.51.100.{20 + i}", "n": 9}))
    rows.append(Row(now - 5 * 3600, "warn", "desk", "input after 2h quiet", "desk", "app", "desk:input", {"how": "x"}))
    h.add_many(rows)
    h.close()
    s = Server(tmp_path, db=db).start()
    s.db = db
    yield s
    s.stop()


def act(server, **msg):
    with server.ws() as ws:
        json.loads(ws.recv())
        ws.send(json.dumps(msg))
        time.sleep(0.3)


def state(server):
    with server.ws() as ws:
        return json.loads(ws.recv())


def open_tape(pg):
    pg.keyboard.press("y")
    pg.wait_for_selector("#tape:not([hidden])")
    pg.wait_for_function("document.querySelectorAll('#tpGlyphs span').length > 0", timeout=8000)
    time.sleep(0.3)


def tracks_point(pg, frac):
    b = pg.locator("#tpTracks").bounding_box()
    return b["x"] + b["width"] * frac, b["y"] + b["height"] * 0.5


def test_open_close_and_a_playback_survives_closing(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    assert pg.evaluate("document.body.classList.contains('taping')")
    assert pg.locator("#tpGlyphs span").count() == 2                     # security and web
    pg.click('#tape [data-zoom="4"]')                                    # 1H
    time.sleep(0.4)
    x, y = tracks_point(pg, 0.5)
    pg.mouse.click(x, y)                                                 # tap: a cue of 2 minutes around there
    pg.wait_for_function("!document.getElementById('tpCue').hidden")
    cue = state(server)["cue"]
    assert cue and abs((cue["out"] if cue["out"] != "now" else time.time()) - cue["in"] - 120) < 2
    pg.click("#tpPlayKey")
    pg.wait_for_function("document.getElementById('tpMode').textContent.toLowerCase().startsWith('playing')")
    pg.keyboard.press("y")                                               # closing the tape never stops a playback
    pg.wait_for_selector("#tape[hidden]", state="attached")
    assert state(server)["playback"] is not None and pg.locator("#tlClock:not(.hidden)").count() == 1
    open_tape(pg)
    pg.click('#tape [data-tp="close"]')                                  # the same by touch: no keyboard needed
    pg.wait_for_selector("#tape.glitch", state="attached")               # it leaves as the clock does
    pg.keyboard.press("y")                                               # reopened mid-glitch: it stays
    time.sleep(0.8)
    assert pg.locator("#tape:not([hidden]):not(.glitch)").count() == 1
    pg.click('#tape [data-tp="close"]')
    pg.wait_for_selector("#tape[hidden]", state="attached")
    assert not pg.evaluate("document.body.classList.contains('taping')")
    assert pg.errors == []


def test_drag_cues_exactly_and_a_double_tap_plays(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    x0, y = tracks_point(pg, 0.2)
    x1, _ = tracks_point(pg, 0.4)
    pg.mouse.move(x0, y); pg.mouse.down(); pg.mouse.move(x1, y, steps=6); pg.mouse.up()
    time.sleep(0.4)
    cue = state(server)["cue"]
    assert cue and 0.15 * DAY < cue["out"] - cue["in"] < 0.25 * DAY      # a fifth of the 24H view
    assert "to" in pg.inner_text("#tpCueLine").lower() and "about" in pg.inner_text("#tpCueLine").lower()
    x, y = tracks_point(pg, 0.7)
    pg.mouse.click(x, y); pg.mouse.click(x, y)
    pg.wait_for_function("document.getElementById('tpMode').textContent.toLowerCase().startsWith('playing')")
    pb = state(server)["playback"]
    assert pb["kind"] == "range" and abs(pb["to"] - pb["from"] - 900) < 2
    assert pg.errors == []


def test_what_is_let_go_stays_where_it_was_put(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    x0, y = tracks_point(pg, 0.3)
    x1, _ = tracks_point(pg, 0.5)
    pg.mouse.move(x0, y); pg.mouse.down(); pg.mouse.move(x1, y, steps=6); pg.mouse.up()
    time.sleep(0.4)

    def drag_and_watch(sel, dx):
        """The element's edges on every frame from just before the release: they must not move."""
        b = pg.locator(sel).bounding_box()
        x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x + dx, y, steps=6)
        pg.evaluate("""(id) => { window.seen = []; window.watching = true; const f = () => {
            const b = document.getElementById(id).getBoundingClientRect(); window.seen.push([b.left, b.right]);
            if (window.watching) requestAnimationFrame(f); }; f(); }""", sel.split()[0][1:])
        time.sleep(0.1); pg.mouse.up(); time.sleep(0.8)
        seen = pg.evaluate("(window.watching = false, window.seen)")
        for side in (0, 1):
            values = [s[side] for s in seen]
            assert max(values) - min(values) < 2, (sel, dx, values)

    drag_and_watch("#tpCue .h.in", -60)
    drag_and_watch("#tpCue .h.out", 80)
    pg.click('#tape [data-zoom="3"]')                                    # 6H: room to drag the frame past the start
    time.sleep(0.6)
    drag_and_watch("#tpFrame", -2000)
    assert pg.errors == []


def test_tapping_inside_a_playback_seeks_and_marks_play(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    pg.wait_for_selector('#tpMarks [data-t]')
    pg.locator('#tpMarks .key.mark', has_text="Burst").last.click()      # a mark plays around its moment
    pg.wait_for_function("document.getElementById('tpMode').textContent.toLowerCase().startsWith('playing')")
    pb = state(server)["playback"]
    assert pb["kind"] == "landmark"
    play = pg.locator("#tpPlay").bounding_box()
    pg.mouse.click(play["x"] + play["width"] * 0.8, play["y"] + 20)      # inside the range: seek there
    time.sleep(0.5)
    pb2 = state(server)["playback"]
    assert pb2["virtual_now"] > pb["from"] + 0.6 * (pb["to"] - pb["from"])
    assert pg.errors == []


def test_go_to_a_date_and_time(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    target = time.time() - 9 * 3600
    lt = time.localtime(target)
    pg.click('#tape [data-tp="goto"]')
    pg.fill("#tpWhen", time.strftime("%Y-%m-%dT%H:%M", lt))
    pg.click('#tape [data-tp="go"]')
    time.sleep(0.5)
    cue = state(server)["cue"]
    mid = (cue["in"] + cue["out"]) / 2
    assert abs(mid - (target - lt.tm_sec)) < 120                         # a cue around that minute
    assert pg.locator("#tpWhen").is_hidden()
    assert pg.errors == []


def test_the_overview_frame_moves_and_resizes_the_view(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    pg.click('#tape [data-zoom="3"]')                                    # 6H: the frame is a quarter of the strip
    time.sleep(0.6)
    f = pg.locator("#tpFrame").bounding_box()
    assert 0.15 < f["width"] / pg.locator("#tpOver").bounding_box()["width"] < 0.4
    scale = lambda: pg.inner_text("#tpScale")
    before = scale()
    cx, cy = f["x"] + f["width"] / 2, f["y"] + f["height"] / 2
    pg.mouse.move(cx, cy); pg.mouse.down(); pg.mouse.move(cx - 200, cy, steps=8); pg.mouse.up()
    time.sleep(0.5)
    assert scale() != before                                             # the tape now shows an earlier stretch
    r = pg.locator('#tpFrame [data-edge="r"]').bounding_box()
    pg.mouse.move(r["x"] + 8, r["y"] + 10); pg.mouse.down(); pg.mouse.move(r["x"] + 140, r["y"] + 10, steps=8); pg.mouse.up()
    time.sleep(0.4)
    assert pg.locator("#tape [data-zoom].on").count() == 0               # a free span between the zoom steps
    assert pg.errors == []


def test_fast_forward_shows_on_the_clock(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    now = time.time()
    act(server, action="playback", **{"from": now - 3 * 3600 - 2700, "to": now - 3 * 3600 + 300})   # around the gap
    pg.wait_for_function("document.getElementById('tlMeta').textContent.includes('FF +')", timeout=15000)
    assert pg.errors == []


def test_keys_while_the_tape_is_open(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    pg.keyboard.press("-")                                               # 24H -> 3D
    time.sleep(0.3)
    assert pg.locator('#tape [data-zoom="1"].on').count() == 1
    pg.keyboard.press("+"); pg.keyboard.press("+")                       # -> 6H
    time.sleep(0.3)
    assert pg.locator('#tape [data-zoom="3"].on').count() == 1
    pg.click('#tape [data-zoom="4"]')                                    # 1H, around the middle of that view
    pg.keyboard.press("ArrowRight")                                       # pan: never past now
    pg.keyboard.press("1")                                               # speed half (browsing: for the next play)
    assert pg.locator('#tape [data-speed="half"].on').count() == 1
    pg.click('#tape [data-zoom="2"]')                                    # 24H ending now
    time.sleep(0.3)
    x, y = tracks_point(pg, 0.5)
    pg.mouse.move(x, y)
    pg.keyboard.press("[")
    time.sleep(0.4)
    assert state(server)["cue"] is not None, pg.evaluate("document.getElementById('tpBox').textContent")
    pg.keyboard.press("Escape")                                          # closes the tape, never the page
    pg.wait_for_selector("#tape[hidden]", state="attached")
    assert pg.errors == []


@pytest.mark.parametrize("glass", ["g1", "g2", "g4"])
def test_the_tape_meets_the_legibility_floor(server, browser, glass, tmp_path, monkeypatch):
    act(server, action="set_pref", key="glass", value=glass)
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    bad = lambda: [r for r in pg.evaluate(LEG.AUDIT_JS, {"ground": GROUND[glass], "minPx": 11})
                   if r["ratio"] < r["need"] or not r["smallOk"]]
    assert bad() == []                                                   # browsing, a gap in view
    x, y = tracks_point(pg, 0.5)
    pg.mouse.move(x, y)
    time.sleep(0.2)
    assert bad() == []                                                   # cursor readout
    pg.mouse.click(x, y)
    time.sleep(0.4)
    assert bad() == []                                                   # a cue set
    pg.locator("#tpMarks .key.mark").last.hover()
    assert bad() == []                                                   # a mark lit from the reel
    pg.click("#tpPlayKey")
    pg.wait_for_function("document.getElementById('tpMode').textContent.toLowerCase().startsWith('playing')")
    assert bad() == []                                                   # playing
    pg.click("#tpPlayKey")
    time.sleep(0.4)
    assert bad() == []                                                   # held


@pytest.mark.parametrize("size", [(1366, 768), (1280, 640)])
def test_the_module_stays_on_the_glass_above_the_tape(server, browser, size):
    pg = page_for(browser, server.url)
    pg.set_viewport_size({"width": size[0], "height": size[1]})
    time.sleep(0.6)
    open_tape(pg)
    pg.keyboard.press("m")
    pg.wait_for_selector("#cm.open")
    time.sleep(0.6)                                                      # the banks slide up
    assert not pg.locator('#cm [data-bank="link"]').is_visible()
    assert pg.locator("#cmBanks").bounding_box()["y"] >= 0
    pg.click('#cm [data-act="tape"]')                                    # the top row is reachable, and closes the tape
    pg.wait_for_selector("#tape[hidden]", state="attached")
    pg.keyboard.press("m")
    pg.wait_for_selector('#cm [data-bank="link"]', state="visible")


# ---- the marks reel (docs/spec/P8d-marks.md) ------------------------------------------------------------------
KEYS = "#tpMarks .key.mark"
PLAYING = "document.getElementById('tpMode').textContent.toLowerCase().startsWith('playing')"
REEL = """() => { const s = document.getElementById('tpStrip').getBoundingClientRect();
  return [...document.querySelectorAll('#tpMarks .key.mark')].map(k => { const b = k.getBoundingClientRect();
    return { key: k.dataset.key, left: b.left - s.left, right: b.right - s.left, width: s.width,
             lit: k.classList.contains('in') }; }); }"""


def open_reel(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.6)
    open_tape(pg)
    pg.wait_for_function(f"document.querySelectorAll('{KEYS}').length >= 14", timeout=8000)
    time.sleep(0.3)
    return pg


def drag(pg, x, y, dx, release=True):
    pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x + dx, y, steps=8)
    if release:
        pg.mouse.up()
    time.sleep(0.4)


def centre(pg, sel):
    b = pg.locator(sel).bounding_box()
    return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


def test_mark_forward_twice_visits_two_marks(server, browser):
    pg = open_reel(server, browser)
    pg.click('#tape [data-zoom="2"]')
    pg.locator(KEYS).nth(-4).click()
    pg.wait_for_function(PLAYING)
    first = state(server)["playback"]["from"]
    pg.click('#tape [data-tp="next"]')
    time.sleep(0.6)
    second = state(server)["playback"]["from"]
    pg.click('#tape [data-tp="next"]')
    time.sleep(0.6)
    assert first < second < state(server)["playback"]["from"]
    pg.click('#tape [data-tp="prev"]')
    time.sleep(0.6)
    assert state(server)["playback"]["from"] == pytest.approx(second, abs=2)
    assert pg.errors == []


def test_the_reel_holds_every_mark_but_desk_and_ignores_the_pointer(server, browser):
    pg = open_reel(server, browser)
    assert pg.locator(KEYS).count() == 14                                  # 13 bursts and the gap
    assert pg.locator("#tpMarks", has_text="Desk").count() == 0
    reel = pg.evaluate(REEL)
    assert abs(reel[-1]["right"] - reel[-1]["width"]) < 2                  # at now, the newest is flush right
    assert all(k["lit"] for k in reel)                                     # 24H holds the whole record
    for frac in (0.1, 0.5, 0.9):
        pg.mouse.move(*tracks_point(pg, frac))
        time.sleep(0.15)
        assert pg.evaluate(REEL) == reel
    assert pg.errors == []


def test_the_reel_moves_with_the_frame_before_release_and_reaches_both_ends(server, browser):
    pg = open_reel(server, browser)
    pg.click('#tape [data-zoom="3"]')                                      # 6H of a day
    time.sleep(0.6)
    before = pg.evaluate(REEL)
    assert not before[0]["lit"] and before[-3]["lit"]
    x, y = centre(pg, "#tpFrame")
    drag(pg, x, y, -300, release=False)
    middle = pg.evaluate(REEL)
    assert middle[0]["left"] > before[0]["left"] + 100                     # moved while still held
    pg.mouse.up()
    time.sleep(0.4)
    x, y = centre(pg, "#tpFrame")
    drag(pg, x, y, -2000)
    pg.wait_for_function("document.querySelector('#tpMarks .key.mark').classList.contains('in')", timeout=4000)
    oldest = pg.evaluate(REEL)
    assert abs(oldest[0]["left"]) < 2 and oldest[0]["lit"] and not oldest[-1]["lit"]
    assert pg.errors == []


def test_swiping_the_reel_moves_the_window_and_plays_nothing(server, browser):
    pg = open_reel(server, browser)
    pg.click('#tape [data-zoom="3"]')
    time.sleep(0.6)
    frame = pg.locator("#tpFrame").bounding_box()["x"]
    before = pg.evaluate(REEL)
    x, y = centre(pg, "#tpMarks .key.mark >> nth=-2")                       # a swipe that starts on a key
    drag(pg, x, y, 400)
    after = pg.evaluate(REEL)
    assert after[-1]["left"] == pytest.approx(before[-1]["left"] + 400, abs=12)   # the reel stays under the finger
    assert pg.locator("#tpFrame").bounding_box()["x"] < frame - 50
    assert state(server)["playback"] is None and state(server)["cue"] is None
    pg.mouse.move(x, y); pg.mouse.wheel(-600, 0)
    time.sleep(0.4)
    assert pg.evaluate(REEL)[-1]["left"] > after[-1]["left"] + 100
    assert pg.errors == []


def test_a_key_and_its_notch_light_each_other(server, browser):
    pg = open_reel(server, browser)
    key = pg.locator(KEYS).nth(-3)
    k = key.get_attribute("data-key")
    key.hover()
    assert pg.locator(f'#tpRail .notch.hot[data-key="{k}"]').count() == 1 and pg.locator("#tpRail .hot").count() == 1
    pg.locator("#tpRail .notch").nth(2).hover()
    other = pg.locator("#tpRail .notch").nth(2).get_attribute("data-key")
    assert pg.locator(f'{KEYS}.hot[data-key="{other}"]').count() == 1 and pg.locator("#tpMarks .hot").count() == 1
    assert pg.errors == []


def test_with_the_whole_record_in_view_a_swipe_scrolls_the_reel_alone(server, browser):
    pg = open_reel(server, browser)                                        # 24H of a day
    before, frame = pg.evaluate(REEL), pg.locator("#tpFrame").bounding_box()
    x, y = centre(pg, "#tpMarks .key.mark >> nth=-2")
    drag(pg, x, y, 300)
    after = pg.evaluate(REEL)
    assert after[-1]["left"] == pytest.approx(before[-1]["left"] + 300, abs=12)
    still = pg.locator("#tpFrame").bounding_box()                           # now moves on: a fraction of a pixel
    assert still["x"] == pytest.approx(frame["x"], abs=2) and still["width"] == pytest.approx(frame["width"], abs=2)
    assert pg.locator("#tpAnchor").is_hidden()
    assert pg.errors == []


def test_trace_marks_come_and_go_with_the_trace(server, browser):
    pg = open_reel(server, browser)
    traced = pg.locator("#tpMarks .key.mark", has_text="Trace")
    act(server, action="trace", field="ip", value="198.51.100.22")
    pg.wait_for_function(f"document.querySelectorAll('{KEYS}').length === 15", timeout=8000)
    assert traced.count() == 1                                             # seen once: first is last
    act(server, action="trace_clear")
    pg.wait_for_function(f"document.querySelectorAll('{KEYS}').length === 14", timeout=8000)
    assert traced.count() == 0 and pg.errors == []
