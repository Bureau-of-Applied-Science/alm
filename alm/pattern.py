"""Pattern feeds: a log source described in one TOML file instead of code (docs/adding-a-feed.md, schema in
docs/spec/P2b-pattern-feeds.md).

Life of a pattern feed:
1. `load(path)` reads the TOML (Python 3.11+, `tomllib`) and `validate` lists every problem with a fix.
2. `compile_spec` normalises it into plain JSON-able data with a revision hash. Collectors only ever see
   this form (`feeds.json`), so they need neither TOML nor Python 3.11.
3. `feed_from_spec` turns compiled data into an ordinary `Feed` (alm/feed.py), registered beside the
   Python feeds.

Nothing in a pattern feed runs as code. Templates are filled by `fill`, which replaces `{name}` with a captured
group and refuses anything else (no attribute access, indexing or format specs, unlike `str.format`). Patterns
are linted (`lint_pattern`) and timed (`slow_rules`) before they are accepted. Standard library only.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import re
import time
from pathlib import Path

from alm.entry import FAMILIES, LEVELS, Context, Entry, facts
from alm.feed import Feed

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
DURATION = re.compile(r"^(\d+)(s|m|h|d)$")
INT_FIELDS = {"port", "status"}
MAX_LINE = 4000
MAX_PATTERN = 400
MAX_RULES = 64
TIME_BUDGET_S = 0.5            # each rule over the sample repeated to TIME_LINES lines
TIME_LINES = 10_000
TOP_KEYS = {"name", "title", "family", "about", "source", "rule", "otherwise", "sample"}
SOURCE_KEYS = {"journal", "file", "expect_every", "time"}
RULE_KEYS = {"match", "level", "say", "source", "probe", "what", "why"}
OTHERWISE_KEYS = {"level", "say", "drop"}


class PatternError(Exception):
    """One problem in a feed file: where, what is wrong, how to fix it."""

    def __init__(self, where: str, problem: str, fix: str = "") -> None:
        self.where, self.problem, self.fix = where, problem, fix
        super().__init__(f"{where}: {problem}" + (f" Fix: {fix}" if fix else ""))


# -- the safe formatter ------------------------------------------------------------------------------------------

def placeholders(template: str) -> set[str]:
    return set(PLACEHOLDER.findall(template))


def fill(template: str, groups: dict, line: str) -> str:
    """Replace `{name}` with the captured group `name` (or the whole line for `{line}`). Nothing else is
    interpreted: `{a.b}`, `{a[0]}` and `{a:>9}` are not placeholders and stay as written."""
    def one(m: re.Match) -> str:
        key = m.group(1)
        if key == "line":
            return line
        return str(groups.get(key) or "")
    return PLACEHOLDER.sub(one, template)


# -- pattern safety ----------------------------------------------------------------------------------------------

def _groups_with_quantifier(pattern: str):
    """(body, quantifier) for every parenthesised group followed by a quantifier."""
    stack, out, i, n = [], [], 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "\\":
            i += 2
            continue
        if c == "[":                                   # skip a character class
            j = i + 1
            if j < n and pattern[j] == "^":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 2 if pattern[j] == "\\" else 1
            i = j + 1
            continue
        if c == "(":
            stack.append(i)
        elif c == ")" and stack:
            start = stack.pop()
            q = re.match(r"[*+?]|\{\d*(?:,\d*)?\}", pattern[i + 1:])
            if q:
                out.append((pattern[start + 1:i], q.group()))
        i += 1
    return out


def _unbounded(quant: str) -> bool:
    return quant in ("*", "+") or bool(re.fullmatch(r"\{\d*,\}", quant))


def _has_unbounded_inside(body: str) -> bool:
    body = re.sub(r"\\.", "", body)                   # escaped characters are literals
    body = re.sub(r"\[[^\]]*\]", "x", body)            # classes are one character
    return bool(re.search(r"[*+]|\{\d*,\}", body))


def lint_pattern(pattern: str) -> str | None:
    """Why a pattern is refused, or None. Backreferences and nested unbounded repeats ((a+)+, (\\w*)*, (.+)+,
    (\\w+\\s?)+) are refused outright: they are how a regular expression takes exponential time on one bad line."""
    if len(pattern) > MAX_PATTERN:
        return f"the pattern is {len(pattern)} characters; the limit is {MAX_PATTERN}"
    if re.search(r"\\[1-9]|\(\?P=", pattern):
        return "backreferences (\\1, (?P=name)) are not allowed"
    for body, quant in _groups_with_quantifier(pattern):
        if _unbounded(quant) and _has_unbounded_inside(body):
            return f"a repeated group with a repeat inside ({body}){quant} can take exponential time; repeat one or the other"
    try:
        re.compile(pattern)
    except re.error as e:
        return f"not a valid regular expression: {e}"
    return None


# -- loading and validating --------------------------------------------------------------------------------------

def load(path: str | Path) -> dict:
    import tomllib                                     # tools only; collectors read compiled JSON
    with open(path, "rb") as f:
        return tomllib.load(f)


def _identifier(journal: dict) -> str | None:
    for key in ("SYSLOG_IDENTIFIER", "identifier"):
        if isinstance(journal.get(key), str) and journal[key]:
            return journal[key]
    return None


def validate(data: dict, path: str | Path) -> list[PatternError]:
    """Every problem in a loaded feed file, each with where it is and how to fix it."""
    p = Path(path)
    f = p.name
    errs: list[PatternError] = []
    add = lambda where, problem, fix="": errs.append(PatternError(f"{f}: {where}", problem, fix))
    for k in set(data) - TOP_KEYS:
        add(k, f"unknown key `{k}`.", f"use only {', '.join(sorted(TOP_KEYS))}.")
    name = data.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        add("name", f"`{name}` is not a valid feed name.", "lowercase letters, digits and dashes, 2 to 31 characters, starting with a letter.")
    elif name != p.stem.removesuffix(".sample"):
        add("name", f"`{name}` does not match the file name `{p.stem}`.", f"rename the file to {name}.toml or the feed to {p.stem}.")
    title = data.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) >= 60:
        add("title", "missing, empty or 60 characters or more.", "a short human name, like \"Postfix mail server\".")
    if data.get("family") not in FAMILIES:
        add("family", f"`{data.get('family')}` is not a family.", f"one of {', '.join(FAMILIES)}.")
    about = data.get("about")
    if not isinstance(about, str) or len(about.strip()) < 20:
        add("about", "missing or too short.", "at least one sentence: what the source is, where its lines come from, anything surprising.")

    src = data.get("source")
    if not isinstance(src, dict):
        add("[source]", "missing.", "add [source] with `journal = { SYSLOG_IDENTIFIER = \"name\" }` or `file = \"/path\"`.")
        src = {}
    for k in set(src) - SOURCE_KEYS:
        add(f"source.{k}", f"unknown key `{k}`.", f"use only {', '.join(sorted(SOURCE_KEYS))}.")
    has_j, has_f = "journal" in src, "file" in src
    if has_j == has_f:
        add("[source]", "needs exactly one of `journal` or `file`.", "choose where the lines come from.")
    if has_j:
        j = src["journal"]
        if not isinstance(j, dict) or not _identifier(j) or set(j) - {"SYSLOG_IDENTIFIER", "identifier"}:
            add("source.journal", "must be `{ SYSLOG_IDENTIFIER = \"name\" }` (a trailing * matches a prefix).",
                "other journal fields are not supported yet.")
    if has_f and (not isinstance(src["file"], str) or not src["file"].startswith("/")):
        add("source.file", "must be an absolute path.", "for example \"/var/log/mail.log\".")
    if "expect_every" in src and not (isinstance(src["expect_every"], str) and DURATION.match(src["expect_every"])):
        add("source.expect_every", f"`{src.get('expect_every')}` is not a duration.", "a number and a unit: \"90s\", \"15m\", \"1h\", \"1d\".")
    if "time" in src:
        t = src["time"]
        if has_j:
            add("source.time", "only file feeds read time from the line; the journal has its own.", "remove it.")
        elif not isinstance(t, dict) or not isinstance(t.get("group"), str) or not isinstance(t.get("format"), str) \
                or t.get("zone", "host") not in ("host", "utc") or set(t) - {"group", "format", "zone"}:
            add("source.time", "must be `{ group = \"ts\", format = \"%b %d %H:%M:%S\", zone = \"host\" }` (zone host or utc).")

    rules = data.get("rule")
    if not isinstance(rules, list) or not rules:
        add("[[rule]]", "no rules.", "add at least one [[rule]] with match, level, say, what and why.")
        rules = []
    if len(rules) > MAX_RULES:
        add("[[rule]]", f"{len(rules)} rules; the limit is {MAX_RULES}.", "merge rules or split the source into two feeds.")
    time_group = src.get("time", {}).get("group") if isinstance(src.get("time"), dict) else None
    for i, r in enumerate(rules, 1):
        w = f"rule {i}"
        if not isinstance(r, dict):
            add(w, "is not a table.")
            continue
        for k in set(r) - RULE_KEYS:
            add(f"{w}.{k}", f"unknown key `{k}`.", f"use only {', '.join(sorted(RULE_KEYS))}.")
        pat = r.get("match")
        groups: set[str] = set()
        if not isinstance(pat, str) or not pat:
            add(f"{w}.match", "missing.", "a regular expression; named groups (?P<ip>...) become fields.")
        else:
            why = lint_pattern(pat)
            if why:
                add(f"{w}.match", why + ".")
            else:
                groups = set(re.compile(pat).groupindex)
        if r.get("level") not in LEVELS:
            add(f"{w}.level", f"`{r.get('level')}` is not a level.", f"one of {', '.join(LEVELS)}.")
        for key in ("say", "source"):
            if key == "say" and not isinstance(r.get("say"), str):
                add(f"{w}.say", "missing.", "the message, a short sentence; {name} inserts a captured group.")
                continue
            if key in r:
                if not isinstance(r[key], str) or not r[key]:
                    add(f"{w}.{key}", "must be a non-empty string.")
                    continue
                missing = placeholders(r[key]) - groups - {"line"}
                if missing and groups is not None and pat and not lint_pattern(pat):
                    add(f"{w}.{key}", f"names {{{'}, {'.join(sorted(missing))}}}, which the pattern does not capture.",
                        "add (?P<name>...) to `match`, or remove the placeholder.")
        if "probe" in r:
            if not isinstance(r["probe"], bool):
                add(f"{w}.probe", "must be true or false.")
            elif r["probe"] and "ip" not in groups and pat and not lint_pattern(pat):
                add(f"{w}.probe", "a probe needs the address: the pattern has no (?P<ip>...) group.", "capture the remote address as `ip`.")
        for key in ("what", "why"):
            if not isinstance(r.get(key), str) or len(r.get(key, "").strip()) < 10:
                add(f"{w}.{key}", "missing or too short.", "one plain sentence for the explanation people see when they catch this entry.")
        if time_group and pat and not lint_pattern(pat) and time_group not in groups:
            add(f"{w}.match", f"does not capture the time group `{time_group}` named in source.time.")

    other = data.get("otherwise")
    if other is not None:
        if not isinstance(other, dict) or set(other) - OTHERWISE_KEYS:
            add("[otherwise]", "may only hold level and say, or drop = true.")
        elif other.get("drop") is True:
            if set(other) - {"drop"}:
                add("[otherwise]", "drop = true takes no level or say.")
        else:
            if "level" in other and other["level"] not in LEVELS:
                add("otherwise.level", f"`{other['level']}` is not a level.")
            if "say" in other and placeholders(other["say"]) - {"line"}:
                add("otherwise.say", "can only use {line}: there is no pattern to capture from.")

    samples = data.get("sample")
    if not isinstance(samples, list) or not samples:
        add("[[sample]]", "no samples.", "add at least one [[sample]] with `line` and `expect`.")
    else:
        for i, s in enumerate(samples, 1):
            if not isinstance(s, dict) or not isinstance(s.get("line"), str) or not isinstance(s.get("expect"), dict):
                add(f"sample {i}", "needs `line` (a string) and `expect` (a table: level, message, optional source and fields).")
            elif s["expect"].get("level") not in LEVELS or not isinstance(s["expect"].get("message"), str):
                add(f"sample {i}.expect", "needs `level` and `message`.")
    return errs


def compile_spec(data: dict, origin: str = "") -> dict:
    """The normalised, JSON-able form a collector runs. Call only on validated data."""
    src = data["source"]
    spec = {
        "name": data["name"], "title": data["title"], "family": data["family"], "about": data["about"].strip(),
        "journal": _identifier(src["journal"]) if "journal" in src else None,
        "file": src.get("file"), "expect_every": src.get("expect_every"), "time": src.get("time"),
        "rules": [{"match": r["match"], "level": r["level"], "say": r["say"], "source": r.get("source"),
                   "probe": bool(r.get("probe", False)), "what": r["what"].strip(), "why": r["why"].strip()}
                  for r in data["rule"]],
        "otherwise": ({"drop": True} if (data.get("otherwise") or {}).get("drop") else
                      {"level": (data.get("otherwise") or {}).get("level", "debug"),
                       "say": (data.get("otherwise") or {}).get("say", "{line}")}),
        "origin": origin,
    }
    body = json.dumps({k: v for k, v in spec.items() if k != "origin"}, sort_keys=True)
    spec["rev"] = hashlib.sha256(body.encode()).hexdigest()[:6]
    return spec


# -- running a compiled feed ---------------------------------------------------------------------------------------

def _to_epoch(value: str, fmt: str, zone: str, ctx: Context) -> float | None:
    try:
        st = time.strptime(value, fmt)
    except ValueError:
        return None
    year = st.tm_year
    if "%Y" not in fmt and "%y" not in fmt:           # syslog stamps carry no year: assume this one, or last
        year = time.gmtime().tm_year
    t = calendar.timegm((year,) + tuple(st)[1:6] + (0, 0, 0))
    if zone == "host":
        if ctx.tz_offset is None:
            return None                               # unknown offset: stamp on arrival rather than guess
        t -= ctx.tz_offset
    if "%Y" not in fmt and "%y" not in fmt and t > time.time() + 86400:
        t = calendar.timegm((year - 1,) + tuple(st)[1:6] + (0, 0, 0)) - (ctx.tz_offset if zone == "host" else 0)
    return float(t)


class Runner:
    """Applies a compiled spec to lines or journal messages."""

    def __init__(self, spec: dict) -> None:
        self.spec = spec
        self.rules = [(re.compile(r["match"]), r) for r in spec["rules"]]
        self.name = spec["name"]

    def entry(self, text: str, ctx: Context, t=None, journal_source: str | None = None) -> Entry | None:
        line = text[:MAX_LINE]
        for i, (rx, r) in enumerate(self.rules):
            m = rx.search(line)
            if not m:
                continue
            groups = {k: v for k, v in m.groupdict().items() if v is not None}
            fields = facts(**{k: (int(v) if k in INT_FIELDS and v.isdigit() else v) for k, v in groups.items()
                              if k != (self.spec.get("time") or {}).get("group")})
            when = t
            tm = self.spec.get("time")
            if tm and tm["group"] in groups:
                when = _to_epoch(groups[tm["group"]], tm["format"], tm.get("zone", "host"), ctx) or t
            return Entry(r["level"], fill(r["source"], groups, line) if r.get("source") else self.name,
                         fill(r["say"], groups, line), when, feed=self.name, fields=fields,
                         family=self.spec["family"], probe=r["probe"] and "ip" in groups,
                         kind=f"feed:{self.name}:{i}")
        o = self.spec["otherwise"]
        if o.get("drop"):
            return None
        return Entry(o["level"], journal_source or self.name, fill(o["say"], {}, line), t, feed=self.name,
                     family=self.spec["family"])

    def parse_line(self, line: str, ctx: Context) -> Entry | None:
        return self.entry(line.rstrip("\n"), ctx) if line.strip() else None

    def parse_record(self, d: dict, generic: Entry, ctx: Context) -> Entry | None:
        return self.entry(generic.message, ctx, t=generic.t, journal_source=generic.source)


def feed_from_spec(spec: dict) -> Feed:
    run = Runner(spec)
    j = spec.get("journal")
    return Feed(name=spec["name"], title=spec["title"], family=spec["family"], kind="pattern",
                parse_line=run.parse_line if spec.get("file") else None,
                parse_record=run.parse_record if j else None,
                match={"identifier": j} if j else {}, order=50,
                needs=("tz_offset",) if (spec.get("time") or {}).get("zone", "host") == "host" and spec.get("time") else (),
                timed=bool(spec.get("time")), spec=spec)


# -- checks that need the whole feed -------------------------------------------------------------------------------

def slow_rules(spec: dict, lines: list[str]) -> list[tuple[int, float]]:
    """Rules that take longer than the budget over the sample repeated to TIME_LINES lines (a rule stops being
    timed as soon as it is over budget). One pathological search can still run for ever, and Python cannot
    interrupt a regular expression, so `alm feed check` runs this in a child process with a hard timeout."""
    if not lines:
        return []
    work = (lines * (TIME_LINES // len(lines) + 1))[:TIME_LINES]
    out = []
    for i, r in enumerate(spec["rules"], 1):
        rx = re.compile(r["match"])
        t0 = time.perf_counter()
        for ln in work:
            rx.search(ln[:MAX_LINE])
            if time.perf_counter() - t0 > TIME_BUDGET_S:
                break
        dt = time.perf_counter() - t0
        if dt > TIME_BUDGET_S:
            out.append((i, dt))
    return out


def rule_hits(spec: dict, lines: list[str]) -> list[int]:
    """How many of `lines` each rule caught (first match wins), plus the count that fell through, last."""
    rules = [re.compile(r["match"]) for r in spec["rules"]]
    hits = [0] * (len(rules) + 1)
    for ln in lines:
        for i, rx in enumerate(rules):
            if rx.search(ln[:MAX_LINE]):
                hits[i] += 1
                break
        else:
            hits[-1] += 1
    return hits
