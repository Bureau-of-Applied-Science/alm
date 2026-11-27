"""Pattern feeds (alm/pattern.py): schema, safe formatting, pattern safety, running, registration."""
import json
import textwrap

import pytest

from alm import feed, pattern
from alm.entry import Context

GOOD = textwrap.dedent('''
    name   = "postfix"
    title  = "Postfix mail server"
    family = "mail"
    about  = """
    Postfix logs connections, rejections and deliveries through syslog as postfix/<daemon>.
    Rejections before queueing are mostly spam sources and are raised to warn.
    """

    [source]
    journal = { SYSLOG_IDENTIFIER = "postfix/*" }

    [[rule]]
    match = 'NOQUEUE: reject: RCPT from [^\\[]*\\[(?P<ip>[0-9a-fA-F.:]+)\\]: (?P<status>\\d{3})'
    level = "warn"
    say   = "rejected mail from {ip} ({status})"
    probe = true
    what  = "The mail server refused a message before accepting it."
    why   = "Usually a spam source, a blocklisted address or a sender that failed checks."

    [[rule]]
    match = 'to=<(?P<to>[^>]+)>.*status=sent'
    level = "info"
    say   = "delivered mail to {to}"
    what  = "A message left this server and the receiving server accepted it."
    why   = "Normal outgoing or relayed mail."

    [[sample]]
    line   = "NOQUEUE: reject: RCPT from unknown[203.0.113.9]: 554 5.7.1 Service unavailable"
    expect = { level = "warn", message = "rejected mail from 203.0.113.9 (554)", ip = "203.0.113.9" }
''')


def write(tmp_path, text, name="postfix"):
    p = tmp_path / f"{name}.toml"
    p.write_text(text)
    return p


def test_a_good_feed_validates_compiles_and_runs(tmp_path):
    p = write(tmp_path, GOOD)
    data = pattern.load(p)
    assert pattern.validate(data, p) == []
    spec = pattern.compile_spec(data, str(p))
    assert spec["journal"] == "postfix/*" and len(spec["rev"]) == 6 and spec["otherwise"] == {"level": "debug", "say": "{line}"}
    run = pattern.Runner(spec)
    e = run.entry("NOQUEUE: reject: RCPT from unknown[203.0.113.9]: 554 5.7.1 x", Context())
    assert (e.level, e.source, e.message, e.feed, e.family, e.kind) == \
        ("warn", "postfix", "rejected mail from 203.0.113.9 (554)", "postfix", "mail", "feed:postfix:0")
    assert dict(e.fields) == {"ip": "203.0.113.9", "status": 554} and e.probe
    d = run.entry("to=<user@example.com>, relay=x, status=sent (250 ok)", Context())
    assert (d.message, d.probe, d.kind) == ("delivered mail to user@example.com", False, "feed:postfix:1")
    other = run.entry("connect from unknown[203.0.113.9]", Context(), journal_source="postfix/smtpd")
    assert (other.level, other.source, other.message, other.kind) == ("debug", "postfix/smtpd", "connect from unknown[203.0.113.9]", "")


