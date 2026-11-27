"""Generic systemd journal records, one `journalctl -o json` record at a time.

Every journal record first becomes a generic entry here: syslog PRIORITY gives the level (0-3 error, 4 warn,
5-6 info, 7 debug), SYSLOG_IDENTIFIER (else _COMM, else "journal") the source, __REALTIME_TIMESTAMP the time.
journald encodes a non-UTF-8 MESSAGE as a list of byte values; it is decoded with replacement characters.
Records with no message are dropped. Feeds that claim an identifier (sshd, the kernel's UFW lines, Caddy)
refine the generic entry; anything nobody claims is shown as it is, by this feed.
"""
from __future__ import annotations

from alm.entry import Context, Entry
from alm.feed import Feed

# The family of a journal identifier nobody else claims (docs/spec/P2b-pattern-feeds.md). Exact names first,
# then prefixes ending in "*"; anything else is "app". A feed that claims an identifier sets its own family.
FAMILY_EXACT = {
    **dict.fromkeys(("sudo", "su", "login", "systemd-logind", "polkitd"), "security"),
    **dict.fromkeys(("CRON", "cron", "anacron", "systemd-tmpfiles", "restic", "borg"), "jobs"),
    **dict.fromkeys(("kernel", "systemd", "smartd", "apt", "dpkg", "unattended-upgrade"), "system"),
    **dict.fromkeys(("tailscaled", "NetworkManager", "systemd-networkd", "systemd-resolved", "dnsmasq", "wg-quick"),
                    "network"),
    **dict.fromkeys(("postgres", "postgresql", "mysqld", "mariadbd", "redis-server"), "data"),
    **dict.fromkeys(("dovecot", "opendkim"), "mail"),
}
FAMILY_PREFIX = (("systemd-", "system"), ("postfix/", "mail"))


def family_of(identifier: str) -> str:
    if identifier in FAMILY_EXACT:
        return FAMILY_EXACT[identifier]
    return next((fam for prefix, fam in FAMILY_PREFIX if identifier.startswith(prefix)), "app")


def family_for_source(source: str) -> str:
    """Best guess from a source name alone, for entries from a collector too old to send their family."""
    if source in ("sshd", "ufw") or source.startswith("f2b:"):
        return "security"
    if source == "caddy":
        return "web"
    return family_of(source)


# journald PRIORITY (syslog severity) -> level
PRIORITY = {0: "error", 1: "error", 2: "error", 3: "error", 4: "warn", 5: "info", 6: "info", 7: "debug"}


def generic(d: dict) -> Entry | None:
    """The generic entry for one decoded journal record, or None to skip it."""
    msg = d.get("MESSAGE")
    if isinstance(msg, list):          # journald encodes non-UTF8 payloads as byte arrays
        msg = bytes(msg).decode("utf-8", "replace")
    if not msg:
        return None
    try:
        level = PRIORITY.get(int(d.get("PRIORITY", 6)), "info")
    except (TypeError, ValueError):
        level = "info"
    source = d.get("SYSLOG_IDENTIFIER") or d.get("_COMM") or "journal"
    ts = None
    us = d.get("__REALTIME_TIMESTAMP")
    if us:
        try:
            ts = int(us) / 1e6
        except (TypeError, ValueError, OverflowError):
            pass
    return Entry(level, str(source), str(msg), ts, feed="journal", family=family_of(str(source)))


def parse_record(d: dict, entry: Entry, ctx: Context) -> Entry | None:
    return entry


FEED = Feed(name="journal", title="systemd journal (anything no other feed claims)", family="app", parse_record=parse_record,
            order=1000)
