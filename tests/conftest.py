import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


import time as _time
import types

import pytest


class Clock:
    """Fake monotonic clock. Installed as a shim for alm.engine's `time` name only; patching the
    real time.monotonic would freeze asyncio's event loop too."""

    def __init__(self):
        self.t = 1000.0

    EPOCH0 = 1_800_000_000.0      # arbitrary fixed wall time at t == 1000

    def __call__(self):
        return self.t

    def wall(self):
        return self.EPOCH0 + (self.t - 1000.0)


# The slow tier: these files drive a real browser. Marked by file name so the files themselves stay unchanged.
BROWSER_FILES = {"test_ui.py", "test_timeline_ui.py", "test_extension.py", "test_browser.py", "test_screenshots.py"}


def pytest_collection_modifyitems(config, items):
    for item in items:
        if item.path.name in BROWSER_FILES:
            item.add_marker(pytest.mark.browser)


@pytest.fixture
def clock(monkeypatch):
    from alm import engine as rain_engine
    c = Clock()
    shim = types.SimpleNamespace(monotonic=c, strftime=_time.strftime, time=c.wall, localtime=_time.localtime)
    monkeypatch.setattr(rain_engine, "time", shim)
    return c
