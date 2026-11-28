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


import asyncio as _asyncio

_REAL_SLEEP = _asyncio.sleep      # captured at import: some tests patch asyncio.sleep globally (follow.asyncio is asyncio)


async def cancel_and_reap(task, timeout=5.0):
    """Cancel a follower task and wait until the child process it started is really gone.

    `follow_command` reaps its child in a shielded task that outlives the cancellation. A test that ends
    before that reap finishes leaves a subprocess transport to be collected after the event loop closed,
    which surfaces later, in some other test, as "Exception ignored ... Event loop is closed" (seen as a
    flaky failure, 2026-11-27). Waits on the reap itself, not on a guessed sleep, and uses the real sleep
    because tests often patch asyncio.sleep to run fast."""
    task.cancel()
    await _asyncio.gather(task, return_exceptions=True)
    me = _asyncio.current_task()
    deadline = _asyncio.get_running_loop().time() + timeout
    while any(t is not me and not t.done() and getattr(t.get_coro(), "__qualname__", "") == "_reap"
              for t in _asyncio.all_tasks()):
        assert _asyncio.get_running_loop().time() < deadline, "a child process was not reaped"
        await _REAL_SLEEP(0.02)
    for _ in range(3):              # let the transports' close callbacks run
        await _REAL_SLEEP(0)


# The slow tier: these files drive a real browser. Marked by file name so the files themselves stay unchanged.
BROWSER_FILES = {"test_ui.py", "test_timeline_ui.py", "test_extension.py", "test_browser.py", "test_screenshots.py",
                 "test_lens_ui.py", "test_legibility.py", "test_tape_ui.py"}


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
