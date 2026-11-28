import asyncio
import json

import pytest

from alm.engine import RainEngine
from alm.feeds.plain import parse_line
from alm.follow import parse_journal, tail_file
from conftest import _REAL_SLEEP, cancel_and_reap  # noqa: E402


def parts(e):
    """An entry as the tuple these tests were written against."""
    return (e.level, e.source, e.message, e.t)


def test_parse_plain():
    assert parse_line("[12:00:01] ERROR pm2:web db down") == ("error", "pm2:web", "db down", "12:00:01")


def test_parse_json_and_aliases():
    line = json.dumps({"level": "WARNING", "source": "x", "message": "m"})
    assert parse_line(line)[:3] == ("warn", "x", "m")


def test_parse_garbage_is_info():
    assert parse_line("whatever this is")[:3] == ("info", "log", "whatever this is")
    assert parse_line("{broken json")[0] == "info"
    assert parse_line("NOTALEVEL foo bar baz")[0] == "info"


def test_parse_journal():
    rec = json.dumps({"MESSAGE": "disk failing", "PRIORITY": "3", "SYSLOG_IDENTIFIER": "kernel", "__REALTIME_TIMESTAMP": "1700000000000000"})
    level, src, msg, ts = parts(parse_journal(rec))
    assert (level, src, msg) == ("error", "kernel", "disk failing") and ts == 1700000000.0
    assert parse_journal(json.dumps({"MESSAGE": list(b"bytes ok"), "PRIORITY": "7"})).level == "debug"
    assert parse_journal(json.dumps({"PRIORITY": "3"})) is None
    assert parse_journal("not json") is None


async def test_tail_file_follows_appends_and_truncation(tmp_path):
    p = tmp_path / "a.log"
    p.write_text("[01:00:00] ERROR old line before start\n")
    e = RainEngine(mock=False)
    t = asyncio.create_task(tail_file(e, str(p)))
    await asyncio.sleep(0.4)
    assert not e.streams                       # starts at end of file
    with open(p, "a") as f:
        f.write("[01:00:01] ERROR s first\n[01:00:02] ERROR s sec")   # second line incomplete
    await asyncio.sleep(0.5)
    assert [s.message for s in e.streams] == ["first"]
    with open(p, "a") as f:
        f.write("ond\n")
    await asyncio.sleep(0.5)
    assert [s.message for s in e.streams] == ["first", "second"]
    p.write_text("[01:00:03] ERROR s after truncate\n")
    await asyncio.sleep(0.5)
    assert e.streams[-1].message == "after truncate"
    await cancel_and_reap(t)


# ---- remote-source parsers, using line shapes sampled from a real Ubuntu server ----
from alm.feeds.caddy import CaddyFold, parse_caddy  # noqa: E402
from alm.feeds.fail2ban import parse_fail2ban  # noqa: E402
from alm.feeds.ufw import parse_ufw  # noqa: E402
from alm.follow import follow_command  # noqa: E402

UFW_LINE = ("[1014917.941508] [UFW BLOCK] IN=ens3 OUT= MAC=fa:16 SRC=45.33.32.156 DST=1.1.1.1 LEN=60 "
            "PROTO=TCP SPT=26200 DPT=5432 WINDOW=38898 RES=0x00 SYN URGP=0")


def test_parse_ufw():
    assert parse_ufw(UFW_LINE) == ("info", "ufw", "block TCP 45.33.32.156 -> :5432")
    assert parse_ufw("[UFW BLOCK] SRC=1.2.3.4 PROTO=ICMP")[2] == "block ICMP 1.2.3.4"
    assert parse_ufw("unrelated kernel message") is None


def test_kernel_ufw_in_journal_becomes_ufw_source():
    rec = json.dumps({"MESSAGE": UFW_LINE, "SYSLOG_IDENTIFIER": "kernel", "PRIORITY": "6"})
    assert parts(parse_journal(rec))[:3] == ("info", "ufw", "block TCP 45.33.32.156 -> :5432")


