"""
Web layer: serves the browser UI and relays engine events over a WebSocket.

Every browser tab is a peer of the terminal UI, not a separate simulation -
actions it sends (catch/release/dismiss/presence/filter) go straight to the
same RainEngine the terminal is reading, and every change from either side
is broadcast back out to all connected sockets.
"""
from __future__ import annotations

import asyncio
import hmac
from typing import Optional
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse

from alm.dispatch import handle, marks_reply, tape_reply
from alm.engine import RainEngine

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
# The page's own files (P4): served read-only from these folders of web/, nothing else, no listings.
STATIC_DIRS = ("css", "js", "img", "fonts")
TYPES = {".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml", ".woff2": "font/woff2",
         ".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg", ".txt": "text/plain"}
NO_CACHE = {"Cache-Control": "no-cache"}          # edits stay live on reload, as index.html always was


GLASS_MAX = 8 * 1024 * 1024


def glass_image() -> Optional[Path]:
    """The screen's own picture for G4 (DESIGN 4.8): the first of ~/.config/alm/glass.webp|jpg|png (under
    XDG_CONFIG_HOME if set) that exists and is at most 8 MB. Choosing it from the module is not built (docs/spec/P4b-glass-picture.md)."""
    import os
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "alm"
    for ext in ("webp", "jpg", "png"):
        p = base / f"glass.{ext}"
        try:
            if p.is_file() and p.stat().st_size <= GLASS_MAX:
                return p
        except OSError:
            continue
    return None


def snapshot(engine: RainEngine) -> dict:
    snap = engine.snapshot()
    snap["glass_image"] = glass_image() is not None
    return snap


def static_file(rel: str) -> Optional[Path]:
    """The file under web/ that `rel` names, or None: only the static folders, only known types, never outside."""
    parts = rel.split("/")
    if not parts or parts[0] not in STATIC_DIRS or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return None
    path = (WEB_DIR / rel).resolve()
    root = WEB_DIR.resolve()
    if root not in path.parents or not path.is_file() or path.suffix not in TYPES:
        return None
    return path


def create_app(engine: RainEngine, token: Optional[str] = None) -> FastAPI:
    app = FastAPI()

    def authorized(given: Optional[str]) -> bool:
        return token is None or (given is not None and hmac.compare_digest(given, token))

    @app.on_event("startup")
    async def _startup() -> None:
        if not engine.started:
            await engine.start()

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((WEB_DIR / "index.html").read_text(), headers=NO_CACHE)

    @app.get("/api/state")
    async def state(token: Optional[str] = Query(None)) -> dict:
        if not authorized(token):
            raise HTTPException(status_code=401)
        return snapshot(engine)

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        if not authorized(websocket.query_params.get("token")):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        owner = f"ws{id(websocket)}"
        queue = engine.subscribe()
        await websocket.send_json(snapshot(engine))

        async def forward() -> None:
            while True:
                event = await queue.get()
                await websocket.send_json(event)

        forward_task = asyncio.create_task(forward())
        # A newer tape query supersedes an older one of its own kind: the page numbers the view's queries upwards from
        # 1 and the record strip's downwards from -1, and neither may swallow the other's answer.
        tape_latest: dict[bool, object] = {}

        async def tape_query(msg: dict) -> None:
            qid = msg.get("id")
            strip = isinstance(qid, int) and qid < 0
            tape_latest[strip] = qid
            reply = await asyncio.to_thread(tape_reply, engine, msg)
            if reply is not None and tape_latest[strip] == qid:
                await websocket.send_json(reply)
        marks_latest = {"id": None}

        async def tape_marks(msg: dict) -> None:
            qid = msg.get("id")
            marks_latest["id"] = qid
            reply = await asyncio.to_thread(marks_reply, engine, msg)
            if reply is not None and marks_latest["id"] == qid:
                await websocket.send_json(reply)
        try:
            while True:
                msg = await websocket.receive_json()
                action = msg.get("action")
                if action == "tape_query":          # to this client only, from a worker thread
                    asyncio.create_task(tape_query(msg))
                elif action == "tape_marks":
                    asyncio.create_task(tape_marks(msg))
                else:
                    reply = handle(engine, msg, owner)
                    if reply is not None:
                        await websocket.send_json(reply)
        except WebSocketDisconnect:
            pass
        finally:
            forward_task.cancel()
            engine.unsubscribe(queue)
            engine.release_owner(owner)          # closing the window must not leave its catch frozen forever

    @app.get("/glass-image", include_in_schema=False)
    async def glass():
        path = glass_image()
        if path is None:
            raise HTTPException(status_code=404)
        return FileResponse(path, media_type=TYPES["." + path.suffix.lstrip(".")], headers=NO_CACHE)

    # last, so it never shadows /api/state
    @app.get("/{rel:path}", include_in_schema=False)
    async def static(rel: str):
        path = static_file(rel)
        if path is None:
            raise HTTPException(status_code=404)
        return FileResponse(path, media_type=TYPES[path.suffix], headers=NO_CACHE)

    return app
