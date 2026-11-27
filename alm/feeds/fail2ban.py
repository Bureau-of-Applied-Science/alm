"""fail2ban, the intrusion-prevention daemon: /var/log/fail2ban.log.

`Found` (a jail matched a failure) is warn, `Ban` and `Restore Ban` error, `Unban` info; the source is
`f2b:<jail>`. fail2ban stamps server-local time without a zone. With the host's UTC offset in the context
(the screen asks the host with `date +%z`; a collector knows its own) each line gets a real epoch, which lets the
file be re-read after an outage. Without it, lines are stamped on arrival and the file is followed from now.
"""
from __future__ import annotations

import calendar
import re

from alm.entry import Context, Entry, facts
from alm.feed import Feed

F2B = re.compile(r"\[(?P<jail>[\w-]+)\] (?P<act>Found|Ban|Unban|Restore Ban) (?P<ip>\S+)")
STAMP = re.compile(r"^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)")


def parse_fail2ban(line: str) -> tuple[str, str, str, str | None] | None:
    m = F2B.search(line)
    if not m:
        return None
    level = {"Found": "warn", "Ban": "error", "Restore Ban": "error", "Unban": "info"}[m["act"]]
    # fail2ban stamps server-local time; drop it so the engine stamps arrival in local time like every other source
    return level, f"f2b:{m['jail']}", f"{m['act'].lower()} {m['ip']}", None


def parse_line(line: str, ctx: Context) -> Entry | None:
    rec = parse_fail2ban(line)
    if not rec:
        return None
    ts = None
    if ctx.tz_offset is not None:
        m = STAMP.match(line)
        if m:
            ts = calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)) - ctx.tz_offset
    m = F2B.search(line)
    fields = facts(ip=m["ip"], jail=m["jail"], action=m["act"].lower().replace("restore ban", "restore"))
    return Entry(rec[0], rec[1], rec[2], ts, feed="fail2ban", fields=fields, family="security",
                 probe=rec[0] in ("warn", "error"))


FEED = Feed(name="fail2ban", title="fail2ban jails", family="security", parse_line=parse_line, needs=("tz_offset",),
            timed=lambda ctx: ctx.tz_offset is not None)
