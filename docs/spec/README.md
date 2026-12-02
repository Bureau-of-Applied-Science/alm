# Phase specs

`docs/PLAN.md` says where ALM is going and in what order. The files here say **exactly what each phase changes,
how to tell it is done, and what must not break**. They are written before the code, reviewed, then
followed. When a phase lands, its facts move into `ARCHITECTURE.md` and the spec gets a `Status: built`
line and a link to the commits; it is not deleted, because it records why.

| Spec | Phase | State |
|---|---|---|
| [`P1-package.md`](P1-package.md) | Package move, test tiers, collector ships the package | built 2026-11-27 |
| [`P2a-feed-contract.md`](P2a-feed-contract.md) | `Entry`, `Feed`, today's parsers ported with identical output | built 2026-11-27 |
| [`P2b-pattern-feeds.md`](P2b-pattern-feeds.md) | Pattern feeds, families, `alm feed sample/check`, catalogue in the handshake | built 2026-11-27 (guide test pending) |
| [`P3-prefs-lenses.md`](P3-prefs-lenses.md) | Preferences, lenses with ghosts, trace, digest by family | built 2026-11-27 (by-eye checks pending) |
| [`P4-module-glass.md`](P4-module-glass.md) | Control module, glasses, legibility enforced, fonts served | built 2026-11-27 (by-eye checks pending) |
| [`P4b-glass-picture.md`](P4b-glass-picture.md) | The G4 picture chosen from the control module | ready |
| [`P8-tape.md`](P8-tape.md) | The tape: timeline exploration, ranges, seek, speed, landmarks, gaps, fast-forward, go to, overview frame | built 2026-11-28 (by-eye checks pending) |
| [`P8d-marks.md`](P8d-marks.md) | The MARKS row as a reel of the whole record that moves with the window | built 2026-11-30 (by-eye checks pending) |
| [`P10-pages-demo.md`](P10-pages-demo.md) | The real engine in the browser (Pyodide) as a static demo on GitHub Pages, tape included | ready, steps 1-2 done |
| [`P10b-loading-card.md`](P10b-loading-card.md) | The demo's loading card in the clock's grammar, leaving with its glitch | built 2026-12-01 (by-eye checks pending) |
| P5 to P7, P9 | CLI and enrollment, Windows, annunciator, HTTPS | `docs/PLAN.md` 12 only |

## Every spec has the same parts

1. **Goal**: one paragraph, what is different for a person when it is done.
2. **Non-goals**: what this phase deliberately does not do, so scope cannot creep.
3. **Starting point**: facts about the code today that the work depends on, with file and line names.
4. **Design**: the shapes, names and rules. Code sketches are normative where they say so.
5. **Compatibility**: what keeps working unchanged during and after (live service, deployed collectors,
   old screens, the extension, the README media).
6. **Steps**: the commit sequence. Each step leaves the tests green and the live service runnable.
7. **Acceptance**: the tests and checks that prove it, including the ones a person must do by eye.
8. **Risks**: what could go wrong and how the steps guard against it.
9. **Open questions**: decided before the phase starts, never during.

## Rules that apply to every phase

- The invariants in `ARCHITECTURE.md` 17 hold at every commit.
- **Legibility (DESIGN 4.10)**: any change that adds or restyles text runs `tools/legibility.py` on the
  states it touched. From P4 this is a test; before P4 it is a step in the spec's acceptance list.
- Public repo: generic names (`myserver`), documentation addresses, no real hosts, users or paths.
- The live service (`systemctl --user restart alm`) and the deployed collector keep working after every
  step. A step that needs a collector redeploy says so in its commit message.
- Run the fast tests after every step and the full suite before the last commit of a phase.
- Prose: plain, direct, no em dashes.
