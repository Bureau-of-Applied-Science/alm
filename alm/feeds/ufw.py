"""Uncomplicated Firewall (UFW) decisions, which reach the journal as kernel lines containing `[UFW ...]`.

`[UFW BLOCK] IN=eth0 ... SRC=1.2.3.4 ... PROTO=TCP SPT=... DPT=5432` becomes `block TCP 1.2.3.4 -> :5432`,
source `ufw`, level info (blocks are constant background; the burst detector turns a hammering address into
one alert). Kernel lines that are not UFW, or that UFW-shaped lines this cannot read, stay generic.
"""
from __future__ import annotations

import re

from alm.entry import Context, Entry, facts
from alm.feed import Feed

UFW = re.compile(r"\[UFW (?P<act>\w+)\].*?SRC=(?P<src>\S+).*?PROTO=(?P<proto>\w+)(?:.*?DPT=(?P<dpt>\d+))?")


def parse_ufw(msg: str) -> tuple[str, str, str] | None:
    m = UFW.search(msg)
    if not m:
        return None
    where = f" -> :{m['dpt']}" if m["dpt"] else ""
    return "info", "ufw", f"{m['act'].lower()} {m['proto']} {m['src']}{where}"


def ufw_fields(msg: str):
    m = UFW.search(msg)
    return facts(ip=m["src"], port=int(m["dpt"]) if m["dpt"] else None, proto=m["proto"], action=m["act"].lower())


def parse_record(d: dict, entry: Entry, ctx: Context) -> Entry | None:
    got = parse_ufw(entry.message)
    if not got:
        return entry
    level, source, message = got
    # every UFW entry counts toward bursts, whatever its level (a block is info but is still someone knocking)
    return entry.replace(level=level, source=source, message=message, feed="ufw", family="security",
                         fields=ufw_fields(entry.message), probe=True)


FEED = Feed(name="ufw", title="UFW firewall (kernel)", family="security", parse_record=parse_record, match={"identifier": "kernel"},
            claims=lambda e: "[UFW " in e.message, order=10)
