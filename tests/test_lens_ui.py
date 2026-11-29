"""The page draws what the lens decides (docs/spec/P3-prefs-lenses.md section 10): ghosts, traced streams, and lens
changes acting on streams already on the glass."""
import json
import time

import pytest

from test_browser import Server, browser, page_for  # noqa: F401  (browser is a fixture)

ROOT_TOOLS = __import__("pathlib").Path(__file__).resolve().parent.parent / "tools"


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path).start()
    yield s
    s.stop()


def emit_json(server, **d):
    with open(server.log, "a") as f:
        f.write(json.dumps(d) + "\n")


def act(server, **msg):
    with server.ws() as ws:
        json.loads(ws.recv())                     # snapshot
        ws.send(json.dumps(msg))
        time.sleep(0.2)


def wait(pg, js, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pg.evaluate(js):
            return True
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for: {js}")


def audit(pg):
    import importlib.util
    spec = importlib.util.spec_from_file_location("legibility", ROOT_TOOLS / "legibility.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return pg.evaluate(mod.AUDIT_JS, {"ground": [11, 16, 13], "minPx": 11})


def test_a_ghost_is_unclickable_and_exempt_from_the_legibility_audit(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.5)
    act(server, action="set_lens", code="L4")                     # QUIET: * at ERR
    server.emit("info", "t", "ghostly shape of an info line")
    server.emit("error", "t", "a readable error")
    wait(pg, "document.querySelectorAll('.stream.ghost').length === 1 && document.querySelectorAll('.stream').length === 2")
    g = pg.locator(".stream.ghost")
    assert g.evaluate("e => getComputedStyle(e).pointerEvents") == "none"
    assert float(g.evaluate("e => getComputedStyle(e).opacity")) < 0.3
    assert g.locator(".head").evaluate("e => getComputedStyle(e).visibility") == "hidden"
    assert g.locator(".glyph").evaluate("e => getComputedStyle(e).visibility") == "visible"   # shape: the glyph stays
    pg.evaluate("""document.querySelectorAll('.stream').forEach(el => el.getAnimations().forEach(a => {
        a.pause(); a.currentTime = a.effect.getTiming().duration * 0.5; }))""")            # both mid-glass
    box = g.bounding_box()
    pg.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    time.sleep(0.4)
    assert pg.locator(".stream.caught").count() == 0 and pg.locator("#detailPanel.hidden").count() == 1
    texts = [r["text"] for r in audit(pg)]
    assert not any("ghostly" in t for t in texts) and any("readable error" in t for t in texts)
    assert pg.errors == []


def test_a_traced_stream_is_marked_and_its_value_glows(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.5)
    act(server, action="trace", field="ip", value="198.51.100.7")
    wait(pg, "document.body.classList.contains('tracing')")
    emit_json(server, level="warn", source="sshd", message="Invalid user x from 198.51.100.7 port 22",
              family="security", fields={"ip": "198.51.100.7"})
    emit_json(server, level="warn", source="sshd", message="Invalid user y from 198.51.100.8 port 22",
              family="security", fields={"ip": "198.51.100.8"})
    wait(pg, "document.querySelectorAll('.stream').length === 2")
    time.sleep(0.9)                                                # past the fresh glow (a brightness filter)
    pg.mouse.move(1, 1)
    t = pg.locator(".stream.traced")
    assert t.count() == 1 and t.locator(".msg mark").inner_text() == "198.51.100.7"
    assert "rgb(244, 230, 196)" == t.locator(".msg mark").evaluate("e => getComputedStyle(e).color")
    other = pg.locator(".stream:not(.traced)")
    assert "saturate" in other.evaluate("e => getComputedStyle(e).filter")
    assert float(other.evaluate("e => getComputedStyle(e).opacity")) == 1.0      # desaturated, not dimmed
    act(server, action="trace_clear")
    wait(pg, "!document.body.classList.contains('tracing') && !document.querySelector('.stream.traced')")
    assert pg.errors == []


def test_a_lens_change_ghosts_and_dismisses_what_is_on_the_glass(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.5)
    emit_json(server, level="info", source="caddy", message="GET / 200", family="web")
    emit_json(server, level="warn", source="CRON", message="job late", family="jobs")
    emit_json(server, level="error", source="sshd", message="kex failed", family="security")
    wait(pg, "document.querySelectorAll('.stream').length === 3 && !document.querySelector('.stream.ghost')")
    act(server, action="set_lens", code="L3")                     # * ERR, security ALL, jobs muted
    wait(pg, "document.querySelectorAll('.stream').length === 2")  # CRON faded out and was removed
    msgs = pg.evaluate("[...document.querySelectorAll('.stream')].map(e => [e.querySelector('.msg').textContent, e.classList.contains('ghost')])")
    assert sorted(msgs) == [["GET / 200", True], ["kex failed", False]]
    act(server, action="set_lens", code="L1")
    wait(pg, "!document.querySelector('.stream.ghost')")
    assert pg.errors == []


def test_the_inspect_view_traces_a_value_and_offers_its_24h(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.5)
    emit_json(server, level="warn", source="sshd", message="Invalid user admin from 198.51.100.7 port 22",
              family="security", fields={"ip": "198.51.100.7", "user": "admin"})
    wait(pg, "document.querySelectorAll('.stream').length === 1")
    pg.evaluate("document.querySelectorAll('.stream').forEach(el => el.getAnimations().forEach(a => { a.pause(); a.currentTime = a.effect.getTiming().duration * 0.4; }))")
    pg.locator(".stream").first.click()
    pg.wait_for_selector("#detailPanel:not(.hidden)")
    keys = pg.locator("#detailPanel [data-trace]")
    assert [k.get_attribute("data-trace") for k in keys.all()] == ["ip", "user"]
    assert pg.locator("#detailPanel [data-replay24]").count() == 0          # only while a trace is set
    pg.click('#detailPanel [data-trace="ip"]')
    wait(pg, "document.body.classList.contains('tracing') && document.querySelector('#detailPanel [data-trace=\"ip\"]').classList.contains('on')")
    assert pg.locator("#detailPanel [data-replay24]").count() == 1
    assert pg.evaluate("document.getElementById('lTrace').classList.contains('on')")
    texts = [r["text"] for r in audit(pg)]
    assert any("Replay its 24h".lower() in t.lower() for t in texts)   # the view is audited like everything else
    assert all(r["ratio"] >= r["need"] and r["smallOk"] for r in audit(pg)), [r for r in audit(pg) if r["ratio"] < r["need"] or not r["smallOk"]]
    pg.click('#detailPanel [data-trace="ip"]')                              # tapping again clears it
    wait(pg, "!document.body.classList.contains('tracing')")
    assert pg.errors == []


def test_a_lit_trace_lamp_names_the_value_and_clears_it(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.5)
    pg.click("#lTrace", force=True)                              # unlit: a tap falls through to the plate
    pg.wait_for_selector("#cm.open", timeout=2000)
    pg.keyboard.press("Escape")
    wait(pg, "document.getElementById('cmPlate').getAttribute('aria-expanded') === 'false' && !document.querySelector('#cmBanks').getAnimations().length")
    time.sleep(0.5)
    act(server, action="trace", field="ip", value="198.51.100.7")        # no stream carries it: the lamp is the way out
    wait(pg, "document.getElementById('lTrace').classList.contains('on')")
    assert pg.inner_text("#lTraceVal") == "198.51.100.7"
    box = pg.locator("#lTrace").bounding_box()
    assert box["height"] >= 32
    assert all(r["ratio"] >= r["need"] and r["smallOk"] for r in audit(pg))
    pg.click("#lTrace")
    wait(pg, "!document.body.classList.contains('tracing') && !document.getElementById('lTrace').classList.contains('on')")
    assert pg.locator("#cm.open").count() == 0 and pg.inner_text("#lTraceVal") == ""
    assert pg.errors == []


def test_the_idle_counter_opens_the_module_and_a_full_one_reads_99_plus(server, browser):
    pg = page_for(browser, server.url)
    time.sleep(0.5)
    assert pg.inner_text("#cmCounter") == "00"
    pg.click("#cmCounter")
    pg.wait_for_selector("#cm.open", timeout=2000)               # nothing held: a tap opens the module
    act(server, action="toggle_presence")                        # away: every warn and error banks
    for i in range(105):
        emit_json(server, level="warn", source="sshd", message=f"Invalid user u{i} from 198.51.100.7", family="security")
    wait(pg, "document.getElementById('cmCounter').textContent === '99+'")
    assert pg.inner_text("#cmCounterLegend").lower() == "away"
    assert pg.errors == []
