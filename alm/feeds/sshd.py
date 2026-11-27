"""OpenSSH server (journal identifier `sshd`).

sshd logs most probing (failed passwords, unknown users, broken handshakes) at info priority. Those lines are
raised to warn here, so a scan reads as one; successful logins and normal disconnects stay info.
"""
from __future__ import annotations

import re

from alm.entry import Context, Entry
from alm.feed import Feed

SSHD_BAD = re.compile(r"Failed |Invalid user|authentication failure|Connection closed by (invalid|authenticating)|Unable to negotiate|Bad protocol|kex_exchange")


def parse_record(d: dict, entry: Entry, ctx: Context) -> Entry | None:
    level = "warn" if entry.level == "info" and SSHD_BAD.search(entry.message) else entry.level
    return entry.replace(level=level, feed="sshd")


FEED = Feed(name="sshd", title="OpenSSH server", parse_record=parse_record, match={"identifier": "sshd"}, order=20)
