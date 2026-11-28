# P1: package move, test tiers, collector ships the package

Status: built 2026-11-27 (commits ac5f105 tiers, aec21a9 move, 90f2643 collector install, plus docs). Depends on nothing. Blocks P2a.

## Goal

The Python modules live in one importable package, `alm/`, so the project can be installed as a package
later (P5), contributors find code by responsibility, and the collector is deployed as a package instead of
three loose files. Behaviour does not change at all: same output, same flags, same service, same
collector protocol.

## Non-goals

- No renamed flags, no new CLI (`alm ...` is P5). `python main.py` stays the entry point.
- No behaviour changes, no new features, no refactors inside modules beyond import lines and the two
  `__file__` paths. A diff that changes logic does not belong in P1.
- No `pyproject.toml` console script yet. A minimal `pyproject.toml` is allowed only if needed for tests.
- The collector keeps Python 3.10 compatibility (no `tomllib`, no 3.11-only syntax) in every module it
  imports.

## Starting point (2026-11-27)

Top-level modules and what imports them:

| Today | Imported by |
|---|---|
| `rain_engine.py` | `main`, `rain_tui`, `rain_web`, tests (`conftest` patches `rain_engine.time`) |
| `playback.py` | `rain_engine`, `rain_web`, `rain_tui` (lazy), tests |
| `history.py` | `main`, `rain_engine`, `playback` (`Row`), `tools/explain.py`, tests |
| `burst.py` | `rain_engine`, `alm_collector`, tests |
| `explain.py` | `main` and `rain_engine` (lazy), `tools/explain.py`, tests; `CATALOGUE = Path(__file__).parent / "knowledge"/...` |
| `tail.py` | `main`, `alm_collector`, tests (13 `monkeypatch.setattr(tail.asyncio, ...)`) |
| `rain_web.py` | `main`; `WEB_DIR = Path(__file__).parent / "web"` |
| `rain_tui.py` | `main`, tests |
| `demo.py` | `main` (lazy), tests |
| `alm_collector.py` | tests (also run by path: `tests/test_collector.py` lines 59, 91, 94) |
| `main.py` | `deploy/alm.service` (`.venv/bin/python main.py`), `install.sh`, `tests/test_browser.py`, `tools/screenshots.py`, `tests/test_install.py` asserts the unit text |

`tail.py` refers to `RainEngine` only in annotations (`from __future__ import annotations`, no import), so
the collector does not pull in the engine. Keep it that way.

**The deployed collector path is part of the protocol.** Screens run
`python3 ~/alm-collector/alm_collector.py stream ...` over ssh (`tail.COLLECTOR_CMD`; also
`tools/doctor.py` line 127 and `ALM_COLLECTOR_CMD`). A screen updated before its collector, or a collector
updated before its screens, must both keep working.

## Design

### Layout

```
alm/
  __init__.py        empty apart from a docstring; must import nothing (the collector imports the package)
  engine.py          was rain_engine.py
  playback.py
  history.py
  burst.py
  explain.py         CATALOGUE = Path(__file__).resolve().parent.parent / "knowledge" / "explanations.json"
  tail.py
  web.py             was rain_web.py;  WEB_DIR = Path(__file__).resolve().parent.parent / "web"
  tui.py             was rain_tui.py
  demo.py
  collector.py       was alm_collector.py
  main.py            was main.py (the body: arg parsing and run())
main.py              shim: `from alm.main import cli; cli()`; keeps the service unit and docs valid
alm_collector.py     shim: puts its own directory on sys.path, then `from alm.collector import main; main()`
```

`web/`, `knowledge/`, `extension/`, `tools/`, `deploy/` stay at the top level.

Inside the package, imports are absolute (`from alm.history import History`), never relative, so a module
can be run or read alone. The old top-level module names get **no** shims except the two entry points:
anything importing `rain_engine` is updated in this phase.

### The engine clock

`tests/conftest.py` installs the fake clock as `monkeypatch.setattr(alm.engine, "time", shim)`. The rule in
ARCHITECTURE 16 and CLAUDE.md becomes "the fake clock replaces `alm.engine.time` only". Update both texts.

### Collector deployment

`deploy/install-collector.sh` copies:

```
~/alm-collector/alm_collector.py        the shim (unchanged path: old screens keep working)
~/alm-collector/alm/                    the whole package (tar over the script's existing ssh connection)
```

