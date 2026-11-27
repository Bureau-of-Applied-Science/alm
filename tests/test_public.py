"""The repo is public: no tracked file may contain your own host or user names. Set ALM_MEDIA_DENY (comma
separated, the same list the media and feed checks use) when you run the tests; without it this test is skipped.
A real host name once reached a test file this way (2026-11-27) and had to be scrubbed from history."""
import os
import subprocess
from pathlib import Path

import pytest

from alm.sanitize import deny_words

ROOT = Path(__file__).resolve().parent.parent


def test_no_tracked_file_contains_a_denied_word():
    words = [w.lower() for w in deny_words()]
    if not words:
        pytest.skip("set ALM_MEDIA_DENY to your own host and user names to run this check")
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    hits = []
    for f in files:
        p = ROOT / f
        if not p.is_file() or p.suffix in (".webp", ".png", ".gif", ".ico", ".woff2"):
            continue
        text = p.read_text(errors="replace").lower()
        hits += [f"{f}: {w}" for w in words if w in text]
    assert not hits, hits
