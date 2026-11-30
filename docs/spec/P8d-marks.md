# P8d: the marks reel

Status: built 2026-11-30 (cec8fd3 query, 815dbca rail, 1906355 reel and stepping); see section 10. Was: ready. Amends P8 sections 4, 6.2 to 6.4. Product spec: DESIGN 5.12, to be amended with the build.

## 1. Goal

The MARKS row under the tape becomes a reel of every mark in the record, in time order, that slides as the window
is moved along the tape. A person can drag the window and watch the marks pass, or swipe the marks and watch the
window follow. Marks keep their identity while zooming and panning, and nothing moves because the pointer did.

## 2. Non-goals

- Flags pinned at their true x position. The rail notches carry position.
- Filtering the reel by type, acknowledging or annotating marks, new landmark types.
- Marks older than the screen's own record (P8c).
- Any change to what is recorded, to the collector's protocol or to `landmark_play`.

## 3. Starting point

- `nearestMarks` (`web/js/tape.js`) takes the five marks nearest the cursor, else the cue start, else the view's
  right edge, from the view's own query. A frame drag redraws the old reply and queries only on release. Leaving the
  tracks clears the cursor, so the row changes while the pointer travels to it.
- `renderMarks` and the rail replace their HTML on every render.
- `landmarks` (`alm/tape.py`) merges per type and slice, so counts and times depend on zoom and pan. "Rare" means
  rare within the range.
- `stepMark` measures from the head, which starts half a span before the mark just played, so `MARK >>` during
  that stretch picks the same mark again (read from the code, to be confirmed by a failing test).
- The live record over 7 days (2026-11-30, merged at 500 slices): 134 marks, of them 57 desk, 52 link lost or
  restored, 21 bursts, 4 rare errors.

## 4. Design

### 4.1 The marks query

`tape_marks{id, trace}` is answered to the asking client with `tape_marks{id, marks, oldest, now}`, from a worker
thread, covering the whole record. A mark is `{key, t, type, detail, n, to?}`.

- **Merging** is by type in fixed 5 minute clock buckets (`floor(t / 300)`). Bursts merge only with bursts from
  the same address, so `BURST x3` is always one address. `key` is `type:bucket`, and `burst:bucket:address` for a
  burst. `t` and `detail` are the first member's. Zoom and pan never change a mark.
- **Links**: `lost` and the next `back` of the same `link` are one mark of type `link`, at the loss, detail
  `<link> 4M`, with `to`. `stale` and `fresh` pair the same way and keep the type `stale`. A loss with no return
  recorded keeps its own mark with no length (a follower restarted while a link is down never records the return;
  the live record has several). The newest unreturned loss of a link that is down now reads `<link> DOWN`. A return
  whose loss is not in the record is dropped.
- **Rare error**: an error whose signature occurs at most 3 times among the record's newest 20,000 errors
  (`RARE_SCAN` becomes a limit, no longer a reason to find nothing). Muted sources and families are left out.
- **Trace**: first and last appearance in the record, computed only when `trace` is true. That query reads JSON in
  every row, so the page asks for it when the traced value or the lens changes, not on the timer.
- At most 500 marks, dropped oldest first within the least rare type (`MARK_PRIORITY`; desk goes first).
- `tape_query` keeps `gaps` and stops sending `landmarks`. The rail, the desk ticks and the reel read one list.

The page asks on opening the tape, then with the existing 20 s refresh, on a link's return and on a lens change.

### 4.2 The reel

- One row of keys in time order, every mark except `desk`. Keys are updated in place by `key`, never rebuilt, so
  a press is never lost to a refresh.
- **Mapping.** With `lo` the record's start, `R` the length from `lo` to now and `S` the view's span, the
  **anchor** is `a = lo + (from - lo) * R / (R - S)`. It runs from `lo` (window at the oldest end) to now (window
  at the newest end) and always lies inside the view.
- The anchor's place `p` in the reel is interpolated linearly between the centres of the two neighbouring keys,
  with `lo` and now at the reel's two ends. With `W` the row's width and `T` the reel's, the offset is
  `p * (T - W) / T` and a short chassis-amber tick above and below the keys stands at `p` less the offset. So
  the line moves across the row in step with the reel's own length, the reel only ever moves one way and neither
  end shows blank space. (A line placed by time instead would drag the reel backwards through quiet days.)
