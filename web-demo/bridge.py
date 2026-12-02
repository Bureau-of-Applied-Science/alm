"""The browser twin of alm/web.py: the real engine, in Pyodide, behind the same messages.

Loaded by worker.js after alm-py.zip is unpacked at /app. Everything here is invented data (alm/demo.py); the
engine is the product's own. `receive` is called with each message the page would have sent over the WebSocket,
`post` (the worker's postMessage) carries every event and reply back. See docs/spec/P10-pages-demo.md 4.2.
"""
import asyncio
import json
import os
import sys
import time

os.environ.setdefault("XDG_CONFIG_HOME", "/tmp/alm-config")     # prefs and lenses land in the in-memory filesystem
sys.path.insert(0, "/app")

from js import postMessage  # noqa: E402  (exists only in the worker)

from alm import demo  # noqa: E402
from alm.dispatch import handle, marks_reply, tape_reply  # noqa: E402
from alm.engine import RainEngine  # noqa: E402
from alm.explain import load_catalogue  # noqa: E402
from alm.history import History  # noqa: E402

OWNER = "demo"
engine = None


def post(event: dict) -> None:
    postMessage(json.dumps(event))


def snapshot() -> dict:
    snap = engine.snapshot()
    snap["glass_image"] = False
    return snap


async def start() -> None:
    """Seed a day of invented history, start the engine and the live drip, then tell the page it may connect."""
    global engine
    history = History(":memory:")
    engine = RainEngine(history=history)
    engine.screen = "desk"
    engine.link_seen("myserver")
    demo.seed(history, time.time())
    load_catalogue(history)
    post({"type": "_stage", "n": 3})          # the card's HISTORY lamp
    await engine.start()
    asyncio.create_task(demo.feed(engine))
    queue = engine.subscribe()

    async def forward() -> None:
        while True:
            post(await queue.get())
    asyncio.create_task(forward())
    post({"type": "_ready"})


def receive(raw: str) -> None:
    msg = json.loads(raw)
    action = msg.get("action")
    if action == "_hello":
        post(snapshot())                       # what web.py sends first on every connection
    elif action == "tape_query":
        reply = tape_reply(engine, msg)
        if reply is not None:
            post(reply)
    elif action == "tape_marks":
        reply = marks_reply(engine, msg)
        if reply is not None:
            post(reply)
    else:
        reply = handle(engine, msg, OWNER)
        if reply is not None:
            post(reply)
