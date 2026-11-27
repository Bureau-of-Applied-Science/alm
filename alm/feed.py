"""The feed contract and registry (docs/spec/P2a-feed-contract.md).

A feed turns lines (or journal records) from one kind of source into `Entry` objects. Feeds live in
`alm/feeds/`, one module each, exposing `FEED` (or a list `FEEDS`). Transports (following a file, the journal,
a command: `alm/follow.py`; a collector: `alm/sync.py`) own the I/O; feeds only parse. Standard library only: the collector
imports this.
"""
from __future__ import annotations

import importlib
import pkgutil
import re
from dataclasses import dataclass, field
from typing import Callable, Mapping, Optional, Union

from alm.entry import EMPTY, Context, Entry, facts, first_ip

LineParser = Callable[[str, Context], Optional[Entry]]
RecordParser = Callable[[dict, Entry, Context], Optional[Entry]]


@dataclass(frozen=True)
class Feed:
    name: str                                   # lowercase; also the PARSER name in --file / --ssh-file
    title: str
    family: str = "app"                         # one of entry.FAMILIES (the journal feed decides per identifier)
    kind: str = "python"                        # "python" (in-tree code) or "pattern" (a TOML file, P2b)
    parse_line: Optional[LineParser] = None     # file and command transports
    parse_record: Optional[RecordParser] = None  # journal: (decoded record, the generic entry for it, context)
    match: Mapping[str, str] = field(default_factory=lambda: EMPTY)  # journal: {"identifier": "sshd"}, `*` suffix ok
    claims: Optional[Callable[[Entry], bool]] = None  # journal: an extra test on the generic entry (ufw)
    state: Optional[type] = None                # stateful line parsing: a class whose instance is called per line
    needs: tuple = ()                           # context the transport must fill, e.g. ("tz_offset",)
    timed: Union[bool, Callable[[Context], bool]] = True  # lines carry their own time (file sync may re-read)
    order: int = 100                            # journal routing order; lower is tried first

    def line_parser(self) -> LineParser:
        """A parser for one followed source. Stateful feeds get a fresh instance each time."""
        if self.state is not None:
            return self.state()
        if self.parse_line is None:
            raise ValueError(f"feed {self.name!r} does not parse lines")
        return self.parse_line

    def is_timed(self, ctx: Context) -> bool:
        return self.timed(ctx) if callable(self.timed) else bool(self.timed)

    def claims_record(self, generic: Entry) -> bool:
        want = self.match.get("identifier")
        if want is None or self.parse_record is None:
            return False
        ok = generic.source.startswith(want[:-1]) if want.endswith("*") else generic.source == want
        return ok and (self.claims is None or self.claims(generic))


_REGISTRY: dict[str, Feed] = {}


def _discover() -> dict[str, Feed]:
    if not _REGISTRY:
        import alm.feeds as pkg
        for mod in sorted(m.name for m in pkgutil.iter_modules(pkg.__path__)):
            module = importlib.import_module(f"alm.feeds.{mod}")
            for f in getattr(module, "FEEDS", None) or [getattr(module, "FEED")]:
                if f.name in _REGISTRY:
                    raise ValueError(f"two feeds are named {f.name!r}")
                _REGISTRY[f.name] = f
    return _REGISTRY


def all_feeds() -> dict[str, Feed]:
    return dict(_discover())


def get(name: str) -> Feed:
    return _discover()[name]


def file_feeds() -> dict[str, Feed]:
    """Feeds that can follow a file (the PARSER choices of --file and --ssh-file)."""
    return {n: f for n, f in _discover().items() if f.parse_line is not None or f.state is not None}


_PORT_ARROW = re.compile(r"-> :(\d+)")
_PROBE_SOURCES = ("sshd", "caddy", "f2b:")


def infer(level: str, source: str, message: str, t=None, quiet: bool = False) -> Entry:
    """An entry for parts that did not come through a feed (ALM's own messages, the demo, tests): family, probe
    and the burst-relevant fields are inferred from the source and text the way the feeds would set them for
    the same lines. The burst detector itself never reads message text."""
    from alm.feeds.journal import family_for_source
    probe = source == "ufw" or (level in ("warn", "error") and source.startswith(_PROBE_SOURCES))
    port = _PORT_ARROW.search(message)
    fields = facts(ip=first_ip(message), port=int(port.group(1)) if port else None) if probe else EMPTY
    return Entry(level, source, message, t, quiet=quiet, family=family_for_source(source), probe=probe, fields=fields)


def route(generic: Entry) -> Feed:
    """The journal feed for a record: the first, by `order`, whose match and claim fit, else the generic one."""
    for f in sorted(_discover().values(), key=lambda f: (f.order, f.name)):
        if f.claims_record(generic):
            return f
    return _discover()["journal"]