def test_sshd_probing_is_bumped_to_warn_but_logins_are_not():
    def lvl(msg):
        return parse_journal(json.dumps({"MESSAGE": msg, "SYSLOG_IDENTIFIER": "sshd", "PRIORITY": "6"})).level
    assert lvl("Invalid user admin from 1.2.3.4 port 5555") == "warn"
    assert lvl("Failed password for root from 1.2.3.4 port 5555 ssh2") == "warn"
    assert lvl("Accepted publickey for ubuntu from 10.0.0.2 port 4 ssh2") == "info"


def test_parse_fail2ban():
    found = "2026-10-29 23:40:24,056 fail2ban.filter         [3731]: INFO    [sshd] Found 45.33.32.157 - 2026-10-29 23:40:23"
    ban = "2026-10-29 23:41:00,000 fail2ban.actions        [3731]: NOTICE  [sshd] Ban 45.33.32.157"
    unban = "2026-10-29 23:51:00,000 fail2ban.actions        [3731]: NOTICE  [sshd] Unban 45.33.32.157"
    assert parse_fail2ban(found) == ("warn", "f2b:sshd", "found 45.33.32.157", None)
    assert parse_fail2ban(ban)[0] == "error" and parse_fail2ban(unban)[0] == "info"
    assert parse_fail2ban("2026-10-29 fail2ban.server [1]: INFO    Jail 'sshd' started") is None


def test_parse_caddy():
    SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 13_2_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/13.0.3 Mobile/15E148 Safari/604.1"
    GPT = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; GPTBot/1.4; +https://openai.com/gptbot)"

    def line(status, uri="/x", ua="curl/7.88.1", method="GET", ctype=None):
        return json.dumps({"ts": 1793314106.38, "msg": "handled request", "status": status,
                           "resp_headers": {"Content-Type": [ctype] if ctype else []},
                           "request": {"method": method, "host": "example.com", "uri": uri, "client_ip": "9.9.9.9",
                                       "headers": {"User-Agent": [ua]}}})
    assert parse_caddy(line(200))[0] == "info"
    assert parse_caddy(line(404, "/wp-login.php"))[0] == "warn"
    lvl, src, msg, ts = parse_caddy(line(502))
    assert (lvl, src, ts) == ("error", "caddy", 1793314106.38) and msg == "curl requested /x (502) from 9.9.9.9"
    assert parse_caddy(line(200, "/", SAFARI))[2] == "Safari on iPhone viewed / from 9.9.9.9"
    assert parse_caddy(line(200, "/fonts/a.woff2", GPT))[2] == "GPTBot loaded /fonts/a.woff2 from 9.9.9.9"
    assert parse_caddy(line(200, "/dl", ctype="image/png"))[2] == "curl loaded /dl from 9.9.9.9"
    assert parse_caddy(line(404, "/.env.bak"))[2] == "curl probed /.env.bak (404) from 9.9.9.9"
    assert parse_caddy(line(200, "/.well-known/security.txt"))[2].startswith("curl viewed")
    assert parse_caddy(line(308, "/", SAFARI))[2] == "Safari on iPhone was redirected at / (308) from 9.9.9.9"
    assert parse_caddy(line(304, "/a.css"))[2] == "curl loaded /a.css (cached) from 9.9.9.9"
    assert parse_caddy(line(401, "/api", method="POST"))[2] == "curl sent POST to /api (401) from 9.9.9.9"
    assert parse_caddy(line(200, "/", ua=""))[2].startswith("a client with no User-Agent viewed")
    assert len(parse_caddy(line(404, "/" + "a" * 300))[2]) < 120
    assert parse_caddy(json.dumps({"msg": "no request here"})) is None
    assert parse_caddy("not json") is None


