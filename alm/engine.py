"""
Headless log-rain engine.

Owns the simulated log source, the lifecycle of each entry (spawn, catch,
release, dismiss, exit), and presence/away banking - independent of any
particular renderer. The terminal UI and the web UI are both thin clients
over this: they read state and call the same catch()/release()/dismiss()
methods, and they both hear about every change (from either side) via
subscribe().
"""
from __future__ import annotations

import asyncio
import random
from collections import deque
import time
from dataclasses import dataclass, field
from typing import Mapping, Optional, Union

from alm import lenses as L
from alm import prefs as P
from alm.burst import BurstDetector
from alm.entry import EMPTY, RECORD_ONLY, Entry, facts
from alm.feed import infer
from alm.history import History
from alm.playback import KINDS, WINDOWS, Playback, speed_ok

# --------------------------------------------------------------- mock data --

SOURCES = [
    "auth-svc", "network-daemon", "disk-monitor", "api-gateway", "sched-worker",
    "kernel", "backup-agent", "cache-node", "ingest-pipe", "session-mgr",
]
MESSAGES = {
    "info": [
        "connection established, handshake complete",
        "health check passed, latency 12ms",
        "cache warmed, 4821 keys loaded",
        "rotated credentials for service account",
        "scheduled job completed in 0.8s",
        "new peer joined cluster, rebalancing shards across 3 nodes to maintain even distribution",
    ],
    "debug": [
        "gc pause 3ms, heap at 61%",
        "poll returned empty, backing off 200ms",
        "cache miss on key user:5521, falling through to origin",
        "thread pool size adjusted to 12",
    ],
    "warn": [
        "retry 2/5 after timeout, backing off",
        "disk usage at 82%, approaching threshold",
        "response time degraded, p95 above 400ms",
        "certificate expires in 9 days, renewal not yet scheduled",
        "queue depth climbing, consumer lag now 3400 messages behind producer on partition 2",
    ],
    "error": [
        "connection refused by upstream, marking node unhealthy",
        "unhandled exception in request handler, returning 500",
        "write failed after 3 retries, entry dropped",
        "segmentation fault in worker process, restarting supervisor",
        "panic: index out of range [12] with length 8 - handler.go:44 -> dispatch.go:112 -> main.go:37",
    ],
}
LEVEL_WEIGHTS = [("info", 0.55), ("debug", 0.18), ("warn", 0.19), ("error", 0.08)]

WINDOW_W = 44             # capped "reading window" width entries reveal through, in characters
DISMISS_FADE_S = 0.6
FRESH_GLOW_S = 0.45
CAUGHT_TTL_S = 120.0        # a catch nobody has touched this long is released (it would otherwise freeze forever)
CATCHUP_MIN_S = 5.0       # a live pause shorter than this just resumes (warn/error replay); longer gets a catch-up replay
MAX_ACTIVE = 30            # safety cap on concurrently-alive entries
INFO_PER_SEC = 2.0         # ingest sampling: info/debug beyond this rate become ghosts; warn/error always pass
GHOST_PER_SEC = 4.0        # ghosts (shape without words, DESIGN 5.11): their own token bucket...
GHOST_BURST = 8.0
MAX_GHOSTS = 20            # ...and their own cap; ghosts never count toward MAX_ACTIVE
HIDDEN_EVERY_S = 1.0       # lens_hidden is broadcast at most this often
LINK_DOWN_S = 45.0         # a link with heartbeats and no line for this long is down (three missed heartbeats)
METER_WINDOW_S = 60.0      # meters: entries per source whose own time falls in the last minute
METERS_EVERY_S = 2.0       # the meters event, while anyone is listening
SEEN_WINDOW_S = 86400.0    # a source with an entry in this window has a channel strip, quiet or not

# Entry lifetime (duration) is the sole shared knob controlling traversal
# speed for every renderer (speed = (viewport + footprint) / duration, see
# DESIGN.md 4.2). A terminal column is a much coarser visual unit than a
# browser pixel, so a duration tuned only against message length left the
# terminal renderer feeling like it was jumping rather than gliding. Base and
# per-character values below are picked to keep a typical terminal width
# (~120-160 cols) in a comfortably readable range (roughly 12-18 cols/sec).
ENTRY_BASE_DURATION_S = 12.0
ENTRY_LENGTH_COEF_S = 0.03


def pick_level() -> str:
    r = random.random()
    acc = 0.0
    for lvl, w in LEVEL_WEIGHTS:
        acc += w
        if r <= acc:
            return lvl
    return "info"


def make_entry() -> tuple[str, str, str, str]:
    level = pick_level()
    message = random.choice(MESSAGES[level])
    source = random.choice(SOURCES)
    ts = time.strftime("%H:%M:%S")
    return level, source, message, ts


