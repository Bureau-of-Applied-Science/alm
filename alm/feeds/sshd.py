"""OpenSSH server (journal identifier `sshd`).

sshd logs most probing (failed passwords, unknown users, broken handshakes) at info priority. Those lines are
raised to warn here, so a scan reads as one; successful logins and normal disconnects stay info.
"""
from __future__ import annotations

import re

from alm.entry import Context, Entry, facts, first_ip
from alm.feed import Feed

SSHD_BAD = re.compile(r"Failed |Invalid user|authentication failure|Connection closed by (invalid|authenticating)|Unable to negotiate|Bad protocol|kex_exchange")


USERS = (re.compile(r"[Ii]nvalid user (\S+)"), re.compile(r"authenticating user (\S+)"),
         re.compile(r"(?:Accepted|Failed) \S+ for (\S+) from"), re.compile(r"session (?:opened|closed) for user (\S+?)(?:\(|\s|$)"))


def sshd_fields(msg: str):
    # `port` in fields means the local port being reached (always 22 here, so left out); the client's own
    # port in sshd's text is noise for lenses and bursts
    user = next((m.group(1) for m in (r.search(msg) for r in USERS) if m), None)
    return facts(ip=first_ip(msg), user=user)


def parse_record(d: dict, entry: Entry, ctx: Context) -> Entry | None:
    level = "warn" if entry.level == "info" and SSHD_BAD.search(entry.message) else entry.level
    return entry.replace(level=level, feed="sshd", family="security", fields=sshd_fields(entry.message),
                         probe=level in ("warn", "error"))


FEED = Feed(name="sshd", title="OpenSSH server", family="security", parse_record=parse_record, match={"identifier": "sshd"}, order=20)
