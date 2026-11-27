"""Caddy, the web server: its JSON access log (a file, or the journal) and its own service log (the journal).

Access lines become a sentence: `<who> <verb> <path> [(status)] from <ip>`, for example
`Safari on iPhone viewed / from 1.2.3.4`, `GPTBot loaded /fonts/a.woff2 from 1.2.3.4`,
`curl probed /.env (404) from 1.2.3.4`. Who comes from the User-Agent (a bot's name, a tool, or browser on OS);
5xx is error, 4xx warn, the rest info. Paths are cut at 60 characters and the host is dropped.

Followed as a file, the feed is stateful: the assets a visitor loads within 10 s of viewing a page (fonts, css,
images) are folded into that view (`quiet`: recorded, never shown), so one visit is one drop. Through the
journal there is no folding.

Caddy's own log (certificates, ACME, reverse proxy) arrives through the journal as JSON and becomes
`logger: msg · subject`; the subject after ` · ` is left out of the explanation signature (alm/explain.py).
"""
from __future__ import annotations

import json
import re
import time

from alm.entry import Context, Entry, facts
from alm.feed import Feed

BOT_UA = re.compile(r"([A-Za-z][\w.\-]*?(?:bot|crawler|spider|slurp|externalhit|scanner))\b", re.I)
OS_UA = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
         ("Mac OS X", "Mac"), ("CrOS", "ChromeOS"), ("Linux", "Linux"))
PROBE_PATH = re.compile(r"wp-(?:login|admin|content|includes)|xmlrpc|\.env|\.git\b|\.aws|phpmyadmin|\.php\b|cgi-bin|actuator|"
                        r"/admin|/etc/passwd|boot\.ini|\.\./|/\.(?!well-known)|Dockerfile|phpinfo", re.I)
ASSET_EXT = re.compile(r"\.(?:css|js|mjs|map|woff2?|ttf|otf|png|jpe?g|gif|webp|avif|svg|ico)(?:\?|$)", re.I)


def who_caddy(ua: str) -> str:
    """A short human label for a User-Agent: bot name, tool name, or 'Safari on iPhone'."""
    if not ua:
        return "a client with no User-Agent"
    m = BOT_UA.search(ua)
    if m:
        return m[1]
    if not ua.startswith("Mozilla/"):
        return ua.split("/")[0].split(" ")[0][:24] or "a client"
    browser = ("headless Chrome" if "HeadlessChrome" in ua else "Edge" if "Edg/" in ua else "Opera" if "OPR/" in ua else "Firefox" if "Firefox/" in ua else
               "Chrome" if ("Chrome/" in ua or "CriOS/" in ua) else "Safari" if "Safari/" in ua else "")
    os_ = next((label for key, label in OS_UA if key in ua), None)
    return f"{browser} on {os_}" if browser and os_ else browser or f"{os_} browser" if os_ else "a browser"


def _caddy(line: str):
    """Caddy JSON access log as a sentence: `Safari on iPhone viewed / from 1.2.3.4`,
    `GPTBot loaded /fonts/a.woff2 from 1.2.3.4`, `curl probed /.env (404) from 1.2.3.4`.
    5xx error, 4xx warn, else info. The verb comes second so templates group by visitor type, not by IP."""
    try:
        d = json.loads(line)
    except ValueError:
        return None
    req = d.get("request")
    if not isinstance(req, dict) or "status" not in d:
        return None
    status = int(d["status"])
    level = "error" if status >= 500 else "warn" if status >= 400 else "info"
    hdr = req.get("headers") if isinstance(req.get("headers"), dict) else {}
    ua = next(iter(hdr.get("User-Agent") or []), "")
    ctype = next(iter((d.get("resp_headers") or {}).get("Content-Type") or []), "")
    method = req.get("method", "?")
    uri = re.sub(r"[^\x20-\x7e]", "?", str(req.get("uri", "")))
    path = uri if len(uri) <= 60 else uri[:59] + "…"
    if PROBE_PATH.search(uri):
        verb = "probed"
    elif method not in ("GET", "HEAD"):
        verb = f"sent {method} to"
    elif status >= 400:
        verb = "requested"
    elif 300 <= status < 400 and status != 304:
        verb = "was redirected at"
    elif ASSET_EXT.search(uri) or ctype.startswith(("font/", "image/", "text/css", "text/javascript", "application/javascript")):
        verb = "loaded"
    else:
        verb = "viewed"
    note = " (cached)" if status == 304 else f" ({status})" if status >= 300 else ""
    ip = req.get("client_ip") or req.get("remote_ip", "")
    ts = float(d["ts"]) if isinstance(d.get("ts"), (int, float)) else None
    who = who_caddy(ua)
    fields = facts(ip=ip, path=uri[:200], status=status, who=who, verb=verb)
    return (level, "caddy", f"{who} {verb} {path}{note} from {ip}", ts), (ip, ua), verb, fields