- A key whose mark is inside the view gets a lit border and cream time. Others keep the normal key style (never
  dimmed, DESIGN 4.10).
- A frame drag, a scale drag, arrow keys, zoom and go to all move the reel in the same event. No query is needed.
- **Swiping** the reel (pointer drag past 5 px, or horizontal wheel) sets the anchor and moves the view by the
  inverse, `from = lo + (a - lo) * (R - S) / R`, which stops following. The reel stays where it was put until the
  view changes again (marks at the same instant share a time but not a place). When the view is all of the record
  or nearly (`R - S` at most 5% of `S`) there is no line and the swipe scrolls the reel alone. A drag that started
  on a key never plays it.
- **While playing and following**, the last mark the head has passed stands in the middle (short of the reel's
  ends), a mark just picked counting as passed although the head starts before it. The reel steps when the head
  passes a mark; it does not glide.
- The pointer over the tracks does not move the reel.
- No marks: `NONE IN THE RECORD`.

### 4.3 Playing and stepping

- Tapping a key plays around it (`landmark_play`, span by zoom, as now) and resumes following.
- The page remembers the mark last played. `<< MARK`, `MARK >>`, `,` and `.` step from it while the playback is
  that mark's, otherwise from the head, otherwise from the anchor. They walk the reel's list, so desk is skipped.
- Pointing at a key lights its rail notch, and pointing at a notch lights its key.

### 4.4 Desk

Desk events leave the reel and the stepping. Their cream ticks under the baseline stay. The engine still records
them and playback still shows them.

## 5. Compatibility

`web/` is read per request; `alm/web.py`, `engine.py` and `tape.py` need `systemctl --user restart alm`.
`history.py` imports `tape.py` and the collector ships the package, so redeploy the collector first, as always,
though it gains no behaviour. An old page against a new engine would find no landmarks: reload it. No migration.

## 6. Steps

1. `tape_marks` in `alm/tape.py`, engine and web action: merging, pairing, rare errors, cap. Tests.
2. The rail and desk ticks read the new list; `tape_query` drops `landmarks`.
3. The reel: keys in place, mapping, lit state, motion with the window. Legibility run.
4. Swipe, tap, stepping (with the failing test first), notch and key highlight.
5. DESIGN 5.12, ARCHITECTURE, README, screenshots (`--only tape,replay`, then look at them), As built.

## 7. Acceptance

- Unit: marks do not depend on a view; bursts from two addresses in one bucket stay two marks; a lost and back pair is one mark with its length; an unreturned loss says
  `DOWN` only while the link is down; muted errors are absent; the cap keeps rare types; under 100 ms without trace on the 5M-row store (slow).
- Browser: dragging the frame moves the reel before release; the oldest mark is reachable at the oldest end and the
  newest at the newest; moving the pointer from the tracks to a key changes nothing; swiping moves the view and
  plays nothing; `MARK >>` twice visits two marks; no desk key appears.
- Legibility: `tools/legibility.py` with the tape open, exploring and playing.
- By eye on the device: touch swipe, and whether the stepped motion in playback reads well.

## 8. Risks

- Interpolated motion is uneven (a quiet day crawls, a cluster races). Intended; judge by eye.
- Touch swipe against tap on a small key: the 5 px threshold, tested in the browser tier and on the device.

## 9. Open questions

None. Decided 2026-11-30: desk events leave the reel; bursts from different addresses stay separate.

## 10. As built

1. **The line is placed along the reel, not along time** (4.2 rewritten): placed by time, a quiet day would have
   dragged the keys backwards while the window moved forward. It is two short ticks, above and below the keys, since
   a full line crossed their text.
2. **Unreturned losses** (4.1 rewritten during step 1): the live record has losses with no return (follower
   restarts), so `DOWN` is said only of a link that is down now.
3. **A swiped reel stays put** until the view changes, so two marks at one instant do not make it snap.
4. **All of the record** means `R - S` at most 5% of `S`, not under a minute: a 7 day window on a 7 day record
   has less room than the 1% that snaps a view to now.
5. **The `MARK >>` bug** of section 3 was confirmed by a failing test and fixed.
6. **Found on the way**: the server discarded the record strip's query when a view query followed (the known tape
   test flake of `docs/PLAN.md` 15). Fixed in its own commit.
7. Steps 3 and 4 are one commit.
8. **To do**: deploy (collector, then `systemctl --user restart alm`), then on the device the touch swipe and how the
   stepped motion reads in playback.