The whole package, not a hand-kept file list: later phases add modules the collector needs (`entry.py`,
`feed.py`, `feeds/`) and a forgotten file would fail only on the server. The collector imports only what it
needs, and a test (Acceptance) proves that importing `alm.collector` loads no screen-only dependency.
The script replaces `~/alm-collector/alm/` atomically (unpack to `alm.new/`, then `mv`) and removes the old
loose `~/alm-collector/tail.py` and `burst.py` (so the shim cannot import a stale copy). The systemd unit (`deploy/alm-collector.service`) keeps
`ExecStart=@PYTHON@ %h/alm-collector/alm_collector.py run @ARGS@`. The dry-run output lists the new files.

### Test tiers

- `tests/conftest.py` marks every test in `test_ui.py`, `test_timeline_ui.py`, `test_extension.py`,
  `test_browser.py` and `test_screenshots.py` with `@pytest.mark.browser` (by file name in
  `pytest_collection_modifyitems`, so the files themselves do not change).
- `pytest.ini`: register the marker; `addopts = -m "not browser"`. Fast tier: `.venv/bin/pytest`.
  Everything: `.venv/bin/pytest -m ""`. Browser only: `.venv/bin/pytest -m browser`.
- Record the fast tier's wall time in the commit message. Target: under two minutes. If it is over, list
  the slowest ten (`--durations=10`) in `docs/TODO.md` rather than fixing them in P1.

## Compatibility

| Thing | Must still work |
|---|---|
| Live service | `deploy/alm.service` unchanged; `systemctl --user restart alm` after each step; `curl` returns 200 |
| Deployed collector, old screen | old screen runs `~/alm-collector/alm_collector.py stream`: the shim serves it |
| New screen, old collector | the screen's command did not change, so an un-redeployed collector still answers |
| `install.sh`, `tools/doctor.py`, `tools/screenshots.py`, `tools/explain.py` | run unchanged from the repo root |
| README media | `tools/screenshots.py --only hero` still runs (spot check, do not commit new media) |
| Extension | untouched |

## Steps

1. **Tiers first** (no moves): conftest marker, `pytest.ini`. Fast tier green; full suite green.
2. **Move and rename** in one commit with `git mv` for every module, then fix imports, the two `__file__`
   paths, the conftest clock target and the two shims. No other edits. `git log --follow` must show each
   file's history (check `git log --follow --oneline alm/engine.py | head`).
3. **Collector deploy**: `install-collector.sh` copies the package and removes the loose files;
   `tests/test_install.py` dry-run expectation updated; `tests/test_collector.py` runs the shim by path as
   before.
4. **Docs**: ARCHITECTURE 3 (module map, file names), 10, 16, 18; AGENTS.md "where to change what"; CLAUDE.md
   quick facts (private file, edit locally); docs/OPERATIONS.md if it names files.
5. **Redeploy the collector** to myserver by hand (`deploy/install-collector.sh myserver`), then confirm a
   screen follows: `alm collector` lines arrive and `tools/doctor.py` is clean.

## Acceptance

- Fast tier and full suite green; counts equal to before the move (no test silently dropped:
  compare `pytest --collect-only -q | tail -1` before and after).
- `git grep -n "rain_engine\|rain_web\|rain_tui\|^import tail\|from tail import\|import alm_collector"` returns
  only historical docs (`DESIGN.md` 11, `docs/PLAN.md`), never code.
- `python -c "import alm.collector"` on Python 3.10 (any 3.10 interpreter, or `uv run -p 3.10`) imports
  without error and without importing `fastapi`, `uvicorn` or `textual` (`sys.modules` check in a test).
- Live service restarted and serving; deployed collector streaming through the shim.
- Behaviour identical: `tests/test_demo.py` deterministic output unchanged; one 5-minute timeline played by
  eye on the live service.

## Risks

- **A stale loose `tail.py` on the collector host** shadows the package copy. Step 3 removes it, and the
  shim inserts its own directory first on `sys.path`, which contains `alm/` but, after cleanup, no
  `tail.py`.
- **Path drift** for `web/` and `knowledge/`: covered by `test_browser.py` (serves the page) and
  `test_explain.py` (reads the catalogue).
- **Monkeypatch targets** in tests silently patching the wrong module: the clock test in
  `test_engine.py` fails loudly if the shim is not installed; for `tail.asyncio` patches, the tests assert
  on the patched behaviour already.

## Open questions

None. (Considered: renaming the package `rain`; rejected, the product and command are `alm`.)