def test_caddy_fold_folds_assets_into_the_page_view():
    def line(ts, uri, ip="9.9.9.9", ua="Mozilla/5.0 (iPhone; CPU iPhone OS 13_2_3 like Mac OS X) Safari/604.1"):
        return json.dumps({"ts": ts, "status": 200, "resp_headers": {}, "request": {
            "method": "GET", "uri": uri, "client_ip": ip, "headers": {"User-Agent": [ua]}}})
    f = CaddyFold()
    assert not f(line(100, "/")).quiet                       # the view shows
    assert f(line(100.5, "/a.css")).quiet                    # its assets fold
    assert f(line(109, "/b.woff2")).quiet                    # window slides while assets arrive
    assert not f(line(120, "/c.png")).quiet                  # gap too long: shows again
    assert not f(line(100.6, "/a.css", ip="8.8.8.8")).quiet  # other visitor, no view: shows
    assert not f(line(101, "/a.css", ua="curl/8")).quiet     # same IP, other client: shows
    assert f("not json") is None


async def test_follow_command_ingests_then_announces_loss_and_restarts(monkeypatch):
    from alm import follow
    e = RainEngine(mock=False)
    monkeypatch.setattr(follow.asyncio, "sleep", _fast_sleep(follow.asyncio.sleep))
    runs = []

    parse = lambda ln: ("error", "t", ln.strip(), None) if ln.strip() else None
    t = asyncio.create_task(follow_command(e, ["sh", "-c", "echo hello; echo world"], parse, "fake host"))
    for _ in range(100):
        await asyncio.sleep(0.02)
        msgs = [s.message for s in e.streams]
        if "lost fake host, retrying" in msgs and msgs.count("hello") >= 2:
            break
    await cancel_and_reap(t)
    msgs = [s.message for s in e.streams]
    assert msgs[:2] == ["hello", "world"]
    assert "lost fake host, retrying" in msgs
    assert msgs.count("hello") >= 2                    # it restarted


async def test_follow_command_records_history_only_records_without_displaying(monkeypatch):
    e = RainEngine(mock=False)
    seen = []
    e.record_entry = lambda en: seen.append((en.level, en.source, en.message, en.t, en.quiet))
    from alm.entry import Entry
    parse = lambda ln: Entry("info", "t", ln.strip(), None, quiet=True) if ln.strip() else None
    t = asyncio.create_task(follow_command(e, ["sh", "-c", "echo quiet; exec sleep 5"], parse, "h"))
    for _ in range(100):
        await asyncio.sleep(0.02)
        if seen:
            break
    await cancel_and_reap(t)
    assert seen == [("info", "t", "quiet", None, True)] and not any(s.message == "quiet" for s in e.streams)


async def test_follow_command_survives_missing_binary(monkeypatch):
    from alm import follow
    e = RainEngine(mock=False)
    monkeypatch.setattr(follow.asyncio, "sleep", _fast_sleep(follow.asyncio.sleep))
    t = asyncio.create_task(follow_command(e, ["definitely-not-a-command-xyz"], lambda l: None, "ghost"))
    for _ in range(250):
        if e.streams:
            break
        await _REAL_SLEEP(0.02)
    await cancel_and_reap(t)
    assert [s.message for s in e.streams][:1] == ["lost ghost, retrying"]


def _fast_sleep(real):
    async def sleep(d):
        await real(min(d, 0.02))
    return sleep


async def test_follow_command_terminates_its_child_when_cancelled():
    import os
    from alm import follow
    pids = []
    real = asyncio.create_subprocess_exec

    async def spy(*a, **kw):
        p = await real(*a, **kw)
        pids.append(p.pid)
        return p

    e = RainEngine(mock=False)
    orig = follow.asyncio.create_subprocess_exec
    follow.asyncio.create_subprocess_exec = spy
    try:
        t = asyncio.create_task(follow_command(e, ["sleep", "60"], lambda l: None, "sleeper"))
        await asyncio.sleep(0.3)
        assert pids and _alive(pids[0])
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    finally:
        follow.asyncio.create_subprocess_exec = orig
    for _ in range(20):
        if not _alive(pids[0]):
            break
        await asyncio.sleep(0.1)
    assert not _alive(pids[0]), "child outlived the cancelled follower"