@pytest.mark.parametrize("change, where", [
    (('name   = "postfix"', 'name   = "Postfix!"'), "name"),
    (('family = "mail"', 'family = "email"'), "family"),
    (('title  = "Postfix mail server"', 'title  = ""'), "title"),
    (('journal = { SYSLOG_IDENTIFIER = "postfix/*" }', 'journal = { _COMM = "postfix" }'), "source.journal"),
    (('journal = { SYSLOG_IDENTIFIER = "postfix/*" }', 'journal = { SYSLOG_IDENTIFIER = "postfix/*" }\nfile = "/var/log/mail.log"'), "[source]"),
    (('level = "warn"', 'level = "warning"'), "rule 1.level"),
    (('say   = "rejected mail from {ip} ({status})"', 'say   = "rejected mail from {host}"'), "rule 1.say"),
    (('say   = "delivered mail to {to}"', 'say   = "delivered {to.__class__}"'), None),        # not a placeholder: allowed, inert
    (('match = \'to=<(?P<to>[^>]+)>.*status=sent\'', 'match = \'(\\w+\\s?)+status=sent\''), "rule 2.match"),
    (('match = \'to=<(?P<to>[^>]+)>.*status=sent\'', 'match = \'(?P<to>a)\\1\''), "rule 2.match"),
    (('what  = "A message left this server and the receiving server accepted it."', 'what  = ""'), "rule 2.what"),
    (('probe = true', 'probe = "yes"'), "rule 1.probe"),
    (('level = "info"', 'level = "info"\nsevrity = "x"'), "rule 2.sevrity"),
])
def test_every_schema_rule_reports_where_and_how_to_fix(tmp_path, change, where):
    p = write(tmp_path, GOOD.replace(*change))
    errs = pattern.validate(pattern.load(p), p)
    if where is None:
        assert errs == []
        return
    assert errs and any(f"postfix.toml: {where}" in str(e) for e in errs), [str(e) for e in errs]


def test_a_probe_needs_an_ip_group(tmp_path):
    bad = GOOD.replace("(?P<ip>[0-9a-fA-F.:]+)", "([0-9a-fA-F.:]+)").replace("from {ip} ({status})", "({status})")
    p = write(tmp_path, bad)
    assert any("rule 1.probe" in str(e) for e in pattern.validate(pattern.load(p), p))


def test_the_file_name_must_match_the_feed_name(tmp_path):
    p = write(tmp_path, GOOD, name="mail")
    assert any("does not match the file name" in str(e) for e in pattern.validate(pattern.load(p), p))


def test_fill_only_replaces_plain_names():
    g = {"ip": "203.0.113.9"}
    assert pattern.fill("from {ip}", g, "L") == "from 203.0.113.9"
    assert pattern.fill("{line}!", g, "the line") == "the line!"
    assert pattern.fill("{ip.__class__} {ip[0]} {ip:>20} {missing}", g, "L") == "{ip.__class__} {ip[0]} {ip:>20} "


@pytest.mark.parametrize("pat, refused", [
    (r"(a+)+$", True), (r"(\w*)*x", True), (r"(.+)+", True), (r"(\w+\s?)+:", True), (r"(?:ab|cd+){2,}", True),
    (r"(a)\1", True), (r"(?P<x>a)(?P=x)", True), ("x" * 401, True), (r"(unclosed", True),
    (r"(?:\.\d+)?", False), (r"from (?P<ip>\S+) port (\d+)", False), (r"[(+)]+x", False), (r"(ab)+", False),
    (r"(?:[a-z]+\.)?example", False),
])
def test_dangerous_patterns_are_refused(pat, refused):
    assert (pattern.lint_pattern(pat) is not None) == refused


def test_a_slow_rule_is_caught_by_timing():
    spec = {"rules": [{"match": r"^(?:a|a)*b"}, {"match": r"status=sent"}]}       # alternation, not nesting: lint passes
    assert pattern.lint_pattern(spec["rules"][0]["match"]) is None
    slow = pattern.slow_rules(spec, ["a" * 18])            # about 0.02 s a line: over budget within the first lines
    assert [i for i, _ in slow] == [1]


