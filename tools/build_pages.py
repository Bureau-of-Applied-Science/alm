#!/usr/bin/env python3
"""Build the static demo for GitHub Pages into pages/ (docs/spec/P10-pages-demo.md).

    python tools/build_pages.py [--out pages] [--pyodide DIR]

pages/ is the page (web/), plus demo/: the alm package zipped, the bridge, the worker, the fake socket and a
vendored Pyodide. The only change to web/index.html is the demo's own overlay, mark and flag, injected here, so
the product page never contains them. Fails if the invented history holds an address outside the documentation
ranges or a denylisted word. Pyodide comes from the `pyodide` npm package (pinned below), or from --pyodide.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from alm import demo  # noqa: E402
from alm.history import History  # noqa: E402
from alm.sanitize import denied, leaks  # noqa: E402

PYODIDE_VERSION = "314.0.8"
PYODIDE_FILES = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
PAGE_DIRS = ("css", "js", "img", "fonts")
NOT_IN_BROWSER = {"web.py", "tui.py"}            # the only modules that need third-party packages

STAGES = ("Runtime", "Engine", "History", "Live")      # the card's four lamps (docs/spec/P10b-loading-card.md)
OVERLAY = ('<div id="demoStart" role="status" aria-label="Starting the engine">'
           '<div class="plate"><span>ALM-1 Demo</span><i id="demoState">Start</i></div>'
           '<div class="glass"><div class="readout"><span class="time" id="demoTime">0:00</span>'
           '<span class="meta" id="demoMeta">1/4 ' + STAGES[0] + '</span></div>'
           '<div class="seg">' + "<span></span>" * len(STAGES) + '</div></div>'
           '<div class="lamps">' + "".join(f"<span>{n}</span>" for n in STAGES) + '</div>'
           '<p class="err" id="demoErr" hidden></p></div>'
           '<div id="demoMark" role="note">Demo: invented data</div>')
HEAD = '<link rel="stylesheet" href="demo/demo.css"><script>window.ALM_DEMO = true;</script>'


def pyodide_dir(given: str | None) -> Path:
    if given:
        return Path(given)
    cache = ROOT / "temp" / "pyodide"
    if not (cache / "package" / "pyodide.mjs").exists():
        cache.mkdir(parents=True, exist_ok=True)
        subprocess.run(["npm", "pack", f"pyodide@{PYODIDE_VERSION}", "--silent"], cwd=cache, check=True)
        tgz = next(cache.glob("pyodide-*.tgz"))
        subprocess.run(["tar", "xzf", tgz.name], cwd=cache, check=True)
    return cache / "package"


def check_seed() -> int:
    """The same seed the browser runs, held to the screenshots' rules: documentation addresses, no denylisted words."""
    h = History(":memory:")
    now = time.time()
    n = demo.seed(h, now)
    text = "\n".join(f"{r.source} {r.message}" for r in h.rows(now - 86400 * 2, now + 1))
    bad = leaks(text)
    if bad:
        sys.exit(f"build_pages: {bad[0]!r} in the demo history is not a documentation address")
    d = denied(text)
    if d:
        sys.exit(f"build_pages: {d!r} found in the demo history")
    return n


def zip_package(dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for top in ("alm", "feeds", "knowledge"):
            for p in sorted((ROOT / top).rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts and p.name not in NOT_IN_BROWSER:
                    z.write(p, p.relative_to(ROOT))


def build(out: Path, pyodide: str | None = None) -> Path:
    n = check_seed()
    if out.exists():
        shutil.rmtree(out)
    (out / "demo" / "pyodide").mkdir(parents=True)
    for d in PAGE_DIRS:
        shutil.copytree(ROOT / "web" / d, out / d)
    html = (ROOT / "web" / "index.html").read_text()
    if "</head>" not in html or "<body" not in html:
        sys.exit("build_pages: web/index.html has no </head> or <body>; the injection points moved")
    html = html.replace("</head>", HEAD + "</head>", 1)
    body_at = html.index(">", html.index("<body")) + 1
    html = html[:body_at] + OVERLAY + html[body_at:]
    (out / "index.html").write_text(html)
    (out / ".nojekyll").write_text("")
    for f in ("bridge.py", "worker.js", "demo-socket.js", "demo.css"):
        shutil.copy(ROOT / "web-demo" / f, out / "demo" / f)
    zip_package(out / "demo" / "alm-py.zip")
    src = pyodide_dir(pyodide)
    for f in PYODIDE_FILES:
        shutil.copy(src / f, out / "demo" / "pyodide" / f)
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"pages: {out} ({size / 1e6:.1f} MB, {n} invented entries seeded at load)")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(ROOT / "pages"))
    ap.add_argument("--pyodide", help="a directory holding the pyodide npm package's files")
    a = ap.parse_args()
    build(Path(a.out), a.pyodide)


if __name__ == "__main__":
    main()