SERVICE_SUBJECT_KEYS = ("identifier", "identifiers", "names", "subjects", "server_name", "storage", "remote")
SERVICE_LEVEL = {"debug": "debug", "info": "info", "warn": "warn", "error": "error", "fatal": "error", "panic": "error", "dpanic": "error"}


def caddy_service(text: str):
    """Caddy's own structured log (certificates, ACME, reverse proxy), as a short line:
    `tls.renew: renewing certificate · sc.example.com`. The part after ` · ` is the subject; explain.py leaves it
    out of the signature. Returns (level, message) or None when `text` is not such a record."""
    if not text.startswith("{"):
        return None
    try:
        d = json.loads(text)
    except ValueError:
        return None
    if not isinstance(d, dict) or not d.get("msg") or "level" not in d:
        return None
    msg = re.sub(r"\s+", " ", str(d["msg"])).strip()
    logger = str(d.get("logger") or "").replace("http.handlers.", "")
    head = f"{logger}: {msg}" if logger else msg
    req = d.get("request") if isinstance(d.get("request"), dict) else None
    subject = ""
    if req:
        uri = re.sub(r"[^\x20-\x7e]", "?", str(req.get("uri", "")))
        uri = uri if len(uri) <= 40 else uri[:39] + "…"
        subject = f"{req.get('method', '?')} {req.get('host', '')}{uri} from {req.get('client_ip') or req.get('remote_ip', '')}"
    else:
        for k in SERVICE_SUBJECT_KEYS:
            v = d.get(k)
            if v:
                subject = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
                break
    if d.get("error") and not subject:
        subject = str(d["error"])
    line = head[:110] + (f" · {subject[:80]}" if subject else "")
    return SERVICE_LEVEL.get(str(d.get("level")).lower(), "info"), line


def parse_caddy(line: str) -> tuple[str, str, str, str | None] | None:
    got = _caddy(line)
    return got[0] if got else None


class CaddyFold:
    """Stateful Caddy parser: the assets a visitor loads right after viewing a page (fonts, css, images)
    are folded into that view, so one visit is one drop instead of ten. Folded lines still go to history,
    so timeline playback keeps the evidence. A visitor's window stays open while their assets keep coming."""
    FOLD_S = 10.0
    MAX_VISITORS = 2000

    def __init__(self) -> None:
        self._viewing: dict[tuple, float] = {}       # (ip, user agent) -> last page view or folded asset

    def __call__(self, line: str, ctx: Context | None = None) -> Entry | None:
        got = _caddy(line)
        if not got:
            return None
        rec, key, verb, fields = got
        t = rec[3] if rec[3] is not None else time.time()
        if verb == "loaded" and 0 <= t - self._viewing.get(key, -1e18) <= self.FOLD_S:
            self._viewing[key] = t
            return Entry(*rec, feed="caddy", family="web", fields=fields, quiet=True, probe=rec[0] != "info")
        if verb == "viewed":
            self._viewing[key] = t
            if len(self._viewing) > self.MAX_VISITORS:
                self._viewing = {k: v for k, v in self._viewing.items() if t - v <= self.FOLD_S}
        return Entry(*rec, feed="caddy", family="web", fields=fields, probe=rec[0] != "info")


def parse_record(d: dict, entry: Entry, ctx: Context) -> Entry | None:
    """Through the journal: other sites' access lines arrive as raw JSON too, then Caddy's own log."""
    got = _caddy(entry.message)
    if got:
        level, _, msg, _ = got[0]
        return entry.replace(level=level, message=msg, feed="caddy", family="web", fields=got[3],
                             probe=level != "info")
    svc = caddy_service(entry.message)
    if svc:
        level, msg = svc
        subject = msg.partition(" · ")[2]
        return entry.replace(level=level, message=msg, feed="caddy", family="web", fields=facts(subject=subject))
    return entry.replace(feed="caddy", family="web")


FEED = Feed(name="caddy", title="Caddy web server", family="web", state=CaddyFold, parse_record=parse_record,
            match={"identifier": "caddy"}, order=30)
