"""Every piece of functional text meets DESIGN 4.10, in every state of the page (docs/spec/P4-module-glass.md 12).

Runs the audit of tools/legibility.py (imported, not shelled out) against the real page served by a real server
with invented entries. Text: 4.5:1 below 18.66 px bold or 24 px, 3:1 above, 11 px minimum. Ghosts and anything
inside [data-decorative] are exempt by design. Each glass is audited on its own worst-case ground."""
import importlib.util
import json
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from alm.explain import fill
from alm.history import History
from test_browser import Server, browser, page_for  # noqa: F401  (browser is a fixture)

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("legibility", ROOT / "tools" / "legibility.py")
LEG = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(LEG)

# the lightest point of each glass's ground: what text must hold against
GROUND = {"g1": [0x13, 0x1b, 0x15], "g2": [0, 0, 0], "g3": [0x13, 0x1b, 0x15], "g4": [0x19, 0x1b, 0x1a]}


def failures(pg, glass="g1"):
    rows = pg.evaluate(LEG.AUDIT_JS, {"ground": GROUND[glass], "minPx": 11})
    assert rows, "nothing audited: the page did not render"
    return [r for r in rows if r["ratio"] < r["need"] or not r["smallOk"]]


ENTRIES = [
    {"level": "warn", "source": "sshd", "message": "Invalid user admin from 198.51.100.7 port 51022",
     "family": "security", "fields": {"ip": "198.51.100.7", "user": "admin"}},
    {"level": "info", "source": "caddy", "message": "Firefox on Linux viewed / from 203.0.113.9", "family": "web"},
    {"level": "error", "source": "kernel", "message": "nvme0: I/O timeout", "family": "system"},
    {"level": "debug", "source": "app", "message": "gc pause 3ms, heap at 61%", "family": "app"},
    {"level": "info", "source": "CRON", "message": "session opened for user root", "family": "jobs"},
]


