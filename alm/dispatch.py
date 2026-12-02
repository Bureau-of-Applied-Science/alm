"""The page's actions, one function for every transport.

`alm/web.py` (the WebSocket) and the browser demo (`pages/demo/bridge.py`, docs/spec/P10-pages-demo.md) both
route a client message through `handle`, so a new action reaches both. Nothing here knows about sockets,
threads or the event loop: a reply goes back to the asking client only, as the return value.
"""
from __future__ import annotations

from typing import Optional

from alm.engine import RainEngine
from alm.playback import WINDOWS


def tape_reply(engine: RainEngine, msg: dict) -> Optional[dict]:
    """The answer to a `tape_query` (blocking: web.py runs it in a worker thread), or None for a bad range."""
    try:
        reply = engine.tape(msg.get("from"), msg.get("to"), msg.get("slices"), msg.get("trace") is True)
    except Exception:                                      # a bad range must not take the socket down
        return None
    return None if reply is None else {"type": "tape", "id": msg.get("id"), **reply}


def marks_reply(engine: RainEngine, msg: dict) -> Optional[dict]:
    """The answer to a `tape_marks` request (blocking, like `tape_reply`)."""
    try:
        reply = engine.tape_marks(msg.get("trace") is True)
    except Exception:
        return None
    return None if reply is None else {"type": "tape_marks", "id": msg.get("id"), **reply}


def handle(engine: RainEngine, msg: dict, owner: str) -> Optional[dict]:
    """Apply one client action to the engine. Returns a reply for the asking client only, or None.
    `tape_query` and `tape_marks` are not here: they block, so each transport schedules `tape_reply` and
    `marks_reply` its own way."""
    action = msg.get("action")
    if action == "catch":
        engine.catch(msg["id"], owner)
    elif action == "release":
        engine.release(msg["id"])
    elif action == "explain":      # to this client only: it is asking about the entry it just caught
        s = engine.find(msg["id"])
        if s:
            return {"type": "explain", "id": s.id, **engine.explain(s)}
    elif action == "live_pause":
        engine.pause_live()
    elif action == "live_resume":
        engine.resume_live()
    elif action == "dismiss":
        engine.dismiss(msg["id"])
    elif action == "toggle_presence":
        engine.toggle_presence()
    elif action == "desk":
        engine.desk(msg.get("kind"), msg.get("detail"))
    elif action == "playback":
        w = msg.get("window")
        seconds = WINDOWS.get(w) if isinstance(w, str) else None
        speed = msg.get("speed", "1")
        if seconds:
            engine.start_playback(seconds, trace=msg.get("trace") is True, speed=speed)
        elif isinstance(msg.get("from"), (int, float)) and isinstance(msg.get("to"), (int, float)):
            engine.play_range(msg["from"], msg["to"], speed=speed, trace=msg.get("trace") is True)
    elif action == "landmark_play":
        engine.landmark_play(msg.get("t"), msg.get("span"))
    elif action == "cue":
        engine.set_cue(msg.get("in"), msg.get("out"))
    elif action == "cue_clear":
        engine.cue_clear()
    elif action == "playback_seek":
        engine.seek_playback(msg.get("v"))
    elif action == "playback_speed":
        engine.set_playback_speed(msg.get("speed"))
    elif action == "playback_pause":
        engine.pause_playback()
    elif action == "playback_resume":
        engine.resume_playback()
    elif action == "playback_stop":
        engine.stop_playback()
    elif action == "set_pref":
        if isinstance(msg.get("key"), str):
            engine.set_pref(msg["key"], msg.get("value"))
    elif action == "set_lens":
        engine.set_lens(msg.get("code"))
    elif action == "set_floor":
        engine.set_floor(msg.get("key"), msg.get("floor"))
    elif action == "set_mute":
        engine.set_mute(msg.get("key"), msg.get("on"))
    elif action == "solo":
        engine.set_solo(msg.get("key"), msg.get("on"))
    elif action == "solo_clear":
        engine.solo_clear()
    elif action == "lens_save":
        engine.lens_save(msg.get("code"), msg.get("name"))
    elif action == "lens_delete":
        engine.lens_delete(msg.get("code"))
    elif action == "lens_restore":
        engine.lens_restore(msg.get("code"))
    elif action == "trace":
        engine.set_trace(msg.get("field"), msg.get("value"))
    elif action == "trace_clear":
        engine.trace_clear()
    elif action == "set_filter":
        engine.set_filter(msg.get("level", "all"))
    return None
