# P10: the demo on GitHub Pages

Status: **ready** (2026-12-01). Decisions in section 9 are made. Steps 1 to 5 built 2026-12-01; the first deploy and the by-eye checks are pending (see Progress).

## 1. Goal

Anyone can open `https://<owner>.github.io/alm/` and use the real page with invented data: the rain, catch and
inspect, lenses, prefs, trace, and the whole tape (ranges, speeds, seek, cue, marks, landmarks, go to, overview).
There is no server. The engine that answers is the real `alm/engine.py`, running in the browser.

## 2. Non-goals

- No real data, ever. The demo seeds from `alm/demo.py` only.
- No new product behaviour. Nothing in `alm/` changes meaning; the only edits there are the ones in 4.4.
- No collector, ssh, extension, token or Origin handling in the demo.
- Not a second implementation of the engine (a JS port would drift; rejected, section 8).
- Not served by `alm/web.py`; the live service is untouched.

## 3. Starting point

- The page talks to the engine through exactly one door: `new WebSocket(...)` in `web/js/socket.js:25`, plus
  `setSender` in the same file. Everything else is DOM.
- The engine is stdlib only (asyncio, sqlite3, json, re, ipaddress, dataclasses). `threading` appears once,
  as a lock in `alm/history.py:113`. Third-party code is only in `alm/web.py` (fastapi) and the CLI.
- `python -m alm --demo` already does the setup we need: `History(":memory:")`, `demo.seed(history, now)`,
  `demo.feed(engine)` (alm/main.py:48-67).
- `alm/web.py:150-210` is the whole action dispatch (catch, tape_query, playback, set_pref ...). `to_thread`
  is used only for tape queries and marks.

## 4. Design

### 4.1 Shape

```
pages/                      built output, not committed (gh-pages artifact)
  index.html                web/index.html with one added <script> setting window.ALM_DEMO
  css/ js/ img/ fonts/      copied from web/
  demo/
    alm-py.zip              the alm/ package (+ knowledge/explanations.json, feeds/ if the engine reads them)
    bridge.py               the browser twin of alm/web.py's dispatch
    demo-socket.js          FakeSocket: same surface as WebSocket, talks to the Pyodide worker
    worker.js               loads Pyodide, runs bridge.py
```

### 4.2 Runtime

- A Web Worker loads Pyodide (version pinned, see open question 1), unpacks `alm-py.zip` into its
  virtual filesystem, and imports `alm.engine`.
- `bridge.py` builds `RainEngine(history=History(":memory:"))`, calls `demo.seed`, starts the engine, starts
  `demo.feed`, then exposes `handle(msg_json)`: the same dispatch as `web.py`, calling the same engine
  methods, and a callback that posts every engine event (`subscribe()` queue) and every direct reply
  (`explain`, `tape`, `tape_marks`) back to the page.
- `to_thread` calls become direct calls (Pyodide has no threads; the queries are in-memory and fast, and the
  5M-row timing test is about the real DB, not the demo's one day).
- `demo-socket.js` implements `readyState`, `send`, `addEventListener('open'|'message'|'close')` and
  nothing else. `socket.js` picks it when `window.ALM_DEMO` is set; otherwise it is byte-for-byte as now.

### 4.3 Time

The engine's clock is `time.time()` / `time.monotonic()`. Seeding at page load makes the day of history end
"now", exactly as `--demo` does. Reloading restarts the demo; nothing persists (prefs and lenses write to the
Pyodide in-memory filesystem, which is discarded). The page shows a small, always-visible "DEMO: invented data"
mark in the nameplate area (text, legible per DESIGN 4.10).

### 4.4 Changes to `alm/` (kept to the minimum)

- Anything that reads `Path.home()` or `XDG_CONFIG_HOME` must work against the Pyodide home (it does: it is a
  normal path). Verify, change only if it fails.
- If `web.py`'s dispatch is worth sharing, extract it into `alm/dispatch.py` (`async handle(engine, msg, owner)`
  returning direct replies) and have both `web.py` and `bridge.py` call it. Preferred over copying 60 lines,
  because a new action then reaches the demo for free. Behaviour of `web.py` stays identical (existing tests
  are the proof). Decided in step 2.

### 4.5 Build and deploy

- `tools/build_pages.py` assembles `pages/` and runs the sanitizer the screenshots use over the seeded data
  (RFC 5737/3849 addresses only, denylisted words absent). It fails the build otherwise.
- `.github/workflows/pages.yml`: on push to `main`, run the fast tier, run `build_pages.py`, upload the
  artifact, `actions/deploy-pages`. Needs the owner to enable Pages with source "GitHub Actions" (a repo setting).
- Pyodide files are loaded from the jsDelivr CDN at the pinned version, or vendored into `pages/` (open question 1).

## 5. Compatibility

