"""The collector client: follow a collector over one ssh channel, resuming by cursor, and watch its liveness
(ARCHITECTURE 10, "Collector"). The collector side is alm/collector.py.
"""
from __future__ import annotations

import json
import re
import shlex
import time

from alm.entry import FAMILIES, Entry, fields_from, own_entry
from alm.feeds import journal
from alm.follow import follow_command, ssh_argv


COLLECTOR_CMD = "python3 ~/alm-collector/alm_collector.py"
COLLECTOR_CURSOR = re.compile(r'"c":"([^"]+)"')


def parse_collector(line: str) -> Entry | None:
    """One collector line -> an entry (quiet for a folded asset), None for a heartbeat or junk."""
    try:
        d = json.loads(line)
    except ValueError:
        return None
    if not isinstance(d, dict) or "m" not in d:
        return None
    source = str(d.get("o", "?"))
    family = d["g"] if d.get("g") in FAMILIES else journal.family_for_source(source)   # older collectors send none
    return Entry(d.get("l", "info"), str(d.get("o", "?")), str(d["m"]), d.get("t"), feed=str(d.get("f", "")),
                 fields=fields_from(d.get("x")), quiet=bool(d.get("q")), family=family, kind=str(d.get("k", "")))


def collector_cursor(text: str, rec) -> str | None:
    m = COLLECTOR_CURSOR.search(text)
    return m.group(1) if m else None


STALE_S = 60.0


class CollectorWatch:
    """parse_collector plus a check on the heartbeats: the stream keeps running when the collector daemon is
    dead (it only reads the store), so a heartbeat whose liveness age is stale means nothing is being collected."""

    def __init__(self, engine, label: str) -> None:
        self.engine, self.label, self.stale = engine, label, False
        self.warned_version = False

    def __call__(self, line: str):
        rec = parse_collector(line)
        if rec is None and line.startswith('{"hello"'):
            self._hello(line)
            return None
        if rec is None and '"hb"' in line:
            try:
                d = json.loads(line)
            except ValueError:
                return None
            if "age" not in d:               # an older collector that does not report liveness
                return None
            age = d["age"]
            stale = age is None or age > STALE_S
            if stale and not self.stale:
                self.engine.ingest_entry(own_entry("warn", f"collector on {self.label} is not collecting", "alm:stale",
                                                   link=self.label))
            elif self.stale and not stale:
                self.engine.ingest_entry(own_entry("info", f"collector on {self.label} is collecting again", "alm:fresh",
                                                   link=self.label))
            self.stale = stale
        return rec

    def _hello(self, line: str) -> None:
        try:
            h = json.loads(line)["hello"]
        except (ValueError, KeyError, TypeError):
            return
        if not isinstance(h, dict):
            return
        feeds = [f for f in h.get("feeds") or [] if isinstance(f, dict) and isinstance(f.get("name"), str)]
        self.engine.set_catalogue(self.label, feeds)
        v = h.get("v")
        if isinstance(v, int):
            self.engine.link_version(self.label, v)
        if isinstance(v, int) and v > PROTOCOL and not self.warned_version:
            self.warned_version = True
            self.engine.ingest_entry(own_entry(
                "warn", f"collector on {self.label} speaks protocol {v}, this screen {PROTOCOL}: update this screen",
                "alm:protocol", link=self.label))


PROTOCOL = 2        # what this screen understands of a collector stream (alm/collector.py PROTOCOL)


async def tail_collector(engine: RainEngine, host: str | None, backfill_hours: float = 24,
                         cmd: str = COLLECTOR_CMD) -> None:
    """Sync from a collector: everything it stored after our cursor (or the last `backfill_hours` on the
    first run), then follow. One ssh channel carries the lot. `host` None runs it locally (tests)."""
    watch = CollectorWatch(engine, host or "local")

    def build(cur: str | None) -> list[str]:
        since = max(0.0, time.time() - backfill_hours * 3600) if backfill_hours > 0 else time.time()
        remote = f"{cmd} stream --after {shlex.quote(cur or '')} --since {since:.0f}"
        return ssh_argv(host, remote) if host else ["sh", "-c", "exec " + remote]
    await follow_command(engine, build, watch, f"{host or 'local'} collector",
                         key=f"collector:{host or 'local'}", cursor_of=collector_cursor, link=host or "local",
                         heartbeat=True)
