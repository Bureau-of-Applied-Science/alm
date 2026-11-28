"""The web server: the page's static files and nothing else (docs/spec/P4-module-glass.md section 1)."""
import pytest
from alm.engine import RainEngine
from alm.web import create_app

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning", "ignore::UserWarning")


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    with TestClient(create_app(RainEngine(mock=False))) as c:
        yield c


def test_the_page_and_its_files_are_served_with_their_types_and_no_cache(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"] and r.headers["cache-control"] == "no-cache"
    for path, kind in [("js/main.js", "text/javascript"), ("css/base.css", "text/css"),
                       ("img/bureau-mark.svg", "image/svg+xml")]:
        r = client.get("/" + path)
        assert r.status_code == 200, path
        assert r.headers["content-type"].startswith(kind) and r.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("path", ["/../alm/web.py", "/css/../../alm/web.py", "/%2e%2e/alm/web.py", "/js/%2e%2e/%2e%2e/main.py",
                                  "/js/", "/css", "/alm/web.py", "/tests/test_web.py", "/js/.hidden", "/index.html/x",
                                  "/css/nope.css", "/..%2fmain.py"])
def test_nothing_outside_the_static_folders_is_served(client, path):
    assert client.get(path).status_code == 404


def test_the_api_is_not_shadowed(client):
    assert client.get("/api/state").json()["type"] == "snapshot"


def test_the_glass_image_is_the_screens_own_picture(client, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert client.get("/glass-image").status_code == 404 and client.get("/api/state").json()["glass_image"] is False
    (tmp_path / "alm").mkdir()
    (tmp_path / "alm" / "glass.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)
    r = client.get("/glass-image")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert client.get("/api/state").json()["glass_image"] is True
    (tmp_path / "alm" / "glass.webp").write_bytes(b"x" * (8 * 1024 * 1024 + 1))      # too big: skipped
    assert client.get("/glass-image").headers["content-type"] == "image/png"


def test_glass_and_dim_are_preferences_the_page_can_set(client):
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"action": "set_pref", "key": "glass", "value": "g3"})
        while (m := ws.receive_json())["type"] != "prefs":
            pass
        assert m["prefs"]["glass"] == "g3"
