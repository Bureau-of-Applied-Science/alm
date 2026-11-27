"""alm/sanitize.py: checking text for real addresses and names, and rewriting real log samples."""
from alm.sanitize import Sanitizer, denied, leaks


def test_leaks_media_strict_samples_allow_private():
    text = "from 8.8.8.8 and 10.0.0.2 and 198.51.100.7 and 2a06:4880::62 and ::1"
    assert leaks(text) == ["8.8.8.8", "10.0.0.2", "2a06:4880::62", "::1"]
    assert leaks(text, allow_non_global=True) == ["8.8.8.8", "2a06:4880::62"]
    assert leaks("Chrome/120.0.0.0 at 12:05:29 port 8080") == []


def test_denied_words():
    assert denied("path /home/someone/x") == "/home/"
    assert denied("plain words", words=["secretbox"]) is None
    assert denied("on SecretBox today", words=["secretbox"], generic=False) == "SecretBox"


def test_addresses_map_consistently_and_private_ones_stay():
    s = Sanitizer(words=[], hostname="nowhere")
    a = s.line("Invalid user admin from 8.8.8.8 port 1")
    b = s.line("found 8.8.8.8 again, and 1.1.1.1, and 10.0.0.5, and 203.0.113.9")
    assert a == "Invalid user admin from 192.0.2.10 port 1"                    # attacker guesses are kept
    assert b == "found 192.0.2.10 again, and 192.0.2.11, and 10.0.0.5, and 203.0.113.9"
    assert s.line("SRC=2a06:4880::62 DST=2001:db8::1") == "SRC=2001:db8::10 DST=2001:db8::1"
    assert leaks(a + b, allow_non_global=True) == []


def test_users_hosts_emails_and_words():
    s = Sanitizer(words=["acme"], hostname="atlas")
    assert s.line("Accepted publickey for jdoe from 10.0.0.2 port 5 ssh2") == "Accepted publickey for user1 from 10.0.0.2 port 5 ssh2"
    assert s.line("pam_unix(sshd:session): session opened for user jdoe(uid=1000) by (uid=0)") == \
        "pam_unix(sshd:session): session opened for user user1(uid=1000) by (uid=0)"
    assert s.line("jdoe : TTY=pts/0 ; PWD=/home/jdoe ; USER=root ; COMMAND=/usr/bin/apt") == \
        "user1 : TTY=pts/0 ; PWD=/home/user1 ; USER=root ; COMMAND=/usr/bin/apt"
    assert s.line("from=<jane.doe@acme.io> relay=mail.acme.io[8.8.4.4]") == \
        "from=<user@example.com> relay=host1.example[192.0.2.10]"
    assert s.line("atlas sshd[1]: started on www.example.com, site.css, sshd.service") == \
        "myserver sshd[1]: started on www.example.com, site.css, sshd.service"
    assert s.line("ACME corp") == "redacted corp"
    assert "users" in s.summary()
