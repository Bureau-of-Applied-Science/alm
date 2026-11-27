"""The parsers against the corpus captured before the feed refactor (docs/spec/P2a-feed-contract.md): every
corpus line must become exactly the entry it became then. Regenerating the expectations is a behaviour change
and needs its own commit that says so (tools/characterize.py)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import characterize  # noqa: E402


@pytest.mark.parametrize("runner", sorted(characterize.RUNNERS))
def test_corpus_matches_what_the_parsers_made_before(runner):
    corpus = characterize.CORPUS / characterize.RUNNERS[runner][0]
    lines = characterize.read_lines(corpus)
    expected = [json.loads(l) for l in characterize.expected_path(runner).read_text().splitlines()]
    got = [json.loads(json.dumps(r, sort_keys=True, ensure_ascii=False)) for r in characterize.run(runner, lines)]
    assert len(got) == len(expected)
    for g, e in zip(got, expected):
        assert g == e, f"{runner} line {e['n']}: {lines[e['n']][:200]}"


def test_corpus_uses_documentation_addresses_except_the_burst_target():
    import ipaddress
    import re
    allowed = {"45.33.32.156", "2600:3c01::f03c:91ff:fe18:bb2f"}       # scanme.nmap.org, needed: bursts ignore non-global
    for f in characterize.CORPUS.glob("*.*"):
        for tok in re.findall(r"(?<![\w/.])[0-9a-fA-F:.]{7,}", f.read_text()):      # not version numbers (Chrome/120.0.0.0)
            tok = tok.strip(".:")
            try:
                a = ipaddress.ip_address(tok)
            except ValueError:
                continue
            assert not a.is_global or str(a) in allowed, f"{f.name}: {a} is a real global address"


# ---- fields and feed names (added in P2a, so not part of the captured expectations) ----------------------------

def _entries(runner):
    corpus = characterize.CORPUS / characterize.RUNNERS[runner][0]
    lines = characterize.read_lines(corpus)
    from alm.entry import Context
    if runner == "journal":
        from alm.follow import parse_journal
        return [(ln, parse_journal(ln)) for ln in lines]
    from alm.feed import get
    p, ctx = get(runner).line_parser(), Context(tz_offset=0)
    return [(ln, p(ln, ctx)) for ln in lines]


def _find(rows, needle):
    hits = [e for ln, e in rows if needle in ln and e is not None]
    assert hits, needle
    return hits[0]


def test_every_entry_names_a_registered_feed():
    from alm.feed import all_feeds
    names = set(all_feeds())
    for runner in ("journal", "caddy", "fail2ban", "plain"):
        for ln, e in _entries(runner):
            assert e is None or e.feed in names, (runner, ln[:80], e.feed)


def test_journal_feeds_extract_fields():
    rows = _entries("journal")
    e = _find(rows, "Invalid user oracle from 198.51.100.7 port 41000")
    assert (e.feed, e.family, e.probe, dict(e.fields)) == ("sshd", "security", True, {"ip": "198.51.100.7", "user": "oracle"})
    assert _find(rows, "Failed password for invalid user admin").fields["user"] == "admin"
    login = _find(rows, "Accepted publickey for user1")
    assert dict(login.fields) == {"ip": "203.0.113.5", "user": "user1"} and not login.probe
    assert _find(rows, "rhost=198.51.100.9").fields["ip"] == "198.51.100.9"
    assert _find(rows, "Invalid user test from 2001:db8::5").fields["ip"] == "2001:db8::5"
    ufw = _find(rows, "SRC=198.51.100.7 DST=192.0.2.1 LEN=44")
    assert (ufw.feed, dict(ufw.fields)) == ("ufw", {"ip": "198.51.100.7", "port": 5432, "proto": "TCP", "action": "block"})
    assert ufw.family == "security" and ufw.probe and ufw.level == "info"          # every UFW entry counts
    assert "port" not in _find(rows, "PROTO=ICMP").fields
    nvme = _find(rows, "nvme0: temperature")
    assert (nvme.feed, nvme.family, dict(nvme.fields)) == ("journal", "system", {})
    access = _find(rows, "curl/8.5.0")
    assert access.feed == "caddy" and dict(access.fields) == {"ip": "198.51.100.7", "path": "/.env", "status": 404,
                                                              "who": "curl", "verb": "probed"}
    assert _find(rows, "renewing certificate").fields["subject"] == "www.example.com"
    assert access.family == "web" and access.probe


def test_journal_families_follow_the_table():
    rows = _entries("journal")
    fam = lambda needle: _find(rows, needle).family
    assert fam("cron:session") == "jobs" and fam("apt-daily") == "system" and fam("COMMAND=/usr/bin/apt") == "security"
    assert fam("tailscale peer") == "network" and fam("comm only") == "app"
    from alm.feeds.journal import family_of, family_for_source
    assert family_of("systemd-networkd") == "network" and family_of("systemd-udevd") == "system"
    assert family_of("postfix/smtpd") == "mail" and family_of("whatever") == "app"
    assert family_for_source("f2b:sshd") == "security" and family_for_source("caddy") == "web"


def test_file_feeds_extract_fields():
    caddy = _entries("caddy")
    folded = _find(caddy, "/css/site.css")
    assert folded.quiet and folded.fields["verb"] == "loaded" and folded.fields["ip"] == "203.0.113.40"
    f2b = _entries("fail2ban")
    assert dict(_find(f2b, "Restore Ban").fields) == {"ip": "198.51.100.8", "jail": "sshd", "action": "restore"}
    assert _find(f2b, "nginx-http-auth").fields["ip"] == "2001:db8::9"
    assert all(not e.fields for ln, e in _entries("plain") if e)


def test_journal_routes_by_the_identifier_it_derives():
    # sshd known only by _COMM still gets the sshd feed, as the old inline branch did
    from alm.follow import parse_journal
    rec = {"MESSAGE": "Invalid user x from 198.51.100.7 port 1", "_COMM": "sshd", "PRIORITY": "6"}
    e = parse_journal(json.dumps(rec))
    assert (e.feed, e.level) == ("sshd", "warn")
