#!/usr/bin/env python3
"""Legibility audit: every piece of functional text on an ALM page must meet the contrast and size floor in
DESIGN 4.10. Opens the page in headless Chromium, walks every visible element that holds text, and computes
the WCAG contrast ratio of its effective colour against what is behind it.

    .venv/bin/python tools/legibility.py docs/mockups/module.html --state "still=1&open=1" --state "still=1&play=1"
    .venv/bin/python tools/legibility.py http://127.0.0.1:8000/ --state "screensaver=1"

How "effective" is computed (deliberately simple, so a failure is easy to reason about):
- foreground: the computed `color`, its alpha multiplied by every ancestor's `opacity`;
- background: the `background-color` layers of the element and its ancestors, composited bottom-up over
  the glass ground (`--ground`, default the G1 glass #0b100d). Gradients, images and masks are ignored, so
  give a plate a solid background colour if its text must pass;
- the page's `filter: brightness()` on `#app` (the DIM setting) is applied to both.

Exempt, because they are meant to be unreadable texture: anything inside `[data-decorative]`, and `.ghost`
streams. Mark decoration explicitly rather than widening this list.

Floors (DESIGN 4.10): 4.5:1 for text under 18.66 px bold or 24 px; 3:1 above that; and a minimum size of
11 px for functional text. Exit status 1 if anything fails.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

from playwright.sync_api import sync_playwright

AUDIT_JS = r"""
({ground, minPx}) => {
  const parse = (s) => { const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return [0,0,0,0];
    const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const over = (top, bot) => { const a = top[3]; return [0,1,2].map(i => top[i] * a + bot[i] * (1 - a)).concat([1]); };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  const app = document.getElementById('app');
  const bm = app && getComputedStyle(app).filter.match(/brightness\(([\d.]+)\)/);
  const dim = bm ? Number(bm[1]) : 1;
  const out = [];
  const els = document.querySelectorAll('body *');
  for (const el of els){
    const own = [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()).map(n => n.textContent.trim()).join(' ');
    if (!own) continue;
    if (el.closest('[data-decorative], .ghost, script, style, svg, [hidden]')) continue;
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    if (!r.width || !r.height || cs.visibility === 'hidden' || cs.display === 'none') continue;
    if (r.right < 0 || r.left > innerWidth || r.bottom < 0 || r.top > innerHeight) continue;
    let alpha = 1, bgs = [];
    for (let a = el; a; a = a.parentElement){
      const s = getComputedStyle(a);
      alpha *= Number(s.opacity);
      const bg = parse(s.backgroundColor); if (bg[3] > 0) bgs.push(bg);
    }
    let back = ground.concat([1]);
    for (const bg of bgs.reverse()) back = over(bg, back);
    const fg0 = parse(cs.color); const fg = over([fg0[0], fg0[1], fg0[2], fg0[3] * alpha], back);
    const d = (c) => c.slice(0, 3).map(v => v * dim).concat([1]);
    const px = parseFloat(cs.fontSize), bold = Number(cs.fontWeight) >= 700;
    const large = px >= 24 || (bold && px >= 18.66);
    const need = large ? 3 : 4.5, got = ratio(d(fg), d(back));
    const where = el.id ? '#' + el.id : el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).join('.') : '');
    out.push({ where, text: own.slice(0, 40), px, ratio: Math.round(got * 100) / 100, need, smallOk: px >= minPx });
  }
  return out;
}
"""


def hexrgb(s: str) -> list[int]:
    s = s.lstrip("#")
    return [int(s[i:i + 2], 16) for i in (0, 2, 4)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="a file path or an http(s) URL")
    ap.add_argument("--state", action="append", default=[], help="query string to audit (repeatable)")
    ap.add_argument("--ground", default="#0b100d", help="glass colour behind everything (G1 default)")
    ap.add_argument("--min-px", type=float, default=11.0)
    ap.add_argument("--width", type=int, default=1600)
    ap.add_argument("--height", type=int, default=900)
    ap.add_argument("--all", action="store_true", help="list passing text too")
    a = ap.parse_args()
    url = a.target if a.target.startswith("http") else pathlib.Path(a.target).resolve().as_uri()
    failed = 0
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": a.width, "height": a.height})
        for st in a.state or [""]:
            page.goto(url + (("?" + st) if st else ""))
            page.wait_for_timeout(800)
            rows = page.evaluate(AUDIT_JS, {"ground": hexrgb(a.ground), "minPx": a.min_px})
            seen = set()
            print(f"== {st or '(default)'}: {len(rows)} text elements")
            for r in rows:
                key = (r["where"], r["px"], r["ratio"])
                if key in seen:
                    continue
                seen.add(key)
                bad = r["ratio"] < r["need"] or not r["smallOk"]
                failed += bad
                if bad or a.all:
                    why = []
                    if r["ratio"] < r["need"]:
                        why.append(f"contrast {r['ratio']}:1 < {r['need']}:1")
                    if not r["smallOk"]:
                        why.append(f"{r['px']}px < {a.min_px}px")
                    print(f"  {'FAIL' if bad else 'ok  '} {r['where'][:48]:48} {r['px']:>5}px {r['ratio']:>5}:1  "
                          f"{r['text']!r}  {'; '.join(why)}")
        b.close()
    print(f"{failed} failing element(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
