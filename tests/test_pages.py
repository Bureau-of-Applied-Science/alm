"""The GitHub Pages demo (docs/spec/P10-pages-demo.md): the build, its gates, and the real page running the real
engine in a worker with no server behind it. The browser test needs Pyodide (the pyodide npm package, fetched by
tools/build_pages.py into temp/pyodide the first time) and takes a few seconds to start the engine."""
import http.server
import socketserver
import sys
import threading
import time
import zipfile
from functools import partial
from pathlib import Path

import pytest

from alm import dispatch
from alm.engine import RainEngine
from alm.history import History
from alm import demo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build_pages  # noqa: E402


@pytest.fixture
def stub_pyodide(tmp_path):
    d = tmp_path / "pyodide-src"
    d.mkdir()
    for f in build_pages.PYODIDE_FILES:
        (d / f).write_bytes(b"stub")
    return d


def test_build_layout(tmp_path, stub_pyodide):
    out = build_pages.build(tmp_path / "pages", str(stub_pyodide))
    for f in ("index.html", ".nojekyll", "demo/bridge.py", "demo/worker.js", "demo/demo-socket.js", "demo/demo.css",
              "demo/alm-py.zip", "demo/pyodide/pyodide.mjs", "js/socket.js", "css/tape.css"):
        assert (out / f).exists(), f
    names = zipfile.ZipFile(out / "demo" / "alm-py.zip").namelist()
    assert "alm/engine.py" in names and "alm/dispatch.py" in names and "knowledge/explanations.json" in names
    assert "alm/web.py" not in names and "alm/tui.py" not in names          # the only modules needing third-party code


def test_overlay_is_in_the_demo_page_only(tmp_path, stub_pyodide):
    out = build_pages.build(tmp_path / "pages", str(stub_pyodide))
    demo_html = (out / "index.html").read_text()
    product = (ROOT / "web" / "index.html").read_text()
    assert "Starting the engine" in demo_html and "ALM_DEMO" in demo_html and "Demo: invented data" in demo_html
    for needle in ("demoStart", "ALM_DEMO", "Starting the engine"):
        assert needle not in product, needle
    assert demo_html.index('id="demoStart"') > demo_html.index("<body")      # an overlay, over the page


def test_seed_is_documentation_only():
    assert build_pages.check_seed() > 1000                                   # exits on a leak


def test_dispatch_replies_to_the_asker():
    h = History(":memory:")
    e = RainEngine(history=h)
    now = time.time()
    demo.seed(h, now)
    t = dispatch.tape_reply(e, {"id": 4, "from": now - 3600, "to": now, "slices": 30})
    assert t["type"] == "tape" and t["id"] == 4 and t["slices"] >= 30
    m = dispatch.marks_reply(e, {"id": 9})
    assert m["type"] == "tape_marks" and m["id"] == 9
    assert dispatch.tape_reply(e, {"id": 1, "from": "x", "to": None, "slices": None}) is None   # a bad range is not fatal
    assert dispatch.handle(e, {"action": "no_such_action"}, "o") is None
    assert dispatch.handle(e, {"action": "explain", "id": "missing"}, "o") is None


@pytest.fixture
def served(tmp_path):
    out = build_pages.build(tmp_path / "pages")                               # the real Pyodide
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
    srv = socketserver.TCPServer(("127.0.0.1", 0), partial(Quiet, directory=str(out)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()


@pytest.mark.browser
def test_demo_runs_the_real_engine_in_the_page(served):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1280, "height": 720})
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(served)
        assert pg.is_visible("#demoStart")                                    # the starting state, first
        pg.wait_for_selector("#demoStart.hidden", state="attached", timeout=120000)
        pg.wait_for_function("document.querySelectorAll('.stream').length > 3", timeout=30000)
        pg.click(".stream >> nth=2", force=True)                             # catch, then explain from the engine
        pg.wait_for_function("!document.getElementById('detailPanel').classList.contains('hidden')", timeout=10000)
        pg.keyboard.press("Escape")
        pg.keyboard.press("m")
        pg.click("[data-act=tape]")
        pg.wait_for_selector("#tpMarks .key", timeout=15000)                  # tape_marks answered by the engine
        pg.click("#tpMarks .key >> nth=0")
        pg.wait_for_function("document.getElementById('tpMode').innerText.toUpperCase() === 'PLAYING'", timeout=15000)
        assert not errors, errors
        b.close()
