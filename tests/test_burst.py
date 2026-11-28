import pytest

from alm.burst import BurstDetector
from alm.feed import infer
from alm.engine import RainEngine


def ufw(ip, port):
    return ("info", "ufw", f"block TCP {ip} -> :{port}")


def feed(d, t0, n, ip="45.33.32.156", gap=1.0, port=lambda i: 22):
    out = []
    for i in range(n):
        r = d.observe(t0 + i * gap, infer(*ufw(ip, port(i))))
        if r:
            out.append((i, r))
    return out


def test_alert_at_threshold_once():
    alerts = feed(BurstDetector(threshold=8), 0, 20)
    assert [i for i, _ in alerts] == [7]
    a = alerts[0][1]
    assert a.level == "error" and a.source == "alm" and "45.33.32.156 hit us 8x" in a.message
    assert a.kind == "alm:burst" and dict(a.fields) == {"ip": "45.33.32.156", "n": 8}       # a landmark (P8)


def test_port_scan_message_counts_ports():
    (_, alert), = feed(BurstDetector(threshold=8), 0, 8, port=lambda i: 1000 + i)
    msg = alert.message
    assert "8 ports" in msg and "ufw" in msg


def test_slow_trickle_never_alerts():
    assert feed(BurstDetector(threshold=8, window_s=60), 0, 30, gap=30) == []


def test_realerts_after_cooldown_and_on_escalation():
    d = BurstDetector(threshold=8, window_s=60, cooldown_s=300)
    assert len(feed(d, 0, 8)) == 1                       # first alert
    assert feed(d, 8, 10, gap=1) == []                   # same burst continuing: quiet
    assert len(feed(d, 1000, 8)) == 1                    # after cooldown: again


def test_ignores_private_and_non_probe_lines():
    d = BurstDetector(threshold=3)
    for ip in ("192.168.1.5", "10.0.0.2", "100.64.1.1", "127.0.0.1"):
        assert feed(d, 0, 10, ip=ip) == []
    for i in range(10):
        assert d.observe(i, infer("info", "sshd", "Accepted publickey for ubuntu from 45.33.32.158")) is None
        assert d.observe(i, infer("info", "caddy", "GET x -> 200 45.33.32.158")) is None


def test_sshd_and_f2b_warn_count_together():
    d = BurstDetector(threshold=4)
    seq = [("warn", "sshd", "Invalid user a from 45.33.32.157 port 1"),
           ("warn", "f2b:sshd", "found 45.33.32.157"),
           ("warn", "sshd", "Invalid user b from 45.33.32.157 port 2"),
           ("warn", "f2b:sshd", "found 45.33.32.157")]
    res = [d.observe(i, infer(*r)) for i, r in enumerate(seq)]
    assert res[:3] == [None] * 3
    assert "f2b:sshd+sshd" in res[3].message


def test_engine_emits_alert_even_when_info_is_sampled_away():
    e = RainEngine(mock=False)
    for i in range(12):
        e.ingest("info", "ufw", f"block TCP 45.33.32.156 -> :{2000 + i}")
    msgs = [s.message for s in e.streams]
    assert any("45.33.32.156 hit us" in m for m in msgs)
    assert sum(1 for s in e.streams if s.source == "ufw") < 12      # sampling really did drop some


def test_entries_from_real_feeds_drive_the_detector():
    # what the sshd and ufw feeds set (probe, ip, port) is all the detector needs; no message parsing
    import json
    from alm.follow import parse_journal
    d = BurstDetector(threshold=4)
    rec = lambda msg, ident, i: json.dumps({"MESSAGE": msg, "SYSLOG_IDENTIFIER": ident, "PRIORITY": "6",
                                             "__REALTIME_TIMESTAMP": str(1_800_000_000_000_000 + i)})
    lines = [rec(f"Invalid user u{i} from 2600:3c01::f03c:91ff:fe18:bb2f port {4000 + i}", "sshd", i) for i in range(2)]
    lines += [rec(f"[UFW BLOCK] IN=eth0 SRC=2600:3c01::f03c:91ff:fe18:bb2f DST=2001:db8::1 PROTO=TCP SPT=1 DPT={p}",
                  "kernel", 9) for p in (22, 3306)]
    out = [d.observe(i, parse_journal(ln)) for i, ln in enumerate(lines)]
    assert out[:3] == [None] * 3
    assert out[3].message == "2600:3c01::f03c:91ff:fe18:bb2f hit us 4x in 60s (2 ports, sshd+ufw)"
