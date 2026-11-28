"""Write docs/prefs.md from the preference table in alm/prefs.py. `--check` exits 1 when the file is out of date."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from alm.prefs import doc_markdown  # noqa: E402

DOC = ROOT / "docs" / "prefs.md"


def main(argv: list[str]) -> int:
    text = doc_markdown()
    if "--check" in argv:
        same = DOC.exists() and DOC.read_text() == text
        print("docs/prefs.md is up to date" if same else "docs/prefs.md is out of date: run tools/prefs_doc.py")
        return 0 if same else 1
    DOC.write_text(text)
    print(f"wrote {DOC.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
