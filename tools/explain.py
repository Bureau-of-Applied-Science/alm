#!/usr/bin/env python3
"""Maintain the explanations that the detail view shows (see explain.py).

  explain.py todo [--limit N] [--min N]   unexplained kinds in history, most frequent first, with their
                                          source and the placeholders each one offers
  explain.py check FILE                   validate records (limits, category, placeholders); writes nothing
  explain.py import FILE                  validate, then load into the history database (all or nothing)
  explain.py export [FILE]                write the public records to FILE (default knowledge/explanations.json)
                                          and the private ones to ~/.config/alm/explanations.json

The database is the live one by default; pass --db to use another. How to write them: docs/explaining.md.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from alm.explain import CATALOGUE, FIELDS, local_catalogue, private, problems, signature  # noqa: E402
from alm.history import History  # noqa: E402
from alm.sanitize import deny_words  # noqa: E402


def default_db() -> str:
    return os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "alm", "history.db")


def scan(h: History):
    """(count per unexplained signature, one example per signature, placeholder names per signature, entries,
    entries explained). Entries a pattern feed explains by its own rule are explained already."""
    known = {e["sig"] for e in h.explanations()}
    counts: Counter = Counter()
    example, params, total, done = {}, {}, 0, 0
    for level, source, message, kind in h._db.execute("SELECT level, source, message, kind FROM entries ORDER BY t"):
        total += 1
        if (kind or "").startswith("feed:"):
            done += 1
            continue
        sig, p = signature(source, message)
        params.setdefault(sig, {}).update(p)
        if sig in known:
            done += 1
            continue
        counts[sig] += 1
        example[sig] = (level, source, message)
    return counts, example, params, total, done


def cmd_todo(h: History, limit: int, least: int) -> None:
    counts, example, params, total, done = scan(h)
    due = [(s, n) for s, n in counts.most_common() if n >= least]
    print(f"{done} of {total} entries explained ({done * 100 // max(total, 1)}%); {len(counts)} kinds unexplained, "
          f"{len(due)} seen {least} times or more")
    for sig, n in due[:limit]:
        level, source, message = example[sig]
        print(json.dumps({"n": n, "sig": sig, "source": source, "level": level, "params": params[sig],
                          "example": message[:200]}, ensure_ascii=False))


def read(path: str, h: History) -> list[dict]:
    """The records of a file, validated against the placeholders history shows; exits listing every problem."""
    rows = json.load(open(path))
    params = scan(h)[2]
    bad = []
    seen = set()
    for r in rows:
        sig = r.get("sig")
        bad += [f"{sig}: {p}" for p in problems(r, set(params[sig]) if sig in params else None)]
        if sig in seen:
            bad.append(f"{sig}: listed twice")
        seen.add(sig)
    if bad:
        sys.exit("\n".join(bad) + f"\n{len(bad)} problems, nothing written")
    return rows


def write(path, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        json.dump(rows, f, indent=1, ensure_ascii=False)
        f.write("\n")


def cmd_export(h: History, path: str, words: list[str]) -> None:
    public, local = [], []
    for e in h.explanations():
        r = {k: e[k] for k in (*FIELDS, "by")}
        reason = private(r, words)
        if reason:
            local.append(r)
            print(f"private ({reason}): {r['sig'][:90]}")
        else:
            public.append(r)
    write(path, public)
    write(local_catalogue(), local)
    print(f"exported {len(public)} to {path}, {len(local)} private to {local_catalogue()}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=default_db())
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("todo")
    t.add_argument("--limit", type=int, default=50)
    t.add_argument("--min", type=int, default=3, help="skip kinds seen fewer times than this (default 3)")
    sub.add_parser("check").add_argument("file")
    sub.add_parser("import").add_argument("file")
    x = sub.add_parser("export")
    x.add_argument("file", nargs="?", default=str(CATALOGUE))
    x.add_argument("--no-deny-list", action="store_true", help="export although ALM_MEDIA_DENY is not set")
    a = ap.parse_args()
    if a.cmd == "export" and not deny_words() and not a.no_deny_list:
        sys.exit("set ALM_MEDIA_DENY to your own host, site and user names first: it keeps them out of the "
                 "committed file (--no-deny-list to export without it)")
    h = History(a.db)
    if a.cmd == "todo":
        cmd_todo(h, a.limit, a.min)
    elif a.cmd == "check":
        print(f"{len(read(a.file, h))} records are fine")
    elif a.cmd == "import":
        rows = read(a.file, h)
        for r in rows:
            h.put_explanation(*(r[f] for f in FIELDS), r.get("by", "claude"))
        print(f"imported {len(rows)}")
    else:
        cmd_export(h, a.file, deny_words())
    h.close()


if __name__ == "__main__":
    main()
