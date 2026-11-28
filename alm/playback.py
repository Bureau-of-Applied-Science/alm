"""Timeline playback scheduling, DESIGN 5.6. Pure logic: no asyncio, no engine, takes the clock as an argument.

A virtual clock sweeps from v_start to v_end over `duration_s` of real time. Each stored entry becomes due
when the virtual clock reaches its timestamp. Playback is a digest: a per-second budget is spent errors
first (never dropped), then warns, then everything else, each sampled evenly and shared fairly across families,
then across the sources within each family (P3). The active lens decides what is a candidate at all: ghosts and
muted entries spend no budget, and a lens change mid-playback replans from the playback head.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Optional

from alm import lenses as L
from alm.history import Row, as_row

WINDOWS = {"5m": 300, "30m": 1800, "1h": 3600, "6h": 21600, "12h": 43200, "24h": 86400}
# (window seconds, playback seconds), DESIGN 8. Other windows (away-replay) interpolate between these.
DURATIONS = [(300, 30), (1800, 60), (3600, 90), (21600, 150), (43200, 180), (86400, 240)]
BUDGET_PER_S = 2.0
MIN_DURATION_S = 15.0
# speeds (docs/spec/P8-tape.md 2.1): a factor on the default duration; "real" sweeps at 1 virtual second per second
SPEEDS = {"half": 0.5, "1": 1.0, "2": 2.0}
REAL_MAX_S = 1800.0                 # 1:1 only for ranges of 30 minutes or less
REAL_BUDGET = 1e9                   # at 1:1 everything plays; the screen's MAX_ACTIVE is the only limit
KINDS = ("window", "range", "landmark", "trace", "catchup", "away")
# Fast-forward through quiet (asked for during P8): when nothing is planned for a while, the head jumps ahead to just
# before the next entry instead of sweeping empty time. A breath of quiet first, so the glass can settle.
SKIP_QUIET_S = 2.0                  # real seconds until the next planned entry that make a stretch "quiet"
SKIP_BREATH_S = 1.0                 # ...and at least this long since the last entry appeared
SKIP_LEAD_S = 0.75                  # the head lands this long (real) before the next entry


def speed_ok(speed, span_s: float) -> bool:
    return speed in SPEEDS or (speed == "real" and span_s <= REAL_MAX_S)


def duration_for(span_s: float, speed: str = "1") -> float:
    """Real seconds a playback of `span_s` takes at `speed`: the DESIGN 8 table divided by the factor, or the span
    itself at 1:1. Half speed takes twice as long and so shows a fuller digest (the per-second budget is fixed)."""
    if speed == "real":
        return span_s
    return playback_duration(span_s) / SPEEDS[speed]


def playback_duration(window_s: float) -> float:
    if window_s <= DURATIONS[0][0]:
        return max(MIN_DURATION_S, DURATIONS[0][1] * window_s / DURATIONS[0][0])
    for (w0, d0), (w1, d1) in zip(DURATIONS, DURATIONS[1:]):
        if window_s <= w1:
            return d0 + (d1 - d0) * (window_s - w0) / (w1 - w0)
    return float(DURATIONS[-1][1])


def pick_even(items: list, n: int) -> list:
    """n items spread evenly across the list, keeping order."""
    if n <= 0:
        return []
    if n >= len(items):
        return list(items)
    return [items[int(i * len(items) / n)] for i in range(n)]


def _by_source(rows: list[Row]) -> dict[str, list[Row]]:
    groups: dict[str, list[Row]] = {}
    for r in rows:
        groups.setdefault(r[2], []).append(r)
    return groups


def _fair(groups: dict[str, list[Row]], n: int, rot: int) -> list[Row]:
    """n rows shared round-robin across sources (start rotated per bucket so no source is always first),
    each source contributing an evenly spread sample of its own rows."""
    if n <= 0 or not groups:
        return []
    names = sorted(groups)
    k = rot % len(names)
    names = names[k:] + names[:k]                              # rotate the start per bucket: no source is always first
    lists = [pick_even(groups[s], n) for s in names]
    out: list[Row] = []
    i = 0
    while len(out) < n and any(i < len(l) for l in lists):
        for l in lists:
            if i < len(l) and len(out) < n:
                out.append(l[i])
        i += 1
    return out


def _family(r) -> str:
    return (r.family if isinstance(r, Row) else "") or "app"


def _fair_by_family(rows: list[Row], n: int, rot: int) -> list[Row]:
    """n rows shared fairly across families first (round-robin, start rotated per bucket), then within each
    family across its sources (`_fair`). Five sources in one family and one in another: the lone source gets
    half, not a sixth. A family that cannot use its share leaves it to the others."""
    if n <= 0 or not rows:
        return []
    fams: dict[str, list[Row]] = {}
    for r in rows:
        fams.setdefault(_family(r), []).append(r)
    names = sorted(fams)
    k = rot % len(names)
    names = names[k:] + names[:k]
    quota = dict.fromkeys(names, 0)
    left = n
    while left > 0:
        gave = False
        for f in names:
            if left > 0 and quota[f] < len(fams[f]):
                quota[f] += 1
                left -= 1
                gave = True
        if not gave:
            break
    out: list[Row] = []
    for f in names:
        out += _fair(_by_source(fams[f]), quota[f], rot)
    return out


def signature(row: Row) -> str:
    """A message template: source plus the first two words with digits masked, so every
    `Invalid user <name> from <ip> port N` probe shares one signature and `Accepted publickey` has another."""
    words = re.sub(r"\d+", "#", row[3].lower()).split()[:2]
    return row[2] + " " + " ".join(words)


NOISY_MIN = 20          # a template must repeat at least this often...
NOISY_SHARE = 0.02      # ...and make up this share of the window to count as noise


NOISY_SLOT_EVERY = 4    # one bucket in this many lets noisy templates go first, so they stay represented


def select_bucket(rows: list[Row], cap: int, rot: int, noisy: frozenset = frozenset()) -> list[Row]:
    """The digest for one bucket.

    * Errors are never dropped.
    * What room is left goes half to *priority* warns and half to the general pool; either side takes
      what the other cannot fill.
    * A template that repeats heavily across the window (scanner probes, cron, firewall blocks) is *noisy*.
      Noisy warns are demoted from the priority slot into the general pool, and within the general pool
      non-noisy entries go first, except in one bucket of NOISY_SLOT_EVERY where noisy ones lead, so a
      representative sample of the noise still appears.
    * Every pool is shared fairly across families, then across sources within a family (P3).
    """
    is_noisy = lambda r: signature(r) in noisy
    errors = [r for r in rows if r[1] == "error"]
    prio = [r for r in rows if r[1] == "warn" and not is_noisy(r)]
    general = [r for r in rows if r[1] != "error" and not (r[1] == "warn" and not is_noisy(r))]
    calm = [r for r in general if not is_noisy(r)]
    loud = [r for r in general if is_noisy(r)]
    room = cap - len(errors)
    picked = list(errors)
    if room > 0:
        wn, rn = len(prio), len(general)
        w = min(wn, (room + 1) // 2 if rn else room)
        r = min(rn, room - w)
        w = min(wn, room - r)
        picked += _fair_by_family(prio, w, rot)
        tiers = [loud, calm] if rot % NOISY_SLOT_EVERY == 0 else [calm, loud]
        first = _fair_by_family(tiers[0], r, rot)
        picked += first + _fair_by_family(tiers[1], r - len(first), rot)
    return picked


def candidates(rows: list[Row], lens: Optional[L.Lens], solo=frozenset(), trace=None) -> list[Row]:
    """The rows a playback may spend budget on: those the lens shows (ALM's own and desk rows always pass)."""
    if lens is None and not solo:
        return rows
    lens = lens or L.SHIPPED["L1"]
    return [r for r in rows if L.verdict(r, lens, solo, trace) == "show"]


class Playback:
    def __init__(self, rows: list[Row], v_start: float, v_end: float, real_start: float,
                 duration_s: Optional[float] = None, flagged_only: bool = False, budget: float = BUDGET_PER_S,
                 lens: Optional[L.Lens] = None, solo=frozenset(), trace=None, speed: str = "1"):
        self.v_start, self.v_end = v_start, v_end
        self.window_s = v_end - v_start
        self.speed = speed
        self.duration_s = duration_s if duration_s is not None else duration_for(self.window_s, speed)
        self.rate = self.window_s / self.duration_s            # virtual seconds per real second
        self.real_start = real_start
        self.flagged_only = flagged_only
        self.kind = "window"                                   # why it plays: one of KINDS
        self.budget = REAL_BUDGET if speed == "real" else budget
        self.paused = False
        self.skip_quiet = False                                # the engine sets the preference of the same name
        self.last_skip: Optional[tuple[float, float]] = None   # (from, to) of the latest fast-forward, for the event
        self._last_out = real_start
        self._paused_v = v_start
        self.shown = 0
        self.skipped = 0                                       # entries the clock passed that were not shown
        self.skipped_by: Counter = Counter()                   # ...per source
        self._last_now = real_start
        rows = [as_row(r) for r in rows]
        # noise is judged over the whole window as the lens shows it, once; a replan keeps it
        shown = candidates(rows, lens, solo, trace)
        freq = Counter(signature(r) for r in shown)
        limit = max(NOISY_MIN, NOISY_SHARE * len(shown))
        self.noisy_signatures = frozenset(sig for sig, n in freq.items() if n > limit)
        self._build(rows, shown, v_start, self.duration_s)

    def _build(self, rows: list[Row], shown: list[Row], v0: float, duration_s: float) -> None:
        """Plan the digest from v0 to v_end over `duration_s` of real time, one bucket per real second, so
        fairness holds across the entire window and not just within a single tick."""
        self._rows = rows                                      # every entry, in time order (skip accounting)
        n = max(1, int(duration_s + 0.999))
        cap = max(1, round(self.budget * duration_s / n))
        span = max(self.v_end - v0, 1e-9)
        buckets: list[list[Row]] = [[] for _ in range(n)]
        for r in shown:
            buckets[min(n - 1, max(0, int((r[0] - v0) / span * n)))].append(r)
        self._plan: list[Row] = []
        for i, b in enumerate(buckets):
            self._plan += sorted(select_bucket(b, cap, i, self.noisy_signatures), key=lambda r: r[0])
        planned = {id(r) for r in self._plan}                  # the plan holds the very row objects of `rows`
        self._unplanned = [id(r) not in planned for r in rows]   # per row: True when the digest leaves it out
        self._i_all = 0
        self._i_plan = 0

    def replan(self, rows: list[Row], now: float, lens: Optional[L.Lens] = None, solo=frozenset(),
               trace=None) -> None:
        """The lens changed: rebuild the plan from the playback head to v_end from `rows` (re-read from
        history), keeping real_start, rate, shown and the counters, so the clock does not jump and nothing
        already shown repeats. A paused playback stays paused."""
        self.step(now)                                         # account for everything up to the head first
        head = self.virtual_now(now)
        rows = [r for r in (as_row(r) for r in rows) if head < r[0] <= self.v_end]
        remaining = max((self.v_end - head) / self.rate, 1e-9)
        self._build(rows, candidates(rows, lens, solo, trace), head, remaining)

    def _place_head(self, v: float, now: float) -> None:
        """Put the head at virtual time v, keeping the rate: the clock continues from there."""
        self.real_start = now - (v - self.v_start) / self.rate
        if self.paused:
            self._paused_v = v

    def seek(self, rows: list[Row], v: float, now: float, lens: Optional[L.Lens] = None, solo=frozenset(),
             trace=None) -> None:
        """Jump the head to v (docs/spec/P8-tape.md 2.2). Everything passed before the jump stays counted; the span
        jumped over is not counted as skipped. Forward, the plan starts strictly after v, so nothing shown repeats;
        backward, it replays from v, which is what a backward seek is for. A held playback stays held."""
        self.step(now)
        v = min(max(v, self.v_start), self.v_end)
        forward = v >= self.virtual_now(now)
        self._place_head(v, now)
        rows = [r for r in (as_row(r) for r in rows) if (v < r[0] if forward else v <= r[0]) and r[0] <= self.v_end]
        remaining = max((self.v_end - v) / self.rate, 1e-9)
        self._build(rows, candidates(rows, lens, solo, trace), v, remaining)
        self._last_now = now

    def set_speed(self, speed: str, rows: list[Row], now: float, lens: Optional[L.Lens] = None, solo=frozenset(),
                  trace=None) -> bool:
        """Change speed from the head on: the remaining span gets the duration the new speed gives the whole range,
        pro rata; the clock keeps its place."""
        if not speed_ok(speed, self.window_s):
            return False
        self.step(now)
        head = self.virtual_now(now)
        self.speed = speed
        self.duration_s = duration_for(self.window_s, speed)
        self.rate = self.window_s / self.duration_s
        self.budget = REAL_BUDGET if speed == "real" else BUDGET_PER_S
        self._place_head(head, now)
        self.replan(rows, now, lens, solo, trace)
        return True

    def virtual_now(self, now: float) -> float:
        if self.paused:
            return self._paused_v
        return min(self.v_end, self.v_start + (now - self.real_start) * self.rate)

    def pause(self, now: float) -> None:
        if not self.paused:
            self._paused_v = self.virtual_now(now)
            self.paused = True

    def resume(self, now: float) -> None:
        if self.paused:
            self.real_start = now - (self._paused_v - self.v_start) / self.rate
            self.paused = False

    @property
    def planned(self) -> int:
        return len(self._plan)

    @property
    def done(self) -> bool:
        return (self._i_all >= len(self._rows) and self._i_plan >= len(self._plan)
                and self.virtual_now(self._last_now) >= self.v_end)

    def note_dropped(self, row: Optional[Row] = None) -> None:
        """The engine could not display a planned entry (screen full)."""
        self.skipped += 1
        self.shown -= 1
        if row is not None:
            self.skipped_by[row[2]] += 1

    def top_skipped(self, n: int = 3) -> list[list]:
        return [[s, c] for s, c in self.skipped_by.most_common(n)]

    def step(self, now: float) -> list[Row]:
        """Planned entries that have come due. Call every few hundred ms."""
        self._last_now = now
        if self.paused:
            return []
        vnow = self.virtual_now(now)
        while self._i_all < len(self._rows) and self._rows[self._i_all][0] <= vnow:
            if self._unplanned[self._i_all]:
                self.skipped += 1
                self.skipped_by[self._rows[self._i_all][2]] += 1
            self._i_all += 1
        out: list[Row] = []
        while self._i_plan < len(self._plan) and self._plan[self._i_plan][0] <= vnow:
            out.append(self._plan[self._i_plan])
            self._i_plan += 1
        self.shown += len(out)
        if out:
            self._last_out = now
        elif self.skip_quiet and now - self._last_out >= SKIP_BREATH_S:
            nxt = self._plan[self._i_plan][0] if self._i_plan < len(self._plan) else None
            target = self.v_end if nxt is None else nxt - SKIP_LEAD_S * self.rate
            if (target - vnow) / self.rate > SKIP_QUIET_S - SKIP_LEAD_S and target > vnow:
                self.last_skip = (vnow, target)
                self._place_head(target, now)
                self._last_out = now
        return out


def next_window(current_s: Optional[float]) -> Optional[float]:
    """Cycle order for a single key: none -> 5m -> 30m -> ... -> 24h -> none (live)."""
    order = list(WINDOWS.values())
    if current_s is None:
        return float(order[0])
    if current_s in order and order.index(current_s) + 1 < len(order):
        return float(order[order.index(current_s) + 1])
    return None


def window_label(sec: float) -> str:
    for name, s in WINDOWS.items():
        if s == sec:
            return name
    return f"{sec / 3600:.1f}h".replace(".0h", "h") if sec >= 3600 else f"{round(sec / 60)}m"


def clock_label(pb: "Playback", now: float, today: str) -> str:
    """Status-line text for the playback clock, e.g. `◷ Thu 14:07  -6h  +12`.
    `today` is the local date string (strftime %Y%j) so a day tick shows when the head is on another day."""
    import time as _t
    v = pb.virtual_now(now)
    lt = _t.localtime(v)
    stamp = _t.strftime("%H:%M", lt)
    if _t.strftime("%Y%j", lt) != today:
        stamp = _t.strftime("%a ", lt) + stamp
    window = "since you left" if pb.flagged_only else "-" + window_label(pb.window_s)
    extra = f"  +{pb.skipped}" if pb.skipped else ""
    return f"◷ {stamp}  {window}{extra}" + ("  paused" if pb.paused else "")
