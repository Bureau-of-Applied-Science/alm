"""The `alm` command. Today it has one group, `alm feed`, for writing and checking feeds
(docs/adding-a-feed.md). The collector and screen roles join it in P5 (docs/PLAN.md 10).

In a checkout without ALM installed, run it as `.venv/bin/python -m alm ...`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from alm.entry import LEVELS, Context

FALLTHROUGH_WARN = 0.05


def _out(msg: str = "") -> None:
    print(msg, flush=True)


def _err(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def find_feed_file(name: str) -> Path | None:
    from alm.feed import pattern_dirs
    for d in pattern_dirs():
        p = d / f"{name}.toml"
        if p.is_file():
            return p
    return None


# -- list ----------------------------------------------------------------------------------------------------------

def cmd_list(a) -> int:
    from alm import feed
    rows = []
    for name, f in sorted(feed.all_feeds().items()):
        spec = f.spec or {}
        if f.match.get("identifier"):
            where = f"journal {f.match['identifier']}" + (", file" if f.parse_line or f.state else "")
        elif spec.get("file"):
            where = f"file {spec['file']}"
        elif f.parse_line or f.state:
            where = "file (path given with --file)"
        else:
            where = "journal (anything unclaimed)"
        origin = spec.get("origin") or ("in-tree" if f.kind == "python" else "")
        rows.append((name, f.family, f.kind, where, origin, f.title))
    w = [max(len(r[i]) for r in rows) for i in range(4)]
    for r in rows:
        _out(f"{r[0]:<{w[0]}}  {r[1]:<{w[1]}}  {r[2]:<{w[2]}}  {r[3]:<{w[3]}}  {r[5]}" + (f"  ({r[4]})" if a.verbose and r[4] else ""))
    for p in feed.PROBLEMS:
        _err(f"skipped: {p}")
    return 0


# -- sample --------------------------------------------------------------------------------------------------------

def cmd_sample(a) -> int:
    from alm.sanitize import Sanitizer
    from alm.sanitize import deny_words
    s = Sanitizer(words=deny_words() + [w.strip() for w in (a.words or "").split(",") if w.strip()])
    with open(a.file, errors="replace") as f:
        for i, line in enumerate(f):
            if a.lines and i >= a.lines:
                break
            sys.stdout.write(s.line(line.rstrip("\n")) + "\n")
    _err(f"sanitised {a.file}: {s.summary()}. Read the result before you commit or share it.")
    return 0


# -- check ---------------------------------------------------------------------------------------------------------

TIMING_CHILD = """
import json, sys
from alm.pattern import slow_rules
spec, lines = json.load(sys.stdin)
print(json.dumps(slow_rules(spec, lines)))
"""


def _timing(spec: dict, lines: list[str], limit_s: float = 10.0) -> tuple[list, bool]:
    """slow_rules in a child process: a pathological pattern can hang a regular expression for ever, and only a
    process can be stopped. Returns (slow rules, timed out)."""
    try:
        r = subprocess.run([sys.executable, "-c", TIMING_CHILD], input=json.dumps([spec, lines]), text=True,
                           capture_output=True, timeout=limit_s, cwd=str(Path(__file__).resolve().parent.parent))
        return json.loads(r.stdout or "[]"), False
    except subprocess.TimeoutExpired:
        return [], True


def check_feed(path: Path, verbose: bool = True) -> list[str]:
    """Every failure for one feed file (empty when it passes). Prints the report when verbose."""
    from alm import feed, pattern
    from alm.sanitize import denied, leaks
    say = _out if verbose else (lambda *_: None)
    fails: list[str] = []
    try:
        data = pattern.load(path)
    except Exception as e:                                  # noqa: BLE001  (TOML syntax errors and the like)
        return [f"{path.name}: cannot be read as TOML: {e}"]
    errs = pattern.validate(data, path)
    if errs:
        return [str(e) for e in errs]
    spec = pattern.compile_spec(data, str(path))
    run = pattern.Runner(spec)
    ctx = Context(tz_offset=0)

    # inline samples: exact expectations
    for i, s in enumerate(data["sample"], 1):
        e = run.entry(s["line"], ctx, journal_source=spec["name"] if spec.get("journal") else None)
        exp = s["expect"]
        if e is None:
            fails.append(f"sample {i}: the line produced nothing; expected {exp.get('level')} {exp.get('message')!r}")
            continue
        got = {"level": e.level, "message": e.message, "source": e.source, **{k: v for k, v in e.fields.items()}}
        for k, v in exp.items():
            if str(got.get(k)) != str(v):
                fails.append(f"sample {i}: {k} is {got.get(k)!r}, expected {v!r}")

    # the sample file, if there is one
    sample_file = path.with_name(f"{spec['name']}.sample.log")
    sample_lines = [ln for ln in sample_file.read_text(errors="replace").splitlines() if ln.strip()] \
        if sample_file.is_file() else []
    all_lines = [s["line"] for s in data["sample"]] + sample_lines
    hits = pattern.rule_hits(spec, all_lines)
    for i, n in enumerate(hits[:-1], 1):
        if n == 0:
            fails.append(f"rule {i}: no sample line exercises it. Add a [[sample]] or lines to {sample_file.name} that it matches.")

    # nothing real may be published
    for where, text in ((path.name, path.read_text()), (sample_file.name, "\n".join(sample_lines))):
        bad = leaks(text, allow_non_global=True)
        if bad:
            fails.append(f"{where}: {bad[0]} is a real global address. Run `alm feed sample` on the raw log, or use documentation addresses.")
        d = denied(text, generic=False)
        if d:
            fails.append(f"{where}: contains {d!r}, which is on your ALM_MEDIA_DENY list.")

    # speed, in a child process
    slow, hung = _timing(spec, all_lines)
    if hung:
        fails.append("a rule did not finish on the sample within 10 s: some pattern takes exponential time. Simplify the patterns.")
    for i, dt in slow:
        fails.append(f"rule {i}: {dt:.2f} s over {pattern.TIME_LINES} sample lines (budget {pattern.TIME_BUDGET_S} s). Make the pattern more specific.")

    # a journal identifier a Python feed already claims would never reach this feed
    j = spec.get("journal")
    if j:
        from alm.entry import Entry
        python_claims = [f.name for f in feed.all_feeds().values()
                         if f.kind == "python" and f.claims_record(Entry("info", j.rstrip("*"), ""))]
        if python_claims:
            fails.append(f"source.journal: {j!r} is already handled by the Python feed {python_claims[0]!r}; this feed would never see a line.")

    # the report
    if verbose:
        say(f"{spec['name']}: {spec['title']} ({spec['family']}, {'journal ' + j if j else 'file ' + str(spec.get('file'))}), rev {spec['rev']}")
        entries = [run.entry(ln, ctx) for ln in all_lines]
        levels = Counter(e.level for e in entries if e)
        say("  levels: " + ", ".join(f"{lv} {levels.get(lv, 0)}" for lv in LEVELS))
        total = max(1, len(all_lines))
        for i, r in enumerate(spec["rules"]):
            say(f"  rule {i + 1} ({r['level']}): {hits[i]} line{'s' if hits[i] != 1 else ''}, {100 * hits[i] / total:.0f}%")
            for e in [e for e in entries if e and e.kind == f"feed:{spec['name']}:{i}"][:5]:
                say(f"      {e.message}")
        share = hits[-1] / total
        say(f"  otherwise: {hits[-1]} line{'s' if hits[-1] != 1 else ''}, {100 * share:.0f}%")
        if share > FALLTHROUGH_WARN and sample_lines:
            say(f"  warning: more than {int(FALLTHROUGH_WARN * 100)}% of the sample falls through to [otherwise]; consider more rules.")
    return fails


def cmd_check(a) -> int:
    path = Path(a.name) if a.name.endswith(".toml") else find_feed_file(a.name)
    if not path or not path.is_file():
        _err(f"no feed file for {a.name!r} in {', '.join(str(d) for d in __import__('alm.feed').feed.pattern_dirs())}")
        return 1
    fails = check_feed(path)
    for f in fails:
        _out(f"FAIL {f}")
    _out(f"{path.stem}: {'passes' if not fails else f'{len(fails)} problem(s)'}")
    return 1 if fails else 0


# -- compile -------------------------------------------------------------------------------------------------------

def cmd_compile(a) -> int:
    """All pattern feeds as one JSON document for a collector. Refuses if any feed fails its check."""
    from alm import pattern
    from alm.feed import pattern_dirs
    specs, failed = [], False
    for d in pattern_dirs():
        for path in sorted(d.glob("*.toml")) if d.is_dir() else []:
            fails = check_feed(path, verbose=False)
            if fails:
                failed = True
                for f in fails:
                    _err(f"FAIL {path}: {f}")
                continue
            specs.append(pattern.compile_spec(pattern.load(path), origin=path.name))
    if failed:
        _err("not compiled: fix the feeds above (alm feed check NAME)")
        return 1
    doc = json.dumps({"compiled": time.time(), "feeds": specs}, indent=1, sort_keys=True)
    if a.out:
        Path(a.out).write_text(doc + "\n")
        _err(f"compiled {len(specs)} pattern feed(s) to {a.out}")
    else:
        _out(doc)
    return 0


# -- new, try ------------------------------------------------------------------------------------------------------

def cmd_new(a) -> int:
    from alm.feed import pattern_dirs
    src = find_feed_file(a.source)
    if not src:
        _err(f"no pattern feed named {a.source!r} to start from")
        return 1
    dest_dir = pattern_dirs()[1] if a.personal else pattern_dirs()[0]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{a.name}.toml"
    if dest.exists():
        _err(f"{dest} already exists")
        return 1
    text = src.read_text().replace(f'name   = "{a.source}"', f'name   = "{a.name}"').replace(f'name = "{a.source}"', f'name = "{a.name}"')
    dest.write_text(text)
    sample = src.with_name(f"{a.source}.sample.log")
    if sample.is_file():
        shutil.copy(sample, dest_dir / f"{a.name}.sample.log")
    _out(f"wrote {dest}: change title, family, about, [source], the rules and the samples, then `alm feed check {a.name}`")
    return 0


def cmd_try(a) -> int:
    from alm import feed
    from alm.follow import parse_journal
    f = feed.get(a.name)
    ctx = Context(path=a.file, tz_offset=float(time.localtime().tm_gmtoff))
    if a.file:
        cmd, parse = ["tail", "-F", "-n", str(a.lines), a.file], (lambda ln, p=f.line_parser(): p(ln, ctx))
    else:
        cmd, parse = ["journalctl", "-f", "-o", "json", "-n", str(a.lines)], (lambda ln: parse_journal(ln, ctx))
    _err(f"following {' '.join(cmd)} through {a.name}; Ctrl+C to stop")
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, errors="replace") as p:
            for line in p.stdout:
                e = parse(line)
                if e is not None and (a.file or e.feed == a.name):
                    extra = " ".join(f"{k}={v}" for k, v in e.fields.items())
                    _out(f"{e.level.upper():5} {e.source:<12} {e.message}" + (f"   [{extra}]" if extra else ""))
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="alm", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    groups = ap.add_subparsers(dest="group", required=True)
    fg = groups.add_parser("feed", help="write and check feeds (docs/adding-a-feed.md)")
    sub = fg.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="every feed: name, family, kind, where its lines come from")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("sample", help="print a sanitised copy of a real log, for feeds/NAME.sample.log")
    p.add_argument("file")
    p.add_argument("--name", required=False, help="the feed it is for (for your own reference)")
    p.add_argument("--lines", type=int, default=0, help="stop after this many lines")
    p.add_argument("--words", help="extra words to redact, comma separated (also ALM_MEDIA_DENY)")
    p.set_defaults(fn=cmd_sample)
    p = sub.add_parser("check", help="the gate: schema, samples, safety, speed; exit 1 on any failure")
    p.add_argument("name", help="a feed name, or a path to its .toml")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("compile", help="every pattern feed as one JSON document (what a collector runs)")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_compile)
    p = sub.add_parser("new", help="start a feed from an existing one")
    p.add_argument("name")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--personal", action="store_true", help="in ~/.config/alm/feeds instead of the repo's feeds/")
    p.set_defaults(fn=cmd_new)
    p = sub.add_parser("try", help="follow a real source through a feed and print what it makes")
    p.add_argument("name")
    p.add_argument("--file")
    p.add_argument("--journal", action="store_true")
    p.add_argument("--lines", type=int, default=20)
    p.set_defaults(fn=cmd_try)
    a = ap.parse_args(argv)
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
