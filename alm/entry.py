"""What an entry is, everywhere in ALM: the shape a feed produces, the collector stores and streams, the screen
records and the engine displays (docs/spec/P2a-feed-contract.md).

Standard library only: the collector imports this on servers that have nothing else.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping, Union

LEVELS = ("debug", "info", "warn", "error")
ALIASES = {"warning": "warn", "err": "error", "fatal": "error", "critical": "error", "trace": "debug"}
EMPTY: Mapping[str, Union[str, int]] = MappingProxyType({})


@dataclass(frozen=True)
class Entry:
    """One log entry.

    `t` is the time the log itself gives: an epoch float, or for plain text lines only a `HH:MM:SS` label
    without a date (shown as is, recorded at arrival time), or None (arrival time is used).
    `feed` names the feed that produced it. `fields` holds structured facts with fixed names where they apply
    (`ip`, `port`, `user`, `path`, `status`, `proto`, `jail`, `action`, `who`, `verb`, `subject`); lenses, trace
    and the burst detector read these instead of message text. `quiet` means record it but never display it
    (a Caddy asset folded into the page view that loaded it).
    """
    level: str
    source: str
    message: str
    t: Union[float, str, None] = None
    feed: str = ""
    fields: Mapping[str, Union[str, int]] = field(default_factory=lambda: EMPTY)
    quiet: bool = False

    def replace(self, **changes) -> "Entry":
        """A copy with some attributes changed (dataclasses.replace, kept short at call sites)."""
        from dataclasses import replace
        return replace(self, **changes)


def facts(**kw) -> Mapping[str, Union[str, int]]:
    """Fields without the empty ones, read-only."""
    return MappingProxyType({k: v for k, v in kw.items() if v not in (None, "")})


@dataclass
class Context:
    """What a transport knows about the source it follows, for feeds that need it. One per followed source."""
    host: Union[str, None] = None          # ssh alias, None when local
    path: Union[str, None] = None          # the followed file, if any
    tz_offset: Union[float, None] = None   # seconds east of UTC on the host, for logs stamped in local time


def as_entry(rec) -> Union[Entry, None]:
    """Accept what parsers used to return (a 4-tuple, or the HistoryOnly tuple subclass) as well as an Entry.
    Kept for the transition in P2a; new code returns Entry."""
    if rec is None or isinstance(rec, Entry):
        return rec
    level, source, message, t = (list(rec) + [None] * 4)[:4]
    return Entry(level, source, message, t, quiet=type(rec).__name__ == "HistoryOnly")
