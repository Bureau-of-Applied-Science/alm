"""The tape's data (docs/spec/P8-tape.md 3 to 5): the record as density over time, with its landmarks and gaps.

`query(history, t0, t1, slices, mute)` answers the page's `tape_query`: one track per busy family (the four with
the most entries in the range, in the fixed family order) plus OTHER, each a list of [n, warn, error] per slice;
the landmarks and gaps in the range; how much the lens muted; where the record starts. Slices of a minute or more
are summed from the rollup table; shorter ones are counted from the entries themselves (small at those spans).
Runs in a worker thread (alm/web.py); everything here is SQL plus a little Python over already-grouped rows.
"""
from __future__ import annotations

import json
import math
import re
import time
from typing import Iterable, Optional

from alm.entry import FAMILIES

MAX_SLICES = 2000                    # asked for; rounding to a whole grain may give a few more
MAX_LANDMARKS = 200
TRACKS = 4
RARE_MAX = 3                         # an error whose signature occurs at most this often in the range is a landmark
RARE_SCAN = 20000                    # beyond this many errors in a range nothing is rare enough to look for
# the rarest types first when the cap bites
PRIORITY = ("gap", "silent", "burst", "desk", "error", "lost", "back", "stale", "fresh")
OWN_TYPE = {"alm:burst": "burst", "alm:lost": "lost", "alm:back": "back", "alm:gap": "gap", "alm:stale": "stale",
            "alm:fresh": "fresh", "alm:silent": "silent", "desk:opened": "desk", "desk:input": "desk",
            "desk:dismissed": "desk"}

INDEXES = ("CREATE INDEX IF NOT EXISTS ix_own ON entries(t) WHERE source IN ('alm', 'desk')",
           "CREATE INDEX IF NOT EXISTS ix_errors ON entries(t) WHERE level = 'error'")


def slicing(t0: float, t1: float, slices: int) -> tuple[float, int]:
    """(slice length in seconds, number of slices): whole minutes once a slice is a minute or more, whole ten
    minutes once it is ten (the two rollup grains), so a slice never splits a rollup bucket."""
    slices = max(1, min(MAX_SLICES, int(slices)))
    span = t1 - t0
    length = span / slices
    # Raw entries only for the short zooms (15M, 1H), the minute rollup up to a day or so, the ten-minute rollup for
    # 3D and 7D: a pixel column finer than that tells nothing a person can see, and the query stays fast.
    if span >= 2 * 86400:
        length = max(length, 600)
    elif span >= 2 * 3600:
        length = max(length, 60)
    for grain in (600, 60):
        if length >= grain:
            length = max(1, round(length / grain)) * grain       # nearest whole grain: about the columns asked for
            break
    return length, max(1, math.ceil((t1 - t0) / length))


def _mute_sql(mute: Iterable[str]) -> tuple[str, list]:
    fams = [k[7:] for k in mute if k.startswith("family:")]
    srcs = [k[7:] for k in mute if k.startswith("source:")]
    terms, args = [], []
    if fams:
        terms.append(f"fam_of IN ({','.join('?' * len(fams))})")
        args += fams
    if srcs:
        terms.append(f"source IN ({','.join('?' * len(srcs))})")
        args += srcs
    return (" OR ".join(terms) or "0"), args


_DIGITS = re.compile(r"\d+")


def _signature(source: str, message: str) -> str:
    return source + " " + " ".join(_DIGITS.sub("#", message.lower()).split()[:2])


