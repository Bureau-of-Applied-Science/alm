"""Screen preferences (docs/spec/P3-prefs-lenses.md section 1)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from alm import prefs as P
from alm.engine import RainEngine
from alm.history import History
from alm.lenses import BUILT_IN_LENSES

ROOT = Path(__file__).resolve().parent.parent
MINE = {"code": "L5", "name": "MAIL", "floors": {"*": "err", "family:mail": "all"}, "mute": []}


def events(e, q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def test_defaults_are_todays_screen():
    e = RainEngine(mock=False)
    assert e.prefs["glass"] == "g1" and e.prefs["dim"] == 1 and e.prefs["lens"] == "L1"
    assert e.prefs["lenses"] == list(BUILT_IN_LENSES)
    assert e.snapshot()["prefs"] == e.prefs


@pytest.mark.parametrize("key,value", [
    ("glass", "g5"), ("glass", 1), ("dim", 0), ("dim", 4), ("dim", "2"), ("dim", True), ("dim", 1.5),
    ("lens", "L5"), ("lens", "l1"), ("replay_badge", "never"), ("module_fold_s", 2), ("module_fold_s", 601), ("module_autofold", 1),
    ("nope", 1), ("lenses", "L1"), ("lenses", [dict(BUILT_IN_LENSES[0], floors={"*": "err"})]),
])
def test_invalid_values_are_refused_silently(key, value):
    e = RainEngine(mock=False)
    q = e.subscribe()
    before = json.dumps(e.prefs)
    assert e.set_pref(key, value) is False
    assert json.dumps(e.prefs) == before and events(e, q) == []


def test_a_valid_value_is_stored_and_the_whole_map_broadcast():
    e = RainEngine(mock=False)
    q = e.subscribe()
    assert e.set_pref("dim", 3) and e.set_pref("glass", "g2")
    evs = events(e, q)
    assert [x["type"] for x in evs] == ["prefs", "prefs"]
    assert evs[-1]["prefs"]["dim"] == 3 and evs[-1]["prefs"]["glass"] == "g2"
    assert evs[0]["prefs"]["glass"] == "g1"                       # each event is the map as it was then


def test_lens_choices_are_the_codes_in_lenses():
    e = RainEngine(mock=False)
    assert not e.set_pref("lens", "L5")
    assert e.set_pref("lenses", list(BUILT_IN_LENSES) + [MINE])
    assert e.set_pref("lens", "L5") and e.prefs["lens"] == "L5"
    assert [d["code"] for d in e.prefs["lenses"]] == ["L1", "L2", "L3", "L4", "L5"]


def test_preferences_survive_an_engine_restart(tmp_path):
    db = tmp_path / "h.db"
    e = RainEngine(mock=False, history=History(db))
    e.set_pref("dim", 2)
    e.set_pref("lenses", [MINE])                                  # built-ins come back by themselves
    e.set_pref("lens", "L5")
    e.history.close()
    again = RainEngine(mock=False, history=History(db))
    assert again.prefs["dim"] == 2 and again.prefs["lens"] == "L5"
    assert again.prefs["lenses"][-1]["name"] == "MAIL"


def test_unknown_and_stale_stored_values_are_ignored(tmp_path, caplog):
    db = tmp_path / "h.db"
    h = History(db)
    h.put_pref("someday", '"x"')
    h.put_pref("dim", "9")
    h.put_pref("lens", '"L7"')                                    # names a lens that is not stored
    h.put_pref("glass", "not json")
    h.close()
    e = RainEngine(mock=False, history=History(db))
    assert e.prefs == P.defaults()
    assert "someday" in caplog.text


def test_docs_prefs_md_is_in_sync_with_the_table():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "prefs_doc.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + " (run: .venv/bin/python tools/prefs_doc.py)"
    for key in P.PREFS:
        assert f"`{key}`" in (ROOT / "docs" / "prefs.md").read_text()
