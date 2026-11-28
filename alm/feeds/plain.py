"""Plain log files: one JSON object per line (`level`, `source`, `message`, optional `ts`), or text shaped
`[HH:MM:SS] LEVEL source message` (the time is optional). JSON lines may add `fields` and `family` (P3). Anything else is shown as info from source `log`.
Level names are lowercased and common aliases mapped (`warning`, `err`, `fatal`, `critical`, `trace`).
Used for local `--tail` files and remote files with the `plain` parser. Lines carry no date, so a remote plain
file is followed from now and cannot be re-read after an outage.
"""
from __future__ import annotations

import json
import re

from alm.entry import ALIASES, EMPTY, FAMILIES, Context, Entry, fields_from
from alm.feed import Feed

LEVELS = {"debug", "info", "warn", "error"}
PLAIN = re.compile(r"^(?:\[?(?P<ts>\d\d:\d\d:\d\d)\]?\s+)?(?P<level>[A-Za-z]+)\s+(?P<source>[\w:.\-]+)\s+(?P<msg>.*)$")


def parse_line(line: str) -> tuple[str, str, str, str | None]:
    line = line.rstrip("\n")
    if line.startswith("{"):
        try:
            d = json.loads(line)
            lvl = str(d.get("level", "info")).lower()
            return ALIASES.get(lvl, lvl if lvl in LEVELS else "info"), str(d.get("source", "log")), str(d.get("message", line)), d.get("ts")
        except ValueError:
            pass
    m = PLAIN.match(line)
    if m:
        lvl = m["level"].lower()
        lvl = ALIASES.get(lvl, lvl)
        if lvl in LEVELS:
            return lvl, m["source"], m["msg"], m["ts"]
    return "info", "log", line, None


def parse(line: str, ctx: Context) -> Entry | None:
    """A JSON line may also carry `fields` (an object of strings and whole numbers, the names in entry.Entry)
    and `family` (one of the eight), so a local app can log entries that lenses group and trace follows."""
    if not line.strip():
        return None
    family, fields = "app", EMPTY
    if line.startswith("{"):
        try:
            d = json.loads(line)
        except ValueError:
            d = None
        if isinstance(d, dict):
            fields = fields_from(d.get("fields"))
            family = d["family"] if d.get("family") in FAMILIES else "app"
    return Entry(*parse_line(line), feed="plain", family=family, fields=fields)


FEED = Feed(name="plain", title="Plain log file", family="app", parse_line=parse, timed=False)
