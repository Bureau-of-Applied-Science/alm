"""Signatures and explanation lookup (explain.py)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from alm.explain import fill, lookup, private, problems, signature
from alm.history import History
from alm.engine import RainEngine


def test_signature_collapses_addresses_numbers_and_users():
    a = signature("ufw", "block TCP 147.185.133.145 -> :802")
    b = signature("ufw", "block TCP 8.8.4.4 -> :22222")
    assert a[0] == b[0] == "ufw|block TCP <ip> -> :<n>"
    assert a[1] == {"ip": "147.185.133.145", "n": "802"}
    sig, params = signature("sshd", "Invalid user admin from 1.2.3.4 port 5555")
    assert sig == "sshd|Invalid user <user> from <ip> port <n>" and params["user"] == "admin"
    assert signature("sshd", "Received disconnect from 1.2.3.4 port 62584:11: Bye Bye [preauth]")[0] == \
        "sshd|Received disconnect from <ip> port <n>:<n>: Bye Bye [preauth]"       # port:code is not an IPv6 address


def test_caddy_sentences_keep_the_verb_and_status_but_not_the_visitor_or_path():
    sig, params = signature("caddy", "Safari on iPhone probed /.env (404) from 1.2.3.4")
    assert sig == "caddy|<who> probed <path> (404) from <ip>"
    assert params == {"who": "Safari on iPhone", "path": "/.env", "ip": "1.2.3.4", "status": "404"}
    assert signature("caddy", "curl viewed / from 9.9.9.9")[0] == "caddy|<who> viewed <path> from <ip>"


def test_sudo_commands_share_one_signature():
    sig, params = signature("sudo", "  ubuntu : PWD=/home/ubuntu ; USER=root ; COMMAND=/usr/bin/true")
    assert sig == "sudo|<user> ran a command as <as>" and params["cmd"] == "/usr/bin/true"


def test_fill_leaves_a_question_mark_for_an_unknown_name():
    assert fill("{ip} on {n} and {nope}", {"ip": "1.2.3.4", "n": "22"}) == "1.2.3.4 on 22 and ?"


def test_lookup_fills_the_stored_text_and_reports_a_miss():
    h = History(":memory:")
    sig, _ = signature("ufw", "block TCP 1.1.1.1 -> :1")
    h.put_explanation(sig, "ufw", "Firewall", "Blocked port {n}", "From {ip}.", "Because.")
    got = lookup(h, "ufw", "block TCP 5.6.7.8 -> :443")
    assert got["found"] and got["title"] == "Blocked port 443" and got["what"] == "From 5.6.7.8."
    miss = lookup(h, "ufw", "something never seen")
    assert miss["found"] is False and miss["sig"].startswith("ufw|")
    assert lookup(None, "ufw", "block TCP 1.1.1.1 -> :1")["found"] is False


def test_the_explanations_table_survives_pruning(tmp_path):
    h = History(tmp_path / "h.db", keep_s=10)
    h.put_explanation("s|x", "s", "Cat", "T", "W", "Y")
    h.add(1, "info", "s", "old"); h.prune(10_000)
    assert h.count() == 0 and h.explanation("s|x")["title"] == "T"


def test_engine_explains_a_caught_stream():
    h = History(":memory:")
    h.put_explanation("mock|hello <n>", "mock", "Test", "Hi {n}", "w", "y")
    e = RainEngine(history=h)
    e.ingest("info", "mock", "hello 42")
    s = e.streams[-1]
    assert e.explain(s)["title"] == "Hi 42"


ROOT = Path(__file__).parent.parent
KNOWN = json.loads((Path(__file__).parent.parent / "knowledge" / "explanations.json").read_text())


def test_the_shipped_explanations_are_complete_fit_the_view_and_are_public():
    seen = set()
    for r in KNOWN:
        assert problems(r) == [], r["sig"]
        assert private(r, []) is None, r["sig"]
        assert r["sig"] not in seen
        seen.add(r["sig"])


def test_problems_says_what_is_wrong():
    r = dict(sig="x|a", source="x", category="System", title="t", what="w {ip}", why="y")
    assert problems(r, {"ip"}) == []
    assert "limit 120" in problems({**r, "what": "w" * 121})[0]
    assert "category" in problems({**r, "category": "Nope"})[0]
    assert "placeholder" in problems(r, set())[0]
    assert "missing why" in problems({**r, "why": ""})[0]


def test_private_records_stay_out_of_the_public_catalogue():
    r = dict(sig="x|a", source="x", category="System", title="t", what="w", why="y", by="claude")
    assert private(r, ["myhost"]) is None
    assert private({**r, "why": "on 192.168.1.4 and 203.0.113.5"}, []) is None
    assert private({**r, "by": "local"}, [])
    assert "MyHost" in private({**r, "what": "MyHost said so"}, ["myhost"])
    assert "address" in private({**r, "sig": 'x|"TAG_8.8.8.8_22"'}, [])
    assert "address" in private({**r, "why": "from 2606:4700::1111 again"}, [])
    assert private({**r, "what": "in /home/someone/x"}, [])


def test_signatures_hide_what_varies_between_hosts_and_containers():
    assert signature("alm", "lost box1 collector, retrying")[0] == "alm|lost <host> collector, retrying"
    assert signature("alm", "box1 collector is back")[0] == "alm|<host> collector is back"
    assert signature("alm", "lost box1 journal, retrying")[0] == "alm|lost <host> journal, retrying"
    sig, p = signature("alm", "lost box1:/var/log/a.log, retrying")
    assert sig == "alm|lost <host>:<path>, retrying" and p["path"] == "/var/log/a.log"
    sig, p = signature("sshd", 'invalid protocol identifier "MGLNDD_8.8.8.8_22"')
    assert sig == 'sshd|invalid protocol identifier "MGLNDD_<ip>_<n>"' and p["ip"] == "8.8.8.8"
    assert signature("systemd-networkd", "veth0a1b2c3: Link UP")[0] == "systemd-networkd|<veth>: Link UP"
    assert signature("tailscaled", "control: RegisterReq: onode=[AbCdE] node=[fGhIj] fup=true nks=false")[0] == \
        "tailscaled|control: RegisterReq: onode=[<key>] node=[<key>] fup=true nks=false"
    sig, p = signature("sudo", "pam_unix(sudo:session): session opened for user root(uid=0) by alice(uid=1000)")
    assert "alice" not in sig and p["by"] == "alice"


def test_long_values_are_cut_when_filled_in():
    out = fill("ran {cmd}", {"cmd": "x" * 200})
    assert len(out) == 4 + 48 and out.endswith("\u2026")


def test_export_splits_public_from_private(tmp_path, monkeypatch):
    db, public = tmp_path / "h.db", tmp_path / "public.json"
    h = History(db)
    h.put_explanation("x|a", "x", "System", "t", "w", "y")
    h.put_explanation("x|b", "x", "System", "t", "on secretbox", "y")
    h.close()
    env = {**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "cfg"), "ALM_MEDIA_DENY": ""}
    cmd = [sys.executable, str(ROOT / "tools" / "explain.py"), "--db", str(db), "export", str(public)]
    refused = subprocess.run(cmd, env=env, capture_output=True, text=True)
    assert refused.returncode and not public.exists()
    subprocess.run(cmd, env={**env, "ALM_MEDIA_DENY": "secretbox"}, check=True, capture_output=True)
    assert [r["sig"] for r in json.loads(public.read_text())] == ["x|a"]
    assert [r["sig"] for r in json.loads((tmp_path / "cfg" / "alm" / "explanations.json").read_text())] == ["x|b"]


def test_todo_and_import(tmp_path):
    db, f = tmp_path / "h.db", tmp_path / "new.json"
    h = History(db)
    for i in range(3):
        h.add(1000.0 + i, "info", "x", f"hello {i} from 203.0.113.5", "", {}, "app")
    h.close()
    run = lambda *a: subprocess.run([sys.executable, str(ROOT / "tools" / "explain.py"), "--db", str(db), *a],
                                    capture_output=True, text=True)
    out = run("todo").stdout.splitlines()
    row = json.loads(out[1])
    assert row["source"] == "x" and set(row["params"]) == {"n", "ip"}
    rec = dict(sig=row["sig"], source="x", category="System", title="t", what="{ip} {nope}", why="y")
    f.write_text(json.dumps([rec]))
    bad = run("import", str(f))
    assert bad.returncode and "nope" in bad.stderr
    f.write_text(json.dumps([{**rec, "what": "{ip}"}]))
    assert run("import", str(f)).returncode == 0
    assert run("todo").stdout.startswith("3 of 3 entries explained")


def test_caddy_service_lines_share_a_signature_across_subjects():
    a = signature("caddy", "tls.renew: renewing certificate · sc.example.com")
    b = signature("caddy", "tls.renew: renewing certificate · other.example.org")
    assert a[0] == b[0] == "caddy|tls.renew: renewing certificate" and a[1] == {"subject": "sc.example.com"}


def test_load_catalogue_fills_a_fresh_database_and_never_overwrites(tmp_path):
    from alm.explain import load_catalogue
    from alm.history import History
    h = History(":memory:")
    first = load_catalogue(h)
    assert first == len(KNOWN) and h.explanation(KNOWN[0]["sig"])["title"] == KNOWN[0]["title"]
    h.put_explanation(KNOWN[0]["sig"], KNOWN[0]["source"], "Mine", "edited", "w", "y", by="me")
    assert load_catalogue(h) == 0 and h.explanation(KNOWN[0]["sig"])["title"] == "edited"
    assert load_catalogue(None) == 0 and load_catalogue(h, tmp_path / "missing.json") == 0
