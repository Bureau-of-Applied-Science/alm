#!/usr/bin/env python3
"""Characterization of ALM's parsers: what entry every corpus line becomes, so a refactor can prove it changed
nothing (docs/spec/P2a-feed-contract.md, step 1).

    .venv/bin/python tools/characterize.py write                      regenerate tests/corpus/expected/*
    .venv/bin/python tools/characterize.py run RUNNER FILE            print what the current code makes of FILE
    .venv/bin/python tools/characterize.py compare COMMIT RUNNER FILE run FILE through COMMIT's code and the
                                                                      current code, print every difference

Runners are named after how lines reach ALM: `journal` (one `journalctl -o json` record per line), `caddy`
(Caddy access log, stateful: assets fold into the page view), `fail2ban` and `fail2ban+3600` (without and with
a known host UTC offset), `plain` (remote plain files), `local` (`--tail` files), `collector` (collector stream
lines) and `burst` (`[seconds, level, source, message]` per line through the burst detector).

The corpus and its expectations were captured from the code **before** the feed refactor. The test
`tests/test_corpus.py` holds the current code to them. When the code behind a runner moves (P2a), only the
adapter functions below change, never the expectations; a change to an expectation is a behaviour change and
needs its own commit that says so.

`compare` is the private differential run: feed it real lines from your own host (never commit them):

    journalctl -o json --since -1h > /tmp/j.jsonl
    .venv/bin/python tools/characterize.py compare <commit before the refactor> journal /tmp/j.jsonl
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "tests" / "corpus"
sys.path.insert(0, str(ROOT))


def _norm(rec) -> dict | None:
    """A parser result as plain data: None, or level/source/message/t/quiet. Fields and feed are not part of
    the characterization (they did not exist when it was captured); tests/test_corpus.py checks them apart."""
    if rec is None:
        return None
    return {"level": rec.level, "source": rec.source, "message": rec.message, "t": rec.t, "quiet": rec.quiet}


# -- adapters: the only part that changes when the code behind a runner moves -------------------------------------

def _journal():
    from alm.follow import parse_journal
    return lambda line: _norm(parse_journal(line))


def _caddy():
    from alm.entry import Context
    from alm.feed import get
    fold, ctx = get("caddy").line_parser(), Context()
    return lambda line: _norm(fold(line, ctx))


def _fail2ban(offset):
    def make():
        from alm.entry import Context
        from alm.feed import get
        p, ctx = get("fail2ban").line_parser(), Context(tz_offset=offset)
        return lambda line: _norm(p(line, ctx))
    return make


def _plain():
    from alm.entry import Context
    from alm.feed import get
    p, ctx = get("plain").line_parser(), Context()
    return lambda line: _norm(p(line, ctx))


def _local():
    from alm.entry import Context
    from alm.feeds import plain
    # tail_file skips blank lines before parsing
    return lambda line: _norm(plain.parse(line, Context())) if line.strip() else None


def _collector():
    from alm.sync import parse_collector
    return lambda line: _norm(parse_collector(line))


def _burst():
    from alm.burst import BurstDetector
    from alm.feed import infer          # what the feeds set for these lines (probe, ip, port); since P2b
    b = BurstDetector()

    def run(line):
        t, level, source, message = json.loads(line)
        got = b.observe(t, infer(level, source, message))
        return None if got is None else {"level": got.level, "source": got.source, "message": got.message}
    return run


RUNNERS = {
    "journal": ("journal.jsonl", _journal),
    "caddy": ("caddy.jsonl", _caddy),
    "fail2ban": ("fail2ban.log", _fail2ban(None)),
    "fail2ban+3600": ("fail2ban.log", _fail2ban(3600)),
    "plain": ("plain.log", _plain),
    "local": ("plain.log", _local),
    "collector": ("collector.jsonl", _collector),
    "burst": ("burst.jsonl", _burst),
}


def run(runner: str, lines: list[str]) -> list[dict]:
    fn = RUNNERS[runner][1]()
    return [{"n": i, "out": fn(line)} for i, line in enumerate(lines)]


def read_lines(path: Path) -> list[str]:
    return path.read_text(errors="replace").splitlines()


def expected_path(runner: str) -> Path:
    return CORPUS / "expected" / f"{runner}.jsonl"


def cmd_write() -> None:
    (CORPUS / "expected").mkdir(exist_ok=True)
    for name, (corpus, _) in RUNNERS.items():
        rows = run(name, read_lines(CORPUS / corpus))
        expected_path(name).write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows))
        print(f"{name}: {len(rows)} lines, {sum(r['out'] is not None for r in rows)} entries")


def cmd_run(runner: str, file: str) -> None:
    for r in run(runner, read_lines(Path(file))):
        print(json.dumps(r, sort_keys=True, ensure_ascii=False))


def cmd_compare(commit: str, runner: str, file: str) -> int:
    file = str(Path(file).resolve())
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp) / "old"
        subprocess.run(["git", "-C", str(ROOT), "worktree", "add", "--detach", "-q", str(wt), commit], check=True)
        try:
            old = subprocess.run([sys.executable, str(wt / "tools" / "characterize.py"), "run", runner, file],
                                 capture_output=True, text=True, check=True, cwd=wt).stdout.splitlines()
        finally:
            subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(wt)], check=True)
    new = [json.dumps(r, sort_keys=True, ensure_ascii=False) for r in run(runner, read_lines(Path(file)))]
    lines = read_lines(Path(file))
    diffs = [(i, a, b) for i, (a, b) in enumerate(zip(old, new)) if a != b]
    if len(old) != len(new):
        print(f"line counts differ: {len(old)} before, {len(new)} now")
    for i, a, b in diffs[:50]:
        print(f"line {i}: {lines[i][:160]}\n  before: {a}\n  now:    {b}")
    print(f"{len(diffs)} difference(s) in {len(new)} lines")
    return 1 if diffs or len(old) != len(new) else 0


def main() -> int:
    a = sys.argv[1:]
    if a[:1] == ["write"]:
        cmd_write()
        return 0
    if a[:1] == ["run"] and len(a) == 3:
        cmd_run(a[1], a[2])
        return 0
    if a[:1] == ["compare"] and len(a) == 4:
        return cmd_compare(a[1], a[2], a[3])
    print(__doc__)
    return 2


if __name__ == "__main__":
    os.environ.setdefault("PYTHONHASHSEED", "0")
    sys.exit(main())
