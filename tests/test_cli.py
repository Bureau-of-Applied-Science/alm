"""The `alm feed` tools (alm/cli.py), run the way a contributor runs them: `python -m alm feed ...`."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def alm(*args, env=None, cwd=ROOT):
    e = {**os.environ, **(env or {})}
    return subprocess.run([sys.executable, "-m", "alm", *args], capture_output=True, text=True, cwd=cwd, env=e, timeout=60)


@pytest.fixture
def feeds(tmp_path):
    """A feed directory holding a copy of the worked example, and nothing else."""
    d = tmp_path / "feeds"
    d.mkdir()
    for f in ("postfix.toml", "postfix.sample.log"):
        (d / f).write_text((ROOT / "feeds" / f).read_text())
    return d, {"ALM_FEED_DIRS": str(d), "ALM_FEEDS_JSON": str(tmp_path / "none.json"), "ALM_MEDIA_DENY": ""}


def test_every_shipped_pattern_feed_passes_its_check():
    for p in sorted((ROOT / "feeds").glob("*.toml")):
        r = alm("feed", "check", str(p), env={"ALM_MEDIA_DENY": ""})
        assert r.returncode == 0, r.stdout + r.stderr


def test_list_shows_python_and_pattern_feeds(feeds):
    _, env = feeds
    out = alm("feed", "list", env=env).stdout
    assert "postfix   mail      pattern  journal postfix/*" in out and "sshd" in out and "caddy" in out


def test_check_fails_on_a_rule_no_sample_exercises(feeds):
    d, env = feeds
    text = (d / "postfix.toml").read_text().replace("[otherwise]", '''[[rule]]
match = 'never matches anything (?P<ip>x)'
level = "info"
say   = "nothing"
what  = "A rule written for a line that is not in the sample."
why   = "So the check must say it is untested."

[otherwise]''')
    (d / "postfix.toml").write_text(text)
    r = alm("feed", "check", "postfix", env=env)
    assert r.returncode == 1 and "rule 9: no sample line exercises it" in r.stdout


def test_check_fails_on_a_real_address_and_on_a_denied_word(feeds):
    d, env = feeds
    (d / "postfix.sample.log").write_text((d / "postfix.sample.log").read_text() + "connect from unknown[8.8.8.8]\n")
    r = alm("feed", "check", "postfix", env={**env, "ALM_MEDIA_DENY": "zen.example.org"})
    assert r.returncode == 1
    assert "8.8.8.8 is a real global address" in r.stdout and "'zen.example.org'" in r.stdout


def test_check_reports_a_wrong_expectation_precisely(feeds):
    d, env = feeds
    (d / "postfix.toml").write_text((d / "postfix.toml").read_text().replace(
        'message = "rejected mail from 203.0.113.9 (554)"', 'message = "rejected mail from 203.0.113.9"'))
    r = alm("feed", "check", "postfix", env=env)
    assert r.returncode == 1 and "sample 1: message is 'rejected mail from 203.0.113.9 (554)', expected 'rejected mail from 203.0.113.9'" in r.stdout


def test_check_refuses_a_journal_identifier_a_python_feed_owns(feeds):
    d, env = feeds
    (d / "postfix.toml").write_text((d / "postfix.toml").read_text().replace('"postfix/*"', '"sshd"'))
    r = alm("feed", "check", "postfix", env=env)
    assert r.returncode == 1 and "already handled by the Python feed 'sshd'" in r.stdout


def test_compile_gates_and_writes_what_a_collector_runs(feeds, tmp_path):
    d, env = feeds
    out = tmp_path / "feeds.json"
    r = alm("feed", "compile", "--out", str(out), env=env)
    assert r.returncode == 0, r.stderr
    doc = json.loads(out.read_text())
    assert [f["name"] for f in doc["feeds"]] == ["postfix"] and len(doc["feeds"][0]["rev"]) == 6
    (d / "postfix.toml").write_text((d / "postfix.toml").read_text().replace('family = "mail"', 'family = "post"'))
    r = alm("feed", "compile", "--out", str(out), env=env)
    assert r.returncode == 1 and "not compiled" in r.stderr


def test_sample_sanitises_a_real_log(tmp_path):
    raw = tmp_path / "mail.log"
    raw.write_text("NOQUEUE: reject: RCPT from unknown[8.8.8.8]: 554 from=<jane@acme.io>\n"
                   "connect from unknown[8.8.8.8]\n")
    r = alm("feed", "sample", str(raw), "--words", "acme")
    assert r.returncode == 0
    assert r.stdout.splitlines() == ["NOQUEUE: reject: RCPT from unknown[192.0.2.10]: 554 from=<user@example.com>",
                                     "connect from unknown[192.0.2.10]"]
    assert "1 addresses" in r.stderr and "Read the result" in r.stderr


def test_new_starts_from_an_existing_feed(feeds):
    d, env = feeds
    r = alm("feed", "new", "exim", "--from", "postfix", env=env)
    assert r.returncode == 0 and (d / "exim.toml").read_text().startswith("# The worked example")
    assert 'name   = "exim"' in (d / "exim.toml").read_text() and (d / "exim.sample.log").is_file()