@dataclass
class Stream:
    id: int
    level: str
    source: str
    message: str
    ts: str
    spawn_time: float          # time.monotonic() at spawn (shifted on release to preserve elapsed)
    duration: float
    replay: bool = False
    caught: bool = False
    caught_elapsed: float = 0.0
    caught_by: Optional[str] = None      # which client caught it, so its disconnect can release it
    caught_at: float = 0.0
    dismiss_start: Optional[float] = None
    frozen_elapsed: float = 0.0
    held_elapsed: Optional[float] = None  # set while the timeline is paused: the stream stands still, its clock too
    kind: str = ""                        # a pattern feed's explanation signature (feed:<name>:<rule>), else empty
    ghost: bool = False                   # below the lens floor: drawn as shape only, never caught (DESIGN 5.11)
    traced: bool = False                  # carries the traced value (engine.trace)
    family: str = "app"                   # one of entry.FAMILIES (DESIGN 4.9)
    fields: Mapping = field(default_factory=lambda: EMPTY)   # the entry's structured facts (trace reads them)

    def elapsed(self, now: float) -> float:
        if self.caught:
            return self.caught_elapsed
        if self.dismiss_start is not None:
            return self.frozen_elapsed
        if self.held_elapsed is not None:
            return self.held_elapsed
        return now - self.spawn_time

    def reveal_offset(self, now: float) -> int:
        max_off = max(0, len(self.message) - WINDOW_W)
        if max_off <= 0:
            return 0
        frac = min(1.0, self.elapsed(now) / (self.duration * 0.94))
        return int(frac * max_off)

    def alpha(self, now: float) -> float:
        if self.dismiss_start is not None:
            t = (now - self.dismiss_start) / DISMISS_FADE_S
            return max(0.0, 1.0 - t)
        return 1.0

    def is_fresh(self, now: float) -> bool:
        return (now - self.spawn_time) < FRESH_GLOW_S and self.dismiss_start is None

    def to_dict(self, now: Optional[float] = None) -> dict:
        now = now if now is not None else time.monotonic()
        return {
            "id": self.id, "level": self.level, "source": self.source,
            "message": self.message, "ts": self.ts, "duration": self.duration,
            "replay": self.replay, "caught": self.caught, "family": self.family, "kind": self.kind,
            "ghost": self.ghost, "traced": self.traced, "fields": dict(self.fields),
            "elapsed": self.elapsed(now),
            "dismiss_elapsed": (self.frozen_elapsed if self.dismiss_start is not None else None),
        }