def _alive(pid: int) -> bool:
    import os
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(")")[-1].split()[0] != "Z"       # a zombie is not alive
    except FileNotFoundError:
        return False


def test_caddy_own_log_becomes_a_short_line_not_raw_json():
    from alm.feeds.caddy import caddy_service
    raw = ('{"level":"info","ts":1793366272.66,"logger":"tls.renew","msg":"renewing certificate",'
           '"identifier":"sc.example.com","remaining":2597511.3}')
    assert caddy_service(raw) == ("info", "tls.renew: renewing certificate · sc.example.com")
    warn = ('{"level":"warn","logger":"http.handlers.reverse_proxy","msg":"aborting with incomplete response",'
            '"upstream":"localhost:3000","request":{"remote_ip":"1.2.3.4","client_ip":"1.2.3.4","method":"GET","host":"a.example","uri":"/x"}}')
    level, line = caddy_service(warn)
    assert level == "warn" and line == "reverse_proxy: aborting with incomplete response · GET a.example/x from 1.2.3.4"
    assert caddy_service("Safari viewed / from 1.2.3.4") is None and caddy_service('{"no":"msg"}') is None


def test_journal_record_from_caddy_is_rendered():
    rec = {"MESSAGE": '{"level":"error","logger":"tls","msg":"boom","error":"x failed"}', "SYSLOG_IDENTIFIER": "caddy", "PRIORITY": "6"}
    assert parts(parse_journal(json.dumps(rec))) == ("error", "caddy", "tls: boom · x failed", None)


def test_caddy_access_line_arriving_via_the_journal_is_a_sentence():
    access = {"level": "info", "ts": 1793411226.4, "logger": "http.log.access", "msg": "handled request", "status": 404,
              "request": {"remote_ip": "1.2.3.4", "client_ip": "1.2.3.4", "method": "GET", "host": "x.example", "uri": "/.env",
                          "headers": {"User-Agent": ["curl/8.0"]}}}
    rec = {"MESSAGE": json.dumps(access), "SYSLOG_IDENTIFIER": "caddy", "PRIORITY": "6"}
    level, source, msg, _ = parts(parse_journal(json.dumps(rec)))
    assert (level, source) == ("warn", "caddy") and msg.endswith("probed /.env (404) from 1.2.3.4") and "{" not in msg




def _journal_line(i, cursor, age=3600):
    import time as _t
    return json.dumps({"MESSAGE": f"m{i}", "PRIORITY": "4", "SYSLOG_IDENTIFIER": "x", "__CURSOR": cursor,
                       "__REALTIME_TIMESTAMP": str(int((_t.time() - age) * 1e6))})


async def test_journal_sync_records_old_entries_shows_fresh_ones_and_stores_the_cursor(monkeypatch):
    from alm import follow
    from alm.history import History
    e = RainEngine(mock=False, history=History(":memory:"))
    old, fresh = _journal_line(1, "c1"), _journal_line(2, "c2", age=1)
    script = f"printf '%s\\n%s\\n' '{old}' '{fresh}'"
    monkeypatch.setattr(follow.asyncio, "sleep", _fast_sleep(follow.asyncio.sleep))
    t = asyncio.create_task(follow.follow_command(e, ["sh", "-c", script], parse_journal, "h",
                                                key="k", cursor_of=follow.journal_cursor))
    for _ in range(250):
        if e.history.get_cursor("k") == "c2" and "m2" in [s.message for s in e.streams]:
            break
        await _REAL_SLEEP(0.02)
    await cancel_and_reap(t)
    assert e.history.get_cursor("k") == "c2"
    assert e.history.count() >= 2
    msgs = [s.message for s in e.streams]
    assert "m2" in msgs and "m1" not in msgs          # the night's backlog is history, not rain