@pytest.fixture
def server(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg" / "alm"
    cfg.mkdir(parents=True)
    im = Image.new("RGB", (800, 450), (245, 240, 225))           # a synthetic bright picture for G4
    d = ImageDraw.Draw(im)
    for x in range(0, 800, 40):
        d.rectangle([x, 0, x + 20, 450], fill=(255, 255, 255))
    im.save(cfg / "glass.png")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    db = tmp_path / "h.db"
    h = History(db)
    now = time.time()
    for i, e in enumerate(ENTRIES * 6):
        h.add(now - 280 + i * 8, e["level"], e["source"], e["message"], "", e.get("fields", {}), e["family"])
    h.close()
    s = Server(tmp_path, db=db).start()
    yield s
    s.stop()


def emit(server):
    with open(server.log, "a") as f:
        for e in ENTRIES:
            f.write(json.dumps(e) + "\n")


def act(server, **msg):
    with server.ws() as ws:
        json.loads(ws.recv())
        ws.send(json.dumps(msg))
        time.sleep(0.3)


def still(pg, frac=0.45):
    pg.evaluate("""f => document.querySelectorAll('.stream').forEach(el => el.getAnimations().forEach(a => {
        a.pause(); a.currentTime = a.effect.getTiming().duration * f; }))""", frac)


def ready(pg, server, query=""):
    pg.goto(server.url + query)
    time.sleep(0.6)
    emit(server)
    pg.wait_for_function("document.querySelectorAll('.stream').length >= 5", timeout=10000)
    time.sleep(0.9)                                               # past the fresh glow
    still(pg)


def open_module(pg, family=None):
    if pg.get_attribute("#cmPlate", "aria-expanded") != "true":
        pg.click("#cmPlate .model")
    pg.wait_for_selector("#cm.open", timeout=2000)
    pg.wait_for_function("!document.getElementById('cmBanks').getAnimations().length", timeout=2000)
    if family:
        pg.click(f'#lensStrips [data-fold="{family}"]')
    time.sleep(0.3)


@pytest.mark.parametrize("query", ["", "?screensaver=1"])
def test_folded_and_unfolded_with_a_family_out(server, browser, query):
    pg = page_for(browser, server.url)
    ready(pg, server, query)
    assert failures(pg) == []
    open_module(pg, family="security")
    assert pg.locator("#lensStrips .strip.src").count() >= 1
    assert failures(pg) == []
    assert pg.errors == []


@pytest.mark.parametrize("glass", ["g1", "g2", "g3", "g4"])
def test_every_glass(server, browser, glass):
    act(server, action="set_pref", key="glass", value=glass)
    pg = page_for(browser, server.url)
    ready(pg, server)
    pg.wait_for_function(f"document.body.classList.contains('{glass}')")
    if glass == "g4":
        assert pg.evaluate("getComputedStyle(document.getElementById('glassImage')).backgroundImage").startswith('url(')
    assert failures(pg, glass) == []
    open_module(pg)
    assert failures(pg, glass) == []


def test_a_playback_running_paused_and_ended(server, browser):
    pg = page_for(browser, server.url)
    ready(pg, server)
    open_module(pg)
    pg.click('#cm [data-win="5m"]')
    pg.wait_for_selector("#tlClock:not(.hidden)")
    pg.wait_for_function("document.querySelectorAll('.stream.replay').length > 0", timeout=20000)
    still(pg)
    assert failures(pg) == []
    open_module(pg)
    pg.click('#cm [data-act="hold"]')
    pg.wait_for_function("document.getElementById('tlClock').classList.contains('paused')")
    time.sleep(0.7)                                                # mid-blink of the held clock is still legible
    assert failures(pg) == []
    pg.click('#cm [data-act="live"]')
    pg.wait_for_function("document.getElementById('lampEnd').classList.contains('on')")
    assert failures(pg) == []                                     # the clock's tail


def test_the_inspect_view_with_an_explanation_and_a_trace(server, browser):
    pg = page_for(browser, server.url)
    ready(pg, server)
    pg.evaluate("[...document.querySelectorAll('.stream')].find(s => s.textContent.includes('Invalid user admin')).click()")
    pg.wait_for_selector("#detailPanel:not(.hidden) .dp-cat")
    assert failures(pg) == []
    pg.click('#detailPanel [data-trace="ip"]')
    pg.wait_for_selector("#detailPanel [data-replay24]")
    time.sleep(0.4)
    assert failures(pg) == []


def test_every_shipped_explanation_fits_the_inspect_view_without_scrolling(server, browser):
    """On a short laptop screen, under a long log line, with long values filled in (docs/explaining.md)."""
    recs = json.loads((ROOT / "knowledge" / "explanations.json").read_text())
    long = {"ip": "203.0.113.254", "ip2": "198.51.100.254", "who": "Chrome on Windows", "user": "administrator",
            "path": "/wp-content/plugins/x/a-rather-long-name.php", "cmd": "/usr/bin/apt-get -y upgrade " * 4}
    shown = [{k: fill(r[k], long) for k in ("category", "title", "what", "why")} for r in recs]
    pg = browser.new_page(viewport={"width": 1366, "height": 650})
    pg.goto(server.url)
    time.sleep(0.6)
    over = pg.evaluate("""async ([shown, line]) => {
        const m = await import('./js/inspect.js'), out = [];
        for (const x of shown){
          m.openDetail({id: 9999, level: 'warn', source: 'tailscaled', family: 'network', ts: '12:00:00', message: line,
                        fields: {ip: '203.0.113.254', user: 'administrator', path: '/wp-login.php'}});
          m.showExplanation({id: 9999, found: true, ...x});
          const p = document.getElementById('detailPanel');
          if (p.scrollHeight > p.clientHeight + 1) out.push(x.title);
        }
        return out; }""", [shown, ("word and 203.0.113.9 " * 20)[:240]])
    assert over == []


def test_the_offline_notice(server, browser):
    pg = page_for(browser, server.url)
    ready(pg, server)
    server.stop()
    pg.wait_for_selector("#ssOffline:not(.hidden)", timeout=10000)
    assert failures(pg) == []


def test_no_request_leaves_the_machine(server, browser):
    pg = browser.new_page(viewport={"width": 1400, "height": 800})
    seen = []
    pg.on("request", lambda r: seen.append(r.url))
    ready(pg, server)
    open_module(pg)
    act(server, action="set_pref", key="glass", value="g4")
    time.sleep(0.5)
    away = [u for u in seen if not u.startswith(("http://127.0.0.1", "ws://127.0.0.1", "data:"))]
    assert away == [] and any(u.endswith("/fonts/JetBrainsMono-Regular.woff2") for u in seen)