class RainEngine:
    """The single source of truth. Runs its own spawn/reap loops as asyncio
    tasks; any number of subscribers (terminal, web sockets) can watch it and
    steer it concurrently."""

    def __init__(self, mock: bool = True, history: Optional["History"] = None) -> None:
        self.mock = mock
        self.history = history
        self._last_prune = 0.0
        self.playback: Optional[Playback] = None
        self._playback_task: Optional[asyncio.Task] = None
        self._held = False                       # streams on screen are held (timeline paused, or live paused)
        self.live_paused = False                 # live view paused by the user: new entries bank like they do while away
        self._paused_wall = 0.0                  # wall time the live pause began: where the catch-up replay starts
        self._away_since: Optional[float] = None
        self.burst = BurstDetector()
        self.catalogue: dict[str, list] = {}   # collector link -> the feeds it runs (sync.CollectorWatch)
        self.local_bursts = True       # False when a collector on the watched host raises the alerts
        self._tokens = INFO_PER_SEC     # token bucket for info/debug ingest
        self._tokens_at = time.monotonic()
        self._ghost_tokens = GHOST_BURST
        self._ghost_at = time.monotonic()
        self.solo: frozenset = frozenset()                    # keys; while not empty, everything else is a ghost
        self.trace: Optional[tuple[str, str]] = None          # (field, value): streams carrying it always show
        self.hidden_count = 0                                 # warn/error the active lens muted, since it was chosen
        self.cue: Optional[dict] = None                       # {"in": t0, "out": t1 | "now"}: a range ready to play
        self.links: dict[str, dict] = {}                      # label -> {state, last, version, heartbeat}
        self._meter: dict[str, deque] = {}                    # source -> entry epochs in the last minute
        self._meter_family: dict[str, str] = {}
        self._seen: dict[str, float] = {}                     # source -> its latest entry time (last 24 h)
        if history is not None:
            for source, family, t in history.sources_since(time.time() - SEEN_WINDOW_S):
                if source not in L.ALWAYS:
                    self._seen[source], self._meter_family[source] = t, family
        import socket
        self.screen = socket.gethostname()                    # shown on the LINK bank; never leaves the screen
        self._meters_at = 0.0
        self._hidden_sent = (0, -1e9)                         # (count, when) last broadcast
        self.streams: list[Stream] = []
        self.next_id = 0
        self.present = True
        self.flagged: list[tuple[str, Entry]] = []   # banked warn/error: (time label, entry), replayed on return
        self._subscribers: list[asyncio.Queue] = []
        self.prefs: dict = P.load(history.prefs() if history else {})   # the screen's preferences (alm/prefs.py)
        self.lens: L.Lens = self._active_lens()
        self._spawn_task: Optional[asyncio.Task] = None
        self._reap_task: Optional[asyncio.Task] = None

    # -- pub/sub ---------------------------------------------------------
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    def _broadcast(self, event: dict) -> None:
        for q in list(self._subscribers):
            q.put_nowait(event)

    # -- lifecycle ---------------------------------------------------------
    @property
    def started(self) -> bool:
        return self._spawn_task is not None

    async def start(self) -> None:
        if self.started:
            return
        self._spawn_task = asyncio.create_task(self._spawn_loop() if self.mock else asyncio.sleep(float("inf")))
        self._reap_task = asyncio.create_task(self._reap_loop())

    def stop(self) -> None:
        if self.history:
            self.history.flush()
        if self._spawn_task:
            self._spawn_task.cancel()
        if self._reap_task:
            self._reap_task.cancel()

    async def _spawn_loop(self) -> None:
        while True:
            if self.live_paused:
                delay = 0.5
            elif self.present:
                level, source, message, ts = make_entry()
                e = infer(level, source, message, None)
                v = L.verdict(e, self.lens, self.solo, self.trace)
                if v == "ghost":
                    self._ghost(e, ts)
                elif v == "show" and self.readable() < MAX_ACTIVE:
                    self._add_stream(level, source, message, ts, family=e.family, fields=e.fields)
                delay = random.uniform(0.45, 1.3)
            else:
                level, source, message, ts = make_entry()
                if level in ("warn", "error"):
                    self.flagged.append((ts, infer(level, source, message, None)))
                    self._broadcast({"type": "flagged_count", "count": len(self.flagged)})
                delay = random.uniform(0.9, 2.2)
            await asyncio.sleep(delay)

    async def _reap_loop(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            self._reap(time.monotonic())

    def readable(self) -> int:
        """Streams that count toward MAX_ACTIVE: everything alive except ghosts."""
        return sum(1 for s in self.streams if not s.ghost)

    def _reap(self, now: float) -> None:
        self._send_hidden(now)
        self._check_links()
        if self._subscribers and now - self._meters_at >= METERS_EVERY_S:
            self._meters_at = now
            self._broadcast({"type": "meters", "sources": self.meters(), "links": self.links_state()})
        if self.history:
            self.history.flush()
            wall = time.time()
            if wall - self._last_prune > 3600:
                self._last_prune = wall
                self.history.prune(wall)
        keep = []
        for s in list(self.streams):
            if s.caught and now - s.caught_at > CAUGHT_TTL_S:
                self.release(s.id)               # nobody is reading it any more
            if s.caught:
                keep.append(s)
            elif s.dismiss_start is not None:
                if s.alpha(now) > 0.0:
                    keep.append(s)
                else:
                    self._broadcast({"type": "exit", "id": s.id})
            elif s.elapsed(now) < s.duration:
                keep.append(s)
            else:
                self._broadcast({"type": "exit", "id": s.id})
        self.streams = keep

    def _add_stream(self, level: str, source: str, message: str, ts: str, replay: bool = False,
                    kind: str = "", family: str = "app", fields: Mapping = EMPTY, ghost: bool = False) -> Stream:
        self.next_id += 1
        duration = (ENTRY_BASE_DURATION_S + min(len(message), 110) * ENTRY_LENGTH_COEF_S) * (1.15 if replay else 1.0)
        s = Stream(
            id=self.next_id, level=level, source=source, message=message, ts=ts,
            spawn_time=time.monotonic(), duration=duration, replay=replay, kind=kind, family=family or "app",
            fields=fields, ghost=ghost, traced=not ghost and L.traced(fields, self.trace),
        )
        if self._held:
            s.held_elapsed = 0.0
        self.streams.append(s)
        self._broadcast({
            "type": "spawn", "id": s.id, "level": s.level, "source": s.source,
            "message": s.message, "ts": s.ts, "duration": s.duration, "replay": s.replay,
            "family": s.family, "kind": s.kind, "ghost": s.ghost, "traced": s.traced, "fields": dict(s.fields),
        })
        return s

    @staticmethod
    def fmt_ts(epoch: float, today_only: bool = True) -> str:
        t = time.localtime(epoch)
        if not today_only and time.strftime("%Y%j", t) != time.strftime("%Y%j", time.localtime(time.time())):
            return time.strftime("%a %H:%M:%S", t)
        return time.strftime("%H:%M:%S", t)

    def _epoch_and_label(self, ts: Union[str, float, None]) -> tuple[float, str]:
        """Sources give a real epoch (float), a display string, or nothing; history needs an epoch."""
        if isinstance(ts, (int, float)):
            return float(ts), self.fmt_ts(float(ts))
        wall = time.time()
        return wall, ts or self.fmt_ts(wall)

    def record(self, level: str, source: str, message: str, ts: Union[str, float, None] = None,
               quiet: bool = False) -> None:
        """History only, from parts (ALM's own entries and tests). Feeds go through `record_entry`."""
        self.record_entry(infer(level, source, message, ts, quiet=quiet))

    def record_entry(self, e: Entry) -> None:
        """History only: no display, no burst detection. Used for sync. `quiet` marks a folded Caddy asset;
        the engine does not need it (sinks that store it, like the collector, do)."""
        self._count(e)
        if self.history:
            self.history.add(self._epoch_and_label(e.t)[0], e.level, e.source, e.message, e.feed, e.fields,
                             e.family, e.kind)

    DESK_KINDS = {"opened": "info", "input": "warn", "dismissed": "warn"}

    def desk(self, kind: str, detail: str) -> None:
        """Someone interacted with the screensaver. Recorded to history only, so it shows up in timeline
        playback but never as a live drop (no display, no burst detection, no TUI)."""
        level = self.DESK_KINDS.get(kind)
        if level is None or not isinstance(detail, str) or not detail.strip():
            return
        text = " ".join(detail.split())[:200]
        self.record_entry(Entry(level, "desk", text, None, feed="desk", family="app", kind="desk:" + kind,
                                fields=facts(how=text)))

    def ingest(self, level: str, source: str, message: str, ts: Union[str, float, None] = None) -> Optional[Stream]:
        """An entry from parts: ALM's own messages (source `alm`), the demo and tests. Feeds go through
        `ingest_entry`."""
        return self.ingest_entry(infer(level, source, message, ts))

    def ingest_entry(self, e: Entry) -> Optional[Stream]:
        """Real-data entry point; same gating as the mock spawner (ARCHITECTURE 4)."""
        if e.kind in RECORD_ONLY:                              # alm:back, alm:gap: landmarks for the tape only
            self.record_entry(e)
            return None
        level, source, message = e.level, e.source, e.message
        epoch, ts = self._epoch_and_label(e.t)
        self._count(e, epoch)
        if self.history:
            self.history.add(epoch, level, source, message, e.feed, e.fields, e.family, e.kind)   # before any gating
        alert = (self.burst.observe(time.monotonic(), e)   # before sampling can drop evidence
                 if self.local_bursts else None)
        if alert:
            self.ingest_entry(alert)
        v = L.verdict(e, self.lens, self.solo, self.trace)      # the lens: the record above is already complete
        if v == "hide":
            if level in ("warn", "error"):
                self.hidden_count += 1
                self._send_hidden(time.monotonic())
            return None
        if v == "ghost":
            return self._ghost(e, ts)
        if level not in ("warn", "error") and source not in L.ALWAYS and not L.traced(e.fields, self.trace):
            # the info rate limit; ALM's own entries cannot be ghosted, and a traced entry was asked for
            now = time.monotonic()
            self._tokens = min(INFO_PER_SEC * 2, self._tokens + (now - self._tokens_at) * INFO_PER_SEC)
            self._tokens_at = now
            if self._tokens < 1.0:
                return self._ghost(e, ts)                      # over the rate: still visible as shape
            self._tokens -= 1.0
        if not self.present or self.playback is not None or self.live_paused:
            if level in ("warn", "error"):                     # bank: away, paused, or a timeline is playing ("N live since")
                self.flagged.append((ts, e))
                self._broadcast({"type": "flagged_count", "count": len(self.flagged), "reason": self._flag_reason()})
            return None
        if self.readable() >= MAX_ACTIVE:
            return None
        return self._add_stream(level, source, message, ts, kind=e.kind, family=e.family, fields=e.fields)

    def _ghost(self, e: Entry, ts: str) -> Optional[Stream]:
        """The ghost path: shape without words. Nothing new appears on a held or replaying glass; ghosts have
        their own token bucket and cap, never bank, and are never counted as hidden."""
        if not self.present or self.playback is not None or self.live_paused:
            return None
        now = time.monotonic()
        self._ghost_tokens = min(GHOST_BURST, self._ghost_tokens + (now - self._ghost_at) * GHOST_PER_SEC)
        self._ghost_at = now
        if self._ghost_tokens < 1.0:
            return None
        if sum(1 for s in self.streams if s.ghost) >= MAX_GHOSTS:
            return None
        self._ghost_tokens -= 1.0
        return self._add_stream(e.level, e.source, e.message, ts, kind=e.kind, family=e.family, fields=e.fields,
                                ghost=True)

    def _send_hidden(self, now: float) -> None:
        """lens_hidden at most once a second; the reap loop sends the last change if it was held back."""
        count, at = self._hidden_sent
        if self.hidden_count != count and now - at >= HIDDEN_EVERY_S:
            self._hidden_sent = (self.hidden_count, now)
            self._broadcast({"type": "lens_hidden", "count": self.hidden_count})

    def _flag_reason(self) -> str:
        if self.playback is not None and self.present:
            return "playback"
        return "paused" if self.live_paused and self.present else "away"

    def pause_live(self) -> bool:
        """Hold the live view: streams on screen stand still, new warn/error entries bank, the rest is only recorded."""
        if self.live_paused or self.playback is not None or not self.present:
            return False
        self.live_paused = True
        self._paused_wall = time.time()
        self._hold_streams(time.monotonic())
        self._broadcast({"type": "live_pause", "paused": True})
        return True

    def resume_live(self, replay: bool = True) -> None:
        if not self.live_paused:
            return
        self.live_paused = False
        self._unhold_streams(time.monotonic())
        self._broadcast({"type": "live_pause", "paused": False})
        if replay and not self._start_catchup() and self.flagged:
            self.replay_flagged()                              # too short to be worth a replay: just what warned

    def _start_catchup(self) -> bool:
        """Resume after a live pause: replay everything that arrived meanwhile as a short timeline ending at now."""
        wall = time.time()
        if self.history is None or self.playback is not None or wall - self._paused_wall < CATCHUP_MIN_S:
            return False
        rows = self.history.rows(self._paused_wall, wall)
        self.flagged.clear()                                   # they are in the replay; do not show them twice
        self._broadcast({"type": "flagged_count", "count": 0})
        pb = Playback(rows, self._paused_wall, wall, time.monotonic(), **self._lens_args())
        pb.kind = "catchup"
        self._begin_playback(pb)
        return True

    def replay_flagged(self) -> None:
        queue = self.flagged[:]
        self.flagged.clear()
        self._broadcast({"type": "flagged_count", "count": 0})

        async def run() -> None:
            for ts, e in queue:
                if self.readable() < MAX_ACTIVE:
                    self._add_stream(e.level, e.source, e.message, ts, replay=True, kind=e.kind, family=e.family,
                                     fields=e.fields)
                await asyncio.sleep(0.55)

        asyncio.create_task(run())

    # -- actions, symmetric regardless of which client calls them ----------
    def find(self, stream_id: int) -> Optional[Stream]:
        return next((s for s in self.streams if s.id == stream_id), None)

    def explain(self, s: Stream) -> dict:
        """What this entry is and why it is there (explain.py); `found` is False until someone has written it."""
        from alm.explain import lookup, lookup_kind
        return (lookup_kind(s.kind) if s.kind else None) or lookup(self.history, s.source, s.message)

    def catch(self, stream_id: int, owner: Optional[str] = None) -> Optional[Stream]:
        s = self.find(stream_id)
        if not s or s.ghost:
            return None                  # a ghost has no words to read (DESIGN 5.11)
        if s.caught:
            return s
        for other in self.streams:    # one caught at a time (DESIGN.md 5.1)
            if other.caught:
                self.release(other.id)
        now = time.monotonic()
        s.caught_elapsed = s.elapsed(now)
        s.caught = True
        s.caught_by, s.caught_at = owner, now
        self._broadcast({"type": "catch", "id": s.id, "elapsed": s.caught_elapsed})
        return s

    def release(self, stream_id: int) -> None:
        s = self.find(stream_id)
        if not s or not s.caught:
            return
        now = time.monotonic()
        s.spawn_time = now - s.caught_elapsed
        s.caught = False
        if self._held:
            s.held_elapsed = s.caught_elapsed       # released while the timeline is paused: stay put until it resumes
        self._broadcast({"type": "release", "id": s.id, "elapsed": s.caught_elapsed})

    def release_owner(self, owner: str) -> None:
        """A client went away: let go of whatever it had caught."""
        for s in list(self.streams):
            if s.caught and s.caught_by == owner:
                self.release(s.id)

    def dismiss(self, stream_id: int) -> None:
        s = self.find(stream_id)
        if not s:
            return
        now = time.monotonic()
        s.frozen_elapsed = s.caught_elapsed if s.caught else s.elapsed(now)
        s.dismiss_start = now
        s.caught = False
        self._broadcast({"type": "dismiss", "id": s.id, "elapsed": s.frozen_elapsed})

    def toggle_presence(self) -> bool:
        self.resume_live(replay=False)
        self.present = not self.present
        self._broadcast({"type": "presence", "present": self.present})
        wall = time.time()
        if not self.present:
            self._away_since = wall
        else:
            left, self._away_since = self._away_since, None
            if self.history and left is not None:
                # one mechanism, two entry points (DESIGN 5.6): away-return is "warn/error since I left"
                self.flagged.clear()
                self._broadcast({"type": "flagged_count", "count": 0})
                self.start_playback(min(max(wall - left, 60.0), 86400.0), flagged_only=True)
            elif self.flagged:
                self.replay_flagged()
        return self.present

    # -- timeline playback (DESIGN 5.6) ------------------------------------
    def _playback_event(self, state: str) -> dict:
        pb = self.playback
        assert pb is not None
        return {"type": "playback", "state": state, "window_s": pb.window_s, "v_start": pb.v_start,
                "v_end": pb.v_end, "rate": pb.rate, "virtual_now": pb.virtual_now(time.monotonic()),
                "paused": pb.paused, "skipped": pb.skipped, "flagged_only": pb.flagged_only, "kind": pb.kind,
                "from": pb.v_start, "to": pb.v_end, "speed": pb.speed}

    MIN_RANGE_S = 10.0

    def start_playback(self, window_s: float, flagged_only: bool = False, trace: bool = False, speed: str = "1") -> bool:
        """The last `window_s`, ending now: a window key (kind "window"), the away return ("away", warn and error
        only) or a trace replay ("trace"). A thin wrapper over `play_range`."""
        if window_s <= 0:
            return False
        wall = time.time()
        kind = "trace" if trace else "away" if flagged_only else "window"
        return self.play_range(wall - window_s, wall, speed=speed, kind=kind, trace=trace, flagged_only=flagged_only)

    def play_range(self, t0: float, t1: float, *, speed: str = "1", kind: str = "range", trace: bool = False,
                   flagged_only: bool = False) -> bool:
        """Play any stretch of the record (docs/spec/P8-tape.md 2.1). A cue or a landmark is clamped to the record
        (it starts no earlier than a minute before the oldest entry) and to now; window keys keep their length.
        `speed` is half, 1, 2 or real (1:1, ranges of 30 minutes or less). `trace` keeps only rows carrying the
        traced value; that query reads JSON in every row of the range: instant over a day of a small store,
        seconds over a full 5M-row one, acceptable for an explicit action."""
        if self.history is None or (trace and self.trace is None) or not isinstance(speed, str) or kind not in KINDS:
            return False
        try:
            t0, t1 = float(t0), float(t1)
        except (TypeError, ValueError):
            return False
        wall = time.time()
        t1 = min(t1, wall)
        if kind in ("range", "landmark"):
            oldest = self.history.oldest()
            if oldest is not None:
                t0 = max(t0, oldest - 60)
        if t1 - t0 < self.MIN_RANGE_S or not speed_ok(speed, t1 - t0):
            return False
        self.resume_live(replay=False)         # a timeline takes over; what banked stays banked until it ends
        if self.playback is not None:
            self.stop_playback(replay_live=False)
        query = {"levels": ("warn", "error") if flagged_only else None, "trace": self.trace if trace else None}
        rows = self.history.rows(t0, t1, **query)
        pb = Playback(rows, t0, t1, time.monotonic(), flagged_only=flagged_only, speed=speed, **self._lens_args())
        pb.kind = kind
        if trace:
            pb.trace_query = self.trace                        # the playback stays on this value if the trace ends
        self._begin_playback(pb)
        return True

    def _begin_playback(self, pb: Playback) -> None:
        self.playback = pb
        self._broadcast(self._playback_event("start"))
        if self._playback_task is None or self._playback_task.done():
            try:
                self._playback_task = asyncio.get_running_loop().create_task(self._playback_loop())
            except RuntimeError:                               # no loop (unit tests drive _playback_tick by hand)
                self._playback_task = None

    def _hold_streams(self, now: float) -> None:
        self._held = True
        for s in self.streams:
            if not s.caught and s.dismiss_start is None and s.held_elapsed is None:
                s.held_elapsed = s.elapsed(now)

    def _unhold_streams(self, now: float) -> None:
        self._held = False
        for s in self.streams:
            if s.held_elapsed is not None:
                s.spawn_time, s.held_elapsed = now - s.held_elapsed, None

    def pause_playback(self) -> None:
        if self.playback and not self.playback.paused:
            self.playback.pause(time.monotonic())
            self._hold_streams(time.monotonic())
            self._broadcast(self._playback_event("pause"))

    def resume_playback(self) -> None:
        if self.playback and self.playback.paused:
            self.playback.resume(time.monotonic())
            self._unhold_streams(time.monotonic())
            self._broadcast(self._playback_event("resume"))

    def stop_playback(self, replay_live: bool = True, state: str = "stop") -> None:
        if self.playback is None:
            return
        evt = self._playback_event(state)
        self.playback = None
        self._unhold_streams(time.monotonic())
        self._broadcast(evt)
        if replay_live and self.flagged:
            self.replay_flagged()                              # warn/error that arrived while the timeline played

    def _playback_tick(self) -> None:
        pb = self.playback
        if pb is None:
            return
        now = time.monotonic()
        pb.skip_quiet = bool(self.prefs.get("skip_quiet", True))
        for r in pb.step(now):
            if self.readable() >= MAX_ACTIVE:
                pb.note_dropped(r)
                continue
            self._add_stream(r.level, r.source, r.message, self.fmt_ts(r.t, today_only=False), replay=True,
                             kind=r.kind, family=r.family, fields=r.fields)
        if pb.last_skip is not None:                           # a fast-forward: re-anchor every clock, say how far
            a, b = pb.last_skip
            pb.last_skip = None
            self._broadcast({**self._playback_event("skip"), "skip_from": a, "skip_to": b})
        if pb.done:
            self.stop_playback(state="end")

    async def _playback_loop(self) -> None:
        last_stats = 0.0
        while self.playback is not None:
            await asyncio.sleep(0.25)
            self._playback_tick()
            pb = self.playback
            now = time.monotonic()
            if pb is not None and now - last_stats >= 1.0:
                last_stats = now
                self._broadcast({"type": "playback_stats", "skipped": pb.skipped, "shown": pb.shown,
                                 "skipped_by": pb.top_skipped()})

    FILTER_ALIAS = {"all": "L1", "info": "L1", "debug": "L1", "warn": "L2", "error": "L4"}

    def set_filter(self, level) -> bool:
        """The old header chips' action, kept for old clients and scripts: a lens alias (P3 section 9, P4)."""
        code = self.FILTER_ALIAS.get(level) if isinstance(level, str) else None
        return self.set_lens(code) if code else False

    # -- preferences (alm/prefs.py) ------------------------------------------
    def set_pref(self, key: str, value) -> bool:
        """Validate against the table, store, broadcast the whole map. Invalid input is refused silently.
        `lens` is the same as set_lens; a `lenses` change that drops the active lens falls back to L1."""
        if key == "lens":
            return self.set_lens(value)
        try:
            value = P.normalize(key, value, self.prefs)
        except (ValueError, TypeError):
            return False
        self._store_pref(key, value)
        if key == "lenses":
            if not any(d["code"] == self.prefs["lens"] for d in value):
                return self.set_lens("L1")
            self._lens_changed(switched=False)
        self._broadcast({"type": "prefs", "prefs": dict(self.prefs)})
        return True

    def _store_pref(self, key: str, value) -> None:
        import json
        self.prefs[key] = value
        if self.history:
            self.history.put_pref(key, json.dumps(value, separators=(",", ":")))
        if key in ("lens", "lenses"):
            self.lens = self._active_lens()

    def _active_lens(self) -> L.Lens:
        code = self.prefs.get("lens")
        for d in self.prefs.get("lenses", ()):
            if d.get("code") == code:
                return L.from_json(d)
        return L.SHIPPED["L1"]

    # -- lenses (alm/lenses.py, DESIGN 5.11) ---------------------------------
    def set_lens(self, code) -> bool:
        """Activate a lens: clears solo, resets hidden_count, applies to the glass, replans a playback."""
        if not any(d["code"] == code for d in self.prefs["lenses"]):
            return False
        self._store_pref("lens", code)
        self._lens_changed(switched=True)
        self._broadcast({"type": "prefs", "prefs": dict(self.prefs)})
        return True

    def _edit_lens(self, change) -> bool:
        """Apply `change(floors: dict, mute: set)` to the active lens. A built-in is copied first to the next
        free user code, named `<NAME>*`, and the copy activated, so built-ins never drift. Edits keep solo and
        the hidden count (the same lens, adjusted)."""
        cur = self.lens
        floors, mute = dict(cur.floors), set(cur.mute)
        if change(floors, mute) is False:
            return False
        code, name = cur.code, cur.name
        if cur.builtin:
            code = L.free_code(L.from_json(d) for d in self.prefs["lenses"])
            if code is None:
                return False                                   # L5-L9 all taken
            name = cur.name[:L.MAX_NAME - 1] + "*"
        return self._put_lens(code, name, floors, mute)

    def _put_lens(self, code: str, name: str, floors: dict, mute) -> bool:
        lenses = [d for d in self.prefs["lenses"] if d["code"] != code]
        lenses.append({"code": code, "name": name, "floors": floors, "mute": sorted(mute)})
        try:
            value = P.normalize("lenses", lenses, self.prefs)
        except (ValueError, TypeError):
            return False
        self._store_pref("lenses", value)
        self._store_pref("lens", code)
        self._lens_changed(switched=False)
        self._broadcast({"type": "prefs", "prefs": dict(self.prefs)})
        return True

    def set_floor(self, key, floor) -> bool:
        """One key's floor on the active lens; `floor` None removes a source or family override."""
        if L.key_problem(key) or (floor is not None and floor not in L.FLOORS):
            return False

        def change(floors, mute):
            if floor is None:
                if key not in floors:
                    return False
                del floors[key]
            else:
                floors[key] = floor
        return self._edit_lens(change)

    def set_mute(self, key, on) -> bool:
        if key == "*" or L.key_problem(key) or not isinstance(on, bool):
            return False

        def change(floors, mute):
            if (key in mute) == on:
                return False
            (mute.add if on else mute.discard)(key)
        return self._edit_lens(change)

    def set_solo(self, key, on) -> bool:
        if key == "*" or L.key_problem(key) or not isinstance(on, bool):
            return False
        solo = self.solo | {key} if on else self.solo - {key}
        if solo == self.solo:
            return False
        self.solo = frozenset(solo)
        self._lens_changed(switched=False)
        return True

    def solo_clear(self) -> bool:
        if not self.solo:
            return False
        self.solo = frozenset()
        self._lens_changed(switched=False)
        return True

    def lens_save(self, code, name) -> bool:
        """Save the active floors and mutes under a user code (L5-L9) and activate it."""
        if code not in L.CODES or code in L.SHIPPED or not isinstance(name, str):
            return False
        return self._put_lens(code, name.strip(), dict(self.lens.floors), self.lens.mute)

    def lens_delete(self, code) -> bool:
        if code in L.SHIPPED or not any(d["code"] == code for d in self.prefs["lenses"]):
            return False
        self._store_pref("lenses", [d for d in self.prefs["lenses"] if d["code"] != code])
        if self.prefs["lens"] == code:
            return self.set_lens("L1")
        self._broadcast({"type": "prefs", "prefs": dict(self.prefs)})
        return True

    def lens_restore(self, code) -> bool:
        """Put a built-in back to its shipped definition (one kept from an older release, DESIGN 5.11)."""
        if code not in L.SHIPPED:
            return False
        self._store_pref("lenses", [L.SHIPPED[code].to_json() if d["code"] == code else d for d in self.prefs["lenses"]])
        if self.prefs["lens"] == code:
            self._lens_changed(switched=False)
        self._broadcast({"type": "prefs", "prefs": dict(self.prefs)})
        return True

    def _lens_changed(self, switched: bool) -> None:
        """After any change to what the lens decides: (on a switch) clear solo and the hidden count, tell every
        client, act on the glass, and replan a running playback from its head."""
        self.lens = self._active_lens()
        if switched:
            self.solo = frozenset()
            self.hidden_count = 0
            self._hidden_sent = (0, -1e9)                   # the lens event carries the 0
        self._broadcast({"type": "lens", **self.lens_state()})
        self._apply_to_glass()
        self._replan()

    def _apply_to_glass(self) -> None:
        """A lens, solo or trace change acts on what is already on the glass (DESIGN 5.11): newly ghosted streams
        turn to ghosts, ghosts that now pass become readable, newly muted streams take the dismiss fade, trace
        marks follow. A caught stream is never touched: someone is reading it."""
        now = time.monotonic()
        out: dict[str, list[int]] = {"ghost": [], "unghost": [], "dismiss": [], "traced": [], "untraced": []}
        for s in self.streams:
            if s.caught or s.dismiss_start is not None:
                continue
            v = L.verdict(s, self.lens, self.solo, self.trace)
            if v == "hide":
                s.frozen_elapsed = s.elapsed(now)
                s.dismiss_start = now
                out["dismiss"].append(s.id)
                continue
            ghost = v == "ghost"
            if ghost != s.ghost:
                s.ghost = ghost
                out["ghost" if ghost else "unghost"].append(s.id)
            traced = not ghost and L.traced(s.fields, self.trace)
            if traced != s.traced:
                s.traced = traced
                out["traced" if traced else "untraced"].append(s.id)
        if any(out.values()):
            self._broadcast({"type": "lens_applied", **out})

    # -- trace (follow one value across every source) --------------------------
    def set_trace(self, field, value) -> bool:
        """Follow `value` of `field` (ip, user, path): matching entries always show, marked; the rest is as the
        lens says. In practice the value comes from a caught entry's fields; the engine does not require it."""
        from alm.history import TRACE_FIELDS
        if field not in TRACE_FIELDS or not isinstance(value, str) or not 1 <= len(value) <= 200:
            return False
        if self.trace == (field, value):
            return False
        self.trace = (field, value)
        self._trace_changed()
        return True

    def trace_clear(self) -> bool:
        if self.trace is None:
            return False
        self.trace = None
        self._trace_changed()
        return True

    def _trace_state(self) -> dict:
        return {"field": self.trace[0], "value": self.trace[1]} if self.trace else {"field": None}

    def _trace_changed(self) -> None:
        self._broadcast({"type": "trace", **self._trace_state()})
        self._apply_to_glass()
        self._replan()

    def _lens_args(self) -> dict:
        return {"lens": self.lens, "solo": self.solo, "trace": self.trace}

    # -- the cue (docs/spec/P8-tape.md 2.4): a range marked IN and OUT, shared by every client --------------
    def set_cue(self, t_in, t_out) -> bool:
        """Inside the record, IN before OUT, OUT no later than now; OUT "now" (or at now) tracks now."""
        num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
        wall = time.time()
        if not num(t_in) or not (num(t_out) or t_out == "now"):
            return False
        out = wall if t_out == "now" else float(t_out)
        oldest = self.history.oldest() if self.history else None
        if out > wall + 1 or t_in >= out or (oldest is not None and t_in < oldest - 60):
            return False
        self.cue = {"in": float(t_in), "out": "now" if t_out == "now" or out >= wall - 1 else out}
        self._broadcast({"type": "cue", **self.cue})
        return True

    def cue_clear(self) -> bool:
        if self.cue is None:
            return False
        self.cue = None
        self._broadcast({"type": "cue", "in": None})
        return True

    def tape(self, t0, t1, slices, trace: bool = False) -> Optional[dict]:
        """The tape for the page (docs/spec/P8-tape.md 3.2), with the active lens's mutes and, with `trace`, the
        traced value's own density; None without a history. Blocking (SQL): alm/web.py runs it in a worker thread."""
        num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
        if self.history is None or not (num(t0) and num(t1) and num(slices)) or t1 <= t0:
            return None
        return self.history.tape(float(t0), float(t1), int(slices), mute=self.lens.mute,
                                 trace=self.trace if trace else None)

    def tape_marks(self, trace: bool = False) -> Optional[dict]:
        """Every mark in the record for the tape's reel (docs/spec/P8d-marks.md 4.1); with `trace`, also the traced
        value's first and last appearance. None without a history. Blocking (SQL), like `tape`."""
        if self.history is None:
            return None
        down = [label for label, link in list(self.links.items()) if link["state"] != "ok"]
        return self.history.marks(mute=self.lens.mute, trace=self.trace if trace else None, down=down)

    def landmark_play(self, t, span) -> bool:
        """Play the stretch around a landmark: [t - span/2, t + span/2], kind "landmark"."""
        num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
        if not num(t) or not num(span) or span <= 0:
            return False
        return self.play_range(t - span / 2, t + span / 2, kind="landmark")

    def _rows_for(self, pb: Playback, t0: float) -> list:
        return self.history.rows(t0, pb.v_end, levels=("warn", "error") if pb.flagged_only else None,
                                 trace=getattr(pb, "trace_query", None))

    def seek_playback(self, v) -> bool:
        """Move the playing head to v inside the range (docs/spec/P8-tape.md 2.2); event playback{state: seek}."""
        pb = self.playback
        if pb is None or self.history is None or not isinstance(v, (int, float)) or isinstance(v, bool):
            return False
        if not pb.v_start <= v <= pb.v_end:
            return False
        pb.seek(self._rows_for(pb, min(v, pb.virtual_now(time.monotonic()))), float(v), time.monotonic(),
                **self._lens_args())
        self._broadcast(self._playback_event("seek"))
        return True

    def set_playback_speed(self, speed) -> bool:
        """half, 1, 2 or real (ranges of 30 minutes or less); event playback{state: speed}."""
        pb = self.playback
        if pb is None or self.history is None or not isinstance(speed, str):
            return False
        now = time.monotonic()
        if not pb.set_speed(speed, self._rows_for(pb, pb.virtual_now(now)), now, **self._lens_args()):
            return False
        self._broadcast(self._playback_event("speed"))
        return True

    def _replan(self) -> None:
        """The lens, solo or trace changed during a playback: rebuild the rest of its plan from the playback
        head, from rows re-read from history (the clock does not jump, nothing shown repeats, pause holds)."""
        pb = self.playback
        if pb is None or self.history is None:
            return
        now = time.monotonic()
        rows = self.history.rows(pb.virtual_now(now), pb.v_end,
                                 levels=("warn", "error") if pb.flagged_only else None,
                                 trace=getattr(pb, "trace_query", None))
        pb.replan(rows, now, **self._lens_args())
        self._broadcast(self._playback_event("replan"))

    # -- links and meters (what the module's LINK bank and channel strips show) ----------------------
    def link_open(self, label: str, heartbeat: bool = False) -> None:
        """A transport starts following `label` (a collector host, or `local`). Retrying until its first line."""
        if label not in self.links:
            self.links[label] = {"state": "retrying", "last": None, "version": None, "heartbeat": heartbeat}
            self._broadcast_links()

    def link_seen(self, label: str) -> None:
        """A line (entry or heartbeat) arrived on `label`."""
        link = self.links.setdefault(label, {"state": "retrying", "last": None, "version": None, "heartbeat": False})
        link["last"] = time.time()
        if link["state"] != "ok":
            link["state"] = "ok"
            self._broadcast_links()

    def link_lost(self, label: str) -> None:
        link = self.links.setdefault(label, {"state": "ok", "last": None, "version": None, "heartbeat": False})
        if link["state"] != "retrying":
            link["state"] = "retrying"
            self._broadcast_links()

    def link_version(self, label: str, version) -> None:
        link = self.links.get(label)
        if link is not None and link["version"] != version:
            link["version"] = version
            self._broadcast_links()

    def _check_links(self) -> None:
        wall = time.time()
        for link in self.links.values():
            if (link["heartbeat"] and link["state"] == "ok" and link["last"] is not None
                    and wall - link["last"] > LINK_DOWN_S):
                link["state"] = "down"
                self._broadcast_links()

    def links_state(self) -> dict:
        return {k: {"state": v["state"], "last": v["last"], "version": v["version"]} for k, v in self.links.items()}

    def _broadcast_links(self) -> None:
        self._broadcast({"type": "links", "links": self.links_state()})

    def _count(self, e: Entry, epoch: Optional[float] = None) -> None:
        """Meters count by the entry's own time, so a sync of old entries does not look like a flood."""
        if epoch is None:
            epoch = self._epoch_and_label(e.t)[0]
        wall = time.time()
        if e.source in L.ALWAYS or epoch < wall - SEEN_WINDOW_S:
            return
        self._meter_family[e.source] = e.family or "app"
        self._seen[e.source] = max(epoch, self._seen.get(e.source, 0.0))
        if epoch >= wall - METER_WINDOW_S:
            self._meter.setdefault(e.source, deque()).append(epoch)

    def meters(self) -> list[dict]:
        """[{source, family, rate}] for every source seen in the last 24 h, rate the entries per minute over the
        last minute (0 when quiet), busiest first."""
        wall = time.time()
        cut = wall - METER_WINDOW_S
        for source, q in list(self._meter.items()):
            while q and q[0] < cut:
                q.popleft()
            if not q:
                del self._meter[source]
        for source, t in list(self._seen.items()):
            if t < wall - SEEN_WINDOW_S:
                del self._seen[source]
        out = [{"source": s, "family": self._meter_family.get(s, "app"),
                "rate": round(len(self._meter.get(s, ())) * 60.0 / METER_WINDOW_S, 1)} for s in self._seen]
        return sorted(out, key=lambda m: (-m["rate"], m["source"]))

    def lens_state(self) -> dict:
        """The whole active lens state, as in the `lens` event and the snapshot."""
        j = self.lens.to_json()
        return {"code": j["code"], "name": j["name"], "floors": j["floors"], "mute": j["mute"],
                "builtin": j["builtin"], "solo": sorted(self.solo), "hidden": self.hidden_count}

    def snapshot(self) -> dict:
        now = time.monotonic()
        return {
            "type": "snapshot",
            "present": self.present,
            "flagged_count": len(self.flagged),
            "flagged_reason": self._flag_reason(),
            "live_paused": self.live_paused,
            "playback": self._playback_event("snapshot") if self.playback is not None else None,
            "streams": [s.to_dict(now) for s in self.streams],
            "feeds": self.catalogue,
            "prefs": dict(self.prefs),
            "lens": self.lens_state(),
            "trace": self._trace_state(),
            "links": self.links_state(),
            "meters": self.meters(),
            "screen": self.screen,
            "cue": self.cue,
        }

    def set_catalogue(self, link: str, feeds: list) -> None:
        """The feeds a followed collector runs (its stream's hello line), for naming and grouping (P3, P4)."""
        self.catalogue[link] = [{k: f.get(k) for k in ("name", "title", "family", "kind", "rev") if f.get(k) is not None}
                                for f in feeds]
        self._broadcast({"type": "feeds", "feeds": self.catalogue})