async def test_follow_command_passes_the_stored_cursor_to_each_restart(monkeypatch):
    from alm import follow
    from alm.history import History
    e = RainEngine(mock=False, history=History(":memory:"))
    e.history.set_cursor("k", "start")
    seen = []

    def build(cur):
        seen.append(cur)
        return ["sh", "-c", f"echo '{_journal_line(len(seen), f'c{len(seen)}')}'"]
    monkeypatch.setattr(follow.asyncio, "sleep", _fast_sleep(follow.asyncio.sleep))
    t = asyncio.create_task(follow.follow_command(e, build, parse_journal, "h", key="k", cursor_of=follow.journal_cursor))
    for _ in range(200):
        if len(seen) >= 3:
            break
        await asyncio.sleep(0.01)
    await cancel_and_reap(t)
    assert seen[:3] == ["start", "c1", "c2"]


async def test_a_cursor_the_journal_rejects_is_dropped(monkeypatch):
    from alm import follow
    from alm.history import History
    e = RainEngine(mock=False, history=History(":memory:"))
    e.history.set_cursor("k", "gone")
    monkeypatch.setattr(follow.asyncio, "sleep", _fast_sleep(follow.asyncio.sleep))
    t = asyncio.create_task(follow.follow_command(e, ["sh", "-c", "exit 1"], parse_journal, "h",
                                                key="k", cursor_of=follow.journal_cursor))
    for _ in range(250):                    # asyncio.sleep is patched short here, so wait on the condition itself
        if e.history.get_cursor("k") is None:
            break
        await _REAL_SLEEP(0.02)
    await cancel_and_reap(t)
    assert e.history.get_cursor("k") is None


async def test_time_resume_skips_what_history_already_has(monkeypatch):
    import time as _t
    from alm import follow
    from alm.history import History
    e = RainEngine(mock=False, history=History(":memory:"))
    now = _t.time()
    e.history.set_cursor("k", repr(now - 5000))
    recs = {"a": ("info", "x", "a", now - 9000), "b": ("info", "x", "b", now - 4000)}
    monkeypatch.setattr(follow.asyncio, "sleep", _fast_sleep(follow.asyncio.sleep))
    t = asyncio.create_task(follow.follow_command(e, ["sh", "-c", "echo a; echo b; exec sleep 5"], lambda l: recs[l.strip()],
                                                "h", key="k", cursor_of=follow.time_cursor, resume="time"))
    for _ in range(250):
        if e.history.get_cursor("k") == repr(now - 4000):
            break
        await _REAL_SLEEP(0.02)
    await cancel_and_reap(t)
    assert [r[3] for r in e.history.rows(0, now + 1)] == ["b"]
    assert float(e.history.get_cursor("k")) == now - 4000


def test_fail2ban_gets_real_epochs_once_the_server_offset_is_known():
    import calendar
    from alm.entry import Context
    from alm.feed import get
    f, ctx = get("fail2ban"), Context()
    p = f.line_parser()
    line = "2026-11-01 00:12:33,809 fail2ban.filter [1]: INFO    [sshd] Found 213.177.179.52 - 2026-11-01 00:12:33"
    assert p(line, ctx).t is None and not f.is_timed(ctx)
    ctx.tz_offset = -6 * 3600                  # server at UTC-6
    assert f.is_timed(ctx)
    assert p(line, ctx).t == calendar.timegm((2026, 11, 1, 0, 12, 33)) + 6 * 3600


def test_ssh_shares_one_connection_per_host():
    from alm import follow
    argv = follow.ssh_argv("myserver", "true")
    assert "ControlMaster=auto" in argv and any(a.startswith("ControlPath=") and "%C" in a for a in argv)


def test_a_plain_json_line_may_carry_fields_and_a_family():
    from alm.feeds.plain import parse
    e = parse('{"level":"warn","source":"app","message":"x","family":"web","fields":{"ip":"198.51.100.7","n":3,"b":true}}', None)
    assert e.family == "web" and dict(e.fields) == {"ip": "198.51.100.7", "n": 3}
    assert parse('{"level":"warn","source":"app","message":"x","family":"weather","fields":[1]}', None).family == "app"
