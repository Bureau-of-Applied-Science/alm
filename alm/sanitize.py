"""Keeping real addresses and names out of the public repo.

Two jobs, one module:
- **Checking** (`leaks`, `denied`): is there an address outside the documentation ranges, or a denylisted word,
  in this text? `tools/screenshots.py` aborts a capture on either; `alm feed check` fails a feed on a global
  address.
- **Rewriting** (`Sanitizer`): turn a real log sample into a shareable one (`alm feed sample`). Addresses are
  mapped consistently (the same real address always becomes the same documentation address within one run, so
  patterns and correlations survive), host names become `myserver` or `hostN.example`, local user names
  `userN`, e-mail addresses `user@example.com`, and denylisted words `redacted`.

Rewriting is best effort: it knows common log shapes, not every one. Always read the result.
Standard library only.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket

DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]
IP_RE = re.compile(r"(?<![\w.:/])(\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7})(?![\w.:])", re.I)
GENERIC_DENY = [r"/home/", r"/Users/", r"ubuntu@"]   # media only; samples map /home/<name> instead


def deny_words(environ=os.environ) -> list[str]:
    """The contributor's own names to keep out (ALM_MEDIA_DENY, comma separated)."""
    return [w.strip() for w in environ.get("ALM_MEDIA_DENY", "").split(",") if w.strip()]


def is_documentation(ip) -> bool:
    return any(ip in n for n in DOC_NETS if ip.version == n.version)


def addresses(text: str) -> list[ipaddress._BaseAddress]:
    out = []
    for m in IP_RE.finditer(text):
        try:
            out.append(ipaddress.ip_address(m.group(1)))
        except ValueError:
            continue
    return out


def leaks(text: str, allow_non_global: bool = False) -> list[str]:
    """Addresses that are not documentation addresses. With allow_non_global, private, loopback and other
    non-global addresses are fine too (log samples); without it (the media) only documentation ranges are."""
    return [str(a) for a in addresses(text)
            if not is_documentation(a) and not (allow_non_global and not a.is_global)]


def denied(text: str, words=None, generic: bool = True) -> str | None:
    """The first denylisted word in the text, or None."""
    pats = (GENERIC_DENY if generic else []) + [re.escape(w) for w in (deny_words() if words is None else words)]
    if not pats:
        return None
    m = re.search("|".join(pats), text, re.I)
    return m.group() if m else None


# -- rewriting -------------------------------------------------------------------------------------------------

TLDS = ("com|net|org|io|dev|app|co|uk|de|fr|nl|us|ca|au|eu|ch|se|no|fi|it|es|pl|be|at|jp|cn|in|br|ru|me|ai|"
        "info|biz|xyz|cloud|sh|tech|site|online|host|space|systems|science|network|email|lan|home|local|internal")
HOST_RE = re.compile(rf"(?<![\w.@-])((?:[a-z0-9](?:[a-z0-9-]{{0,61}}[a-z0-9])?\.)+(?:{TLDS}))(?![\w-])", re.I)
SAFE_DOMAINS = re.compile(r"(?:^|\.)(?:example\.(?:com|net|org)|example|test|invalid|localhost)$", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# local accounts appear in these shapes; names after "Invalid user" are an attacker's guesses and are kept
USER_RES = [re.compile(p) for p in (
    r"Accepted \S+ for (\S+) from", r"Failed \S+ for (?!invalid user )(\S+) from",
    r"session (?:opened|closed) for user ([^\s(]+)", r"(?:^|\s)(\S+) : TTY=", r"\bUSER=(\S+)", r"\blogname=(\S+)",
    r"\bruser=(\S+)", r"\buser=(\S+)", r"/home/([^/\s:;\"']+)", r"\bby (\S+)\(uid=")]
KEEP_USERS = {"root", "nobody", "daemon", "www-data", "caddy", "postfix", "sshd", "syslog", "messagebus", ""}


class Sanitizer:
    def __init__(self, words=None, hostname: str | None = None) -> None:
        self.words = deny_words() if words is None else list(words)
        self.hostname = (hostname if hostname is not None else socket.gethostname()).lower()
        self.ips: dict[str, str] = {}
        self.hosts: dict[str, str] = {}
        self.users: dict[str, str] = {}
        self.counts = {"addresses": 0, "hosts": 0, "users": 0, "emails": 0, "words": 0}
        self._v4 = (f"{net}{i}" for net in ("192.0.2.", "198.51.100.", "203.0.113.") for i in range(10, 255))
        self._v6 = (f"2001:db8::{i:x}" for i in range(0x10, 0xffff))

    def _ip(self, m: re.Match) -> str:
        raw = m.group(1)
        try:
            a = ipaddress.ip_address(raw)
        except ValueError:
            return raw
        if is_documentation(a) or not a.is_global:
            return raw
        key = str(a)
        if key not in self.ips:
            self.ips[key] = next(self._v4 if a.version == 4 else self._v6)
            self.counts["addresses"] += 1
        return self.ips[key]

    def _host(self, m: re.Match) -> str:
        name = m.group(1)
        if SAFE_DOMAINS.search(name):
            return name
        key = name.lower()
        if key not in self.hosts:
            self.hosts[key] = "myserver" if key.split(".")[0] == self.hostname.split(".")[0] else f"host{len(self.hosts) + 1}.example"
            self.counts["hosts"] += 1
        return self.hosts[key]

    def _user(self, name: str) -> str:
        if name in KEEP_USERS or name.startswith("systemd-") or re.fullmatch(r"user\d+", name):
            return name
        if name not in self.users:
            self.users[name] = f"user{len(self.users) + 1}"
            self.counts["users"] += 1
        return self.users[name]

    def line(self, text: str) -> str:
        text = EMAIL_RE.sub(lambda m: (self.counts.__setitem__("emails", self.counts["emails"] + 1), "user@example.com")[1], text)
        for rx in USER_RES:
            for name in {m.group(1) for m in rx.finditer(text)}:
                new = self._user(name)
                if new != name:
                    text = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", new, text)
        text = IP_RE.sub(self._ip, text)
        text = HOST_RE.sub(self._host, text)
        if self.hostname and len(self.hostname) > 2:
            text = re.sub(rf"(?<![\w-]){re.escape(self.hostname)}(?![\w-])", "myserver", text, flags=re.I)
        for w in self.words:
            text, n = re.subn(re.escape(w), "redacted", text, flags=re.I)
            self.counts["words"] += n
        return text

    def summary(self) -> str:
        return ", ".join(f"{n} {k}" for k, n in self.counts.items())