- The live service, the extension, the collector and `web/` served by `alm/web.py` do not change behaviour.
- `socket.js` gains one branch; with no `ALM_DEMO` the path is the existing one.
- `tests/test_public.py` guards tracked files: the workflow and tool use generic names only.

## 6. Steps

1. **Engine in Pyodide, no UI.** A script that loads the zip in Pyodide under Node or Playwright, seeds,
   starts, sends `tape_query`, and compares the reply with the same query against `python -m alm --demo`'s
   engine. Test: replies equal for fixed `now`. Commit.
2. **Dispatch shared** (`alm/dispatch.py`) or copied into `bridge.py`, per 4.4. Existing tests green.
3. **FakeSocket + worker + bridge**, `?demo` flag, built by `tools/build_pages.py` into `pages/`. Browser-tier
   test: open `pages/` over a static server, rain appears, catch opens the explanation, open the tape, a
   range plays.
4. **Sanitizer gate and DEMO mark** in the build; legibility check (`tools/legibility.py`) on the mark.
5. **Workflow** `pages.yml`. First deploy is the owner's to approve (it publishes).
6. **Docs**: README link, `ARCHITECTURE.md` (module map, invariants unchanged), OPERATIONS, spec As built.

## 7. Acceptance

- Test: tape reply parity (step 1). Browser test: rain, catch, explain, tape open, range play, seek, cue,
  lens change, all against the static build with no Python server running.
- Test: the built `pages/` contains no address outside the documentation ranges and no denylisted word.
- By eye (owner): load time on the Chromebook, the feel of the tape at each speed, the DEMO mark.
- Measured and recorded in As built: download size (Pyodide is about 10 MB compressed) and time to first rain.

## 8. Risks

| Risk | Guard |
|---|---|
| Pyodide first load is slow (several seconds, ~10 MB) | A plain "starting the engine" state on the glass; cache headers from Pages; measure in step 3. |
| Something in the engine needs a thread or a missing stdlib module in Pyodide | Step 1 finds it before any UI work; fall back to a thin shim for that call only. |
| Demo drifts from the product | It runs the product's engine; the parity test and the browser test run in CI on every push. |
| Real data leaks into the public site | Seed is `demo.py` only; build gate in step 4; `test_public.py`. |
| Rejected: JS port of the tape | Duplicates `history.tape`, `playback`, lenses; drifts. Rejected. |
| Rejected: recorded-event replay | Cannot answer arbitrary tape ranges or seeks. Rejected now that tape is required. |

## 9. Decisions (owner, 2026-12-01)

1. **Vendored.** (Question was: Pyodide from the jsDelivr CDN (nothing vendored, a third-party request on page load) or vendored into the
   Pages build (about 10 MB more in the artifact, no third party)? The
   product's own fonts are served locally for the same reason, P4.)
2. **Actions** (recommended, accepted; not yet confirmed by the owner). Question: does the repo publish to `<owner>.github.io/alm/` from this repo's Actions, or from a separate `gh-pages`
   branch? Recommendation: Actions, no extra branch.
3. **A "Starting the engine" state on the demo page only** (owner). It shows while Pyodide loads and the engine
   seeds; the product page and `alm/web.py`'s `index.html` never contain it (it is injected by the build).

## 10. Progress

- Step 1 done: the engine seeds and answers `tape` and `tape_marks` inside Pyodide 314.0.8 (Python 3.14.2, the
  `pyodide` npm package, core files only; sqlite3 is built in). Parity: `History.tape` over a seeded day at a
  fixed `now` has the same sha in CPython 3.11 and Pyodide. Note: the engine's background loops keep a Node
  process alive; a probe must `process.exit`.
- Step 2 done: `alm/dispatch.py` (`handle`, `tape_reply`, `marks_reply`); `alm/web.py` calls it. Fast tier green.
- Steps 3 to 5 done (2026-12-01): `web-demo/` (`bridge.py`, `worker.js`, `demo-socket.js`, `demo.css`),
  `tools/build_pages.py`, one branch in `web/js/socket.js`, `.github/workflows/pages.yml`, `tests/test_pages.py`.
  The "Starting the engine" screen and "Demo: invented data" mark are injected into `index.html` by the build.
  Measured locally, headless Chromium: build 14.1 MB (Pyodide core 13 MB, package 0.1 MB), the engine is ready
  in about 6.7 s from `goto`, then rain, catch and explain, the tape (24H tracks, marks), mark play all work
  against a plain static server.
- Deviations: the 4.4 plan to share dispatch held. `tape_query` supersede logic stays in `web.py` only (the
  demo's queries are synchronous, so nothing can be stale).
- Not done: step 6 docs partly (`ARCHITECTURE.md`, `OPERATIONS.md` done; README link waits for the first deploy
  so it cannot 404). Not verified: a real GitHub Actions run, the Chromebook, a slow connection, Safari or
  Firefox (Pyodide module workers), `prefers-reduced-motion` look of the starting screen.