def test_registry_loads_pattern_feeds_after_python_ones_and_routes_them(tmp_path, monkeypatch):
    write(tmp_path, GOOD)
    write(tmp_path, GOOD.replace('name   = "postfix"', 'name   = "sshd"'), name="sshd")     # name taken: skipped
    monkeypatch.setenv("ALM_FEED_DIRS", str(tmp_path))
    monkeypatch.setenv("ALM_FEEDS_JSON", str(tmp_path / "absent.json"))
    feed.reset()
    try:
        f = feed.get("postfix")
        assert (f.kind, f.family, f.match) == ("pattern", "mail", {"identifier": "postfix/*"})
        assert feed.get("sshd").kind == "python" and any("already taken" in p for p in feed.PROBLEMS)
        from alm.follow import parse_journal
        rec = {"MESSAGE": "NOQUEUE: reject: RCPT from x[203.0.113.9]: 550 no", "SYSLOG_IDENTIFIER": "postfix/smtpd",
               "PRIORITY": "6", "__REALTIME_TIMESTAMP": "1800000000000000"}
        e = parse_journal(json.dumps(rec))
        assert (e.feed, e.level, e.t, e.message) == ("postfix", "warn", 1800000000.0, "rejected mail from 203.0.113.9 (550)")
    finally:
        feed.reset()


def test_a_collector_runs_compiled_specs_without_toml(tmp_path, monkeypatch):
    p = write(tmp_path, GOOD.replace('journal = { SYSLOG_IDENTIFIER = "postfix/*" }', 'file = "/var/log/mail.log"'))
    spec = pattern.compile_spec(pattern.load(p), str(p))
    (tmp_path / "feeds.json").write_text(json.dumps({"feeds": [spec]}))
    monkeypatch.setenv("ALM_FEEDS_JSON", str(tmp_path / "feeds.json"))
    monkeypatch.setenv("ALM_FEED_DIRS", "")
    feed.reset()
    try:
        assert "postfix" in feed.file_feeds()
        e = feed.get("postfix").line_parser()("NOQUEUE: reject: RCPT from x[203.0.113.9]: 550 no\n", Context())
        assert e.kind == "feed:postfix:0" and e.probe
    finally:
        feed.reset()


def test_syslog_time_from_the_line_with_the_host_offset():
    spec = pattern.compile_spec({
        "name": "app", "title": "An app", "family": "app", "about": "A test feed with its own time stamps.",
        "source": {"file": "/var/log/app.log", "time": {"group": "ts", "format": "%Y-%m-%d %H:%M:%S", "zone": "host"}},
        "rule": [{"match": r"^(?P<ts>\S+ \S+) ERROR (?P<what>.*)", "level": "error", "say": "{what}",
                  "what": "The app reported an error.", "why": "Something it depends on failed."}],
        "sample": [{"line": "x", "expect": {"level": "error", "message": "x"}}]})
    run = pattern.Runner(spec)
    e = run.entry("2027-01-15 08:00:00 ERROR disk full", Context(tz_offset=3600))
    import calendar
    assert e.t == float(calendar.timegm((2027, 1, 15, 8, 0, 0, 0, 0, 0)) - 3600)     # host at UTC+1
    assert "ts" not in e.fields and e.message == "disk full"
    assert run.entry("2027-01-15 08:00:00 ERROR x", Context()).t is None                # offset unknown: arrival time


def test_a_caught_pattern_feed_entry_is_explained_by_its_rule(tmp_path, monkeypatch):
    write(tmp_path, GOOD)
    monkeypatch.setenv("ALM_FEED_DIRS", str(tmp_path))
    monkeypatch.setenv("ALM_FEEDS_JSON", str(tmp_path / "absent.json"))
    feed.reset()
    try:
        from alm.engine import RainEngine
        from alm.follow import parse_journal
        e = RainEngine(mock=False)
        rec = {"MESSAGE": "NOQUEUE: reject: RCPT from x[203.0.113.9]: 550 no", "SYSLOG_IDENTIFIER": "postfix/smtpd", "PRIORITY": "6"}
        s = e.ingest_entry(parse_journal(json.dumps(rec)))
        ex = e.explain(s)
        assert ex["found"] and ex["sig"] == "feed:postfix:0" and ex["category"] == "Mail" and ex["by"] == "feed"
        assert ex["what"].startswith("The mail server refused")
        from alm.explain import lookup_kind
        assert lookup_kind("feed:postfix:9") is None and lookup_kind("nonsense") is None and lookup_kind("feed:nope:0") is None
    finally:
        feed.reset()
