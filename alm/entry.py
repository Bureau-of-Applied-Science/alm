"""What an entry is, everywhere in ALM: the shape a feed produces, the collector stores and streams, the screen
records and the engine displays (docs/spec/P2a-feed-contract.md).

Standard library only: the collector imports this on servers that have nothing else.
"""
from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping, Union

LEVELS = ("debug", "info", "warn", "error")
# Eight fixed families (DESIGN 4.9): the glyph on the glass and the grouping in the module. Not extensible on
# purpose: a small vocabulary is what makes shapes readable at a glance. Anything that fits nowhere is "app".
FAMILIES = ("security", "web", "network", "system", "jobs", "data", "mail", "app")
ALIASES = {"warning": "warn", "err": "error", "fatal": "error", "critical": "error", "trace": "debug"}
EMPTY: Mapping[str, Union[str, int]] = MappingProxyType({})


@dataclass(frozen=True)
class Entry:
    """One log entry.

    `t` is the time the log itself gives: an epoch float, or for plain text lines only a `HH:MM:SS` label
    without a date (shown as is, recorded at arrival time), or None (arrival time is used).
    `feed` names the feed that produced it and `family` its family (one of FAMILIES). `fields` holds structured
    facts with fixed names where they apply (`ip` the remote address, `port` the local port being reached,
    `user`, `path`, `status`, `proto`, `jail`, `action`, `who`, `verb`, `subject`); lenses, trace and the burst
    detector read these instead of message text. `probe` marks an entry that counts toward burst detection for
    its `ip`. `kind` is the explanation signature a pattern feed assigns (`feed:<name>:<rule>`), empty otherwise.
    `quiet` means record it but never display it (a Caddy asset folded into the page view that loaded it).
    """
    level: str
    source: str
    message: str
    t: Union[float, str, None] = None
    feed: str = ""
    fields: Mapping[str, Union[str, int]] = field(default_factory=lambda: EMPTY)
    quiet: bool = False
    family: str = "app"
    probe: bool = False
    kind: str = ""

    def replace(self, **changes) -> "Entry":
        """A copy with some attributes changed (dataclasses.replace, kept short at call sites)."""
        from dataclasses import replace
        return replace(self, **changes)


def facts(**kw) -> Mapping[str, Union[str, int]]:
    """Fields without the empty ones, read-only."""
    return MappingProxyType({k: v for k, v in kw.items() if v not in (None, "")})


def fields_json(fields: Mapping) -> str:
    """Fields as stored and streamed: compact JSON, or "" when there are none."""
    return json.dumps(dict(fields), sort_keys=True, separators=(",", ":")) if fields else ""


def fields_from(value) -> Mapping[str, Union[str, int]]:
    """Fields back from storage or the wire: a JSON object (string or already decoded), anything else is none."""
    if isinstance(value, str) and value:
        try:
            value = json.loads(value)
        except ValueError:
            return EMPTY
    if not isinstance(value, dict):
        return EMPTY
    return MappingProxyType({str(k): v for k, v in value.items() if isinstance(v, (str, int)) and not isinstance(v, bool)})


_ADDR = re.compile(r"(?<![\w.:/])((?:\d{1,3}\.){3}\d{1,3}|[0-9A-Fa-f]{0,4}:[0-9A-Fa-f:.]*[0-9A-Fa-f])(?![\w.:])")


def first_ip(text: str) -> Union[str, None]:
    """The first IPv4 or IPv6 address in a text, validated, or None."""
    for m in _ADDR.finditer(text):
        try:
            return str(ipaddress.ip_address(m.group(1)))
        except ValueError:
            continue
    return None


@dataclass
class Context:
    """What a transport knows about the source it follows, for feeds that need it. One per followed source."""
    host: Union[str, None] = None          # ssh alias, None when local
    path: Union[str, None] = None          # the followed file, if any
    tz_offset: Union[float, None] = None   # seconds east of UTC on the host, for logs stamped in local time


# Kinds of ALM's own entries (source `alm`) and desk events: the tape's landmarks (docs/spec/P8-tape.md 4).
OWN_KINDS = ("alm:burst", "alm:lost", "alm:back", "alm:gap", "alm:stale", "alm:fresh", "alm:protocol", "alm:silent")
RECORD_ONLY = frozenset({"alm:back", "alm:gap"})      # recorded and streamed, never shown live


def own_entry(level: str, message: str, kind: str, t=None, **fields) -> Entry:
    """One of ALM's own entries (source `alm`), with its landmark kind and fields."""
    return Entry(level, "alm", message, t, feed="alm", fields=facts(**fields), family="app", kind=kind)


def as_entry(rec) -> Union[Entry, None]:
    """Accept what parsers used to return (a 4-tuple, or the HistoryOnly tuple subclass) as well as an Entry.
    Kept for the transition in P2a; new code returns Entry."""
    if rec is None or isinstance(rec, Entry):
        return rec
    level, source, message, t = (list(rec) + [None] * 4)[:4]
    return Entry(level, source, message, t, quiet=type(rec).__name__ == "HistoryOnly")