def query(history, t0: float, t1: float, slices: int, mute: Iterable[str] = (), now: Optional[float] = None,
          trace: Optional[tuple[str, str]] = None) -> dict:
    now = time.time() if now is None else now
    t1 = min(t1, now)
    if t1 <= t0:
        t1 = t0 + 60
    length, n = slicing(t0, t1, slices)
    grain = 600 if length >= 600 else 60 if length >= 60 else 0
    if grain:                                          # slices start on the grain of the rollup they are summed from
        t0 = math.floor(t0 / grain) * grain
        n = max(1, math.ceil((t1 - t0) / length))
    muted_where, margs = _mute_sql(mute)
    db = history._db
    history.flush()
    with history._lock:
        if grain:
            table, col = ("rollup10", "m10") if grain == 600 else ("rollup", "minute")
            src = (f"(SELECT {col} * {grain} AS t, source, family AS fam_of, level, n FROM {table} "
                   f"WHERE {col} >= ? AND {col} < ?)")
            sargs = [int(t0 // grain), math.ceil(t1 / grain)]
        else:
            src = ("(SELECT t, source, CASE WHEN family = '' THEN fam(source) ELSE family END AS fam_of, level, 1 AS n "
                   "FROM entries WHERE t >= ? AND t < ? AND source NOT IN ('alm', 'desk'))")
            sargs = [t0, t1]
        rows = db.execute(
            f"SELECT CAST((t - ?) / ? AS INTEGER) AS i, fam_of, level, ({muted_where}) AS m, SUM(n) FROM {src} "
            f"WHERE source NOT IN ('alm', 'desk') GROUP BY 1, 2, 3, 4", [t0, length] + margs + sargs).fetchall()
        grouped = [(i, fam, level, c) for i, fam, level, m, c in rows if not m]
        muted = sum(c for i, fam, level, m, c in rows if m)
        own = db.execute("SELECT t, kind, fields, message FROM entries WHERE source IN ('alm', 'desk') "
                         "AND t >= ? AND t < ? AND kind != '' ORDER BY t", (t0, t1)).fetchall()
        n_errors = sum(c for i, fam, level, m, c in rows if level == "error")
        errors = db.execute("SELECT t, source, message, kind FROM entries WHERE level = 'error' AND t >= ? AND t < ? "
                            "AND source NOT IN ('alm', 'desk')", (t0, t1)).fetchall() if n_errors <= RARE_SCAN else []
        oldest = db.execute("SELECT MIN(t) FROM entries").fetchone()[0]
        traced = []
        if trace is not None and trace[0] in ("ip", "user", "path"):
            traced = db.execute(
                f"SELECT CAST((t - ?) / ? AS INTEGER), COUNT(*), MIN(t), MAX(t) FROM entries WHERE t >= ? AND t < ? "
                f"AND fields != '' AND CAST(json_extract(fields, '$.{trace[0]}') AS TEXT) = ? GROUP BY 1",
                (t0, length, t0, t1, str(trace[1]))).fetchall()

    # tracks: the four busiest families in the range, in the fixed order, plus OTHER
    totals: dict[str, int] = {}
    for i, fam, level, c in grouped:
        totals[fam] = totals.get(fam, 0) + c
    top = sorted(totals, key=lambda f: -totals[f])[:TRACKS]
    names = [f for f in FAMILIES if f in top] + (["other"] if len(totals) > len(top) else [])
    index = {f: k for k, f in enumerate(names)}
    data = [[[0, 0, 0] for _ in range(n)] for _ in names]
    for i, fam, level, c in grouped:
        if not 0 <= i < n:
            continue
        cell = data[index.get(fam, index.get("other", 0))][i]
        cell[0] += c
        if level == "warn":
            cell[1] += c
        elif level == "error":
            cell[2] += c

    marks, gaps = landmarks(own, errors, t0, length, n)
    trace_out = None
    if trace is not None:
        trace_out = [0] * n
        for i, c, lo, hi in traced:
            if 0 <= i < n:
                trace_out[i] += c
        if traced:                                     # its first and last appearance in the view are landmarks
            first, last = min(r[2] for r in traced), max(r[3] for r in traced)
            marks += [{"t": first, "type": "trace", "detail": f"first {trace[1]}", "n": 1},
                      {"t": last, "type": "trace", "detail": f"last {trace[1]}", "n": 1}][: 1 if first == last else 2]
            marks.sort(key=lambda m: m["t"])
    return {"from": t0, "to": t1, "slice": length, "slices": n, "trace": trace_out,
            "tracks": [{"family": f, "data": d} for f, d in zip(names, data)],
            "muted": muted, "landmarks": marks, "gaps": gaps, "oldest": oldest, "now": now}


def landmarks(own: list, errors: list, t0: float, length: float, n: int) -> tuple[list, list]:
    """Landmarks merged per type and slice (`BURST x3`), the rarest types kept first, at most MAX_LANDMARKS; and
    the gaps as spans."""
    found, gaps = [], []
    for t, kind, fields, message in own:
        typ = OWN_TYPE.get(kind)
        if typ is None:
            continue
        f = json.loads(fields) if fields else {}
        if typ == "gap":
            a, b = f.get("from"), f.get("to")
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                gaps.append({"from": a, "to": b})
                found.append({"t": a, "type": "gap", "detail": _span(b - a), "to": b})
            continue
        detail = (f.get("ip") or f.get("link") or f.get("source") or kind.split(":")[1] if typ != "desk"
                  else kind.split(":")[1])
        found.append({"t": t, "type": typ, "detail": str(detail)})
    if len(errors) <= RARE_SCAN:
        sigs: dict[str, list] = {}
        for t, source, message, kind in errors:
            sigs.setdefault(kind or _signature(source, message), []).append((t, source, message))
        for sig, hits in sigs.items():
            if len(hits) <= RARE_MAX:
                for t, source, message in hits:
                    found.append({"t": t, "type": "error", "detail": f"{source} {message[:40]}"})
    merged: dict[tuple, dict] = {}
    for m in sorted(found, key=lambda m: m["t"]):
        key = (m["type"], int((m["t"] - t0) // length))
        if key in merged:
            merged[key]["n"] += 1
        else:
            merged[key] = dict(m, n=1)
    out = list(merged.values())
    if len(out) > MAX_LANDMARKS:
        rank = {t: i for i, t in enumerate(PRIORITY)}
        out = sorted(out, key=lambda m: (rank.get(m["type"], 99), m["t"]))[:MAX_LANDMARKS]
    return sorted(out, key=lambda m: m["t"]), gaps


def _span(s: float) -> str:
    m = int(s // 60)
    return f"{m // 60}H{m % 60:02d}" if m >= 60 else f"{m}M"
