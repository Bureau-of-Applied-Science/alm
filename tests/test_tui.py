import time

from alm.engine import RainEngine
from alm.tui import LogRainApp, RainView, head_col


async def test_tui_click_catch_and_escape_release():
    engine = RainEngine(mock=False)
    await engine.start()
    app = LogRainApp(engine)
    async with app.run_test(size=(160, 40)) as pilot:
        s = engine.ingest("error", "kernel", "tui smoke message")
        await pilot.pause(1.0)
        view = app.query_one(RainView)
        lane = view.display_lane[s.id]
        # Hold the live view first so the target stands still. Aiming at a moving stream (about 14 columns a
        # second) failed whenever the machine was slow enough for the head to pass the aimed column before the
        # click landed (a real flake, 2026-11-27). What this test proves is that a click on a stream's cells
        # catches that stream, not how fast the machine is.
        assert engine.pause_live()
        await pilot.pause(0.2)
        x = int(head_col(s, time.monotonic(), view.size.width)) + 3     # inside the head/source block
        assert 0 <= x < view.size.width, "stream should be on screen by now"
        await pilot.click(RainView, offset=(x, lane))
        await pilot.pause(0.3)
        assert s.caught and view.caught_stream_id == s.id
        await pilot.press("escape")
        await pilot.pause(0.3)
        assert not s.caught and view.caught_stream_id is None
    engine.stop()


async def test_tui_timeline_keys_cycle_pause_and_return_to_live():
    from alm.history import History
    h = History(":memory:")
    engine = RainEngine(mock=False, history=h)
    engine.set_pref("skip_quiet", False)             # an empty window would otherwise fast-forward to its end at once
    await engine.start()
    app = LogRainApp(engine)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("t")
        await pilot.pause(0.3)
        assert engine.playback and engine.playback.window_s == 300
        status = str(app.query_one("#status").render())
        assert "◷" in status and "-5m" in status

        await pilot.press("t")
        await pilot.pause(0.2)
        assert engine.playback.window_s == 1800            # next window

        await pilot.press("p")
        await pilot.pause(0.2)
        assert engine.playback.paused and "paused" in str(app.query_one("#status").render())
        await pilot.press("p")
        await pilot.pause(0.2)
        assert not engine.playback.paused

        await pilot.press("x")
        await pilot.pause(0.2)
        assert engine.playback is None
        assert "streaming" in str(app.query_one("#status").render())
    engine.stop()


async def test_tui_timeline_without_history_does_not_crash():
    engine = RainEngine(mock=False)
    await engine.start()
    app = LogRainApp(engine)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.press("t")
        await pilot.pause(0.2)
        assert engine.playback is None
    engine.stop()


async def test_tui_skips_ghosts_marks_traced_and_lets_lens_dismissals_fade():
    from alm.entry import Entry, facts
    from alm.tui import ACCENT_CATCH, chip_chars
    engine = RainEngine(mock=False)
    await engine.start()
    app = LogRainApp(engine)
    async with app.run_test(size=(160, 40)) as pilot:
        engine.set_lens("L4")
        ghost = engine.ingest_entry(Entry("info", "caddy", "ghostly", None, family="web"))
        engine.set_trace("ip", "198.51.100.7")
        traced = engine.ingest_entry(Entry("error", "sshd", "from 198.51.100.7", None, family="security",
                                           fields=facts(ip="198.51.100.7")))
        cron = engine.ingest_entry(Entry("error", "CRON", "job", None, family="system"))
        await pilot.pause(0.3)
        view = app.query_one(RainView)
        assert ghost.ghost and ghost.id not in view.display_lane
        assert traced.id in view.display_lane and chip_chars(traced, time.monotonic())[0][1] == ACCENT_CATCH
        engine.set_pref("lenses", engine.prefs["lenses"] + [
            {"code": "L5", "name": "NOSYS", "floors": {}, "mute": ["family:system"]}])
        engine.set_lens("L5")
        assert cron.dismiss_start is not None                    # the TUI draws the engine's fade
        await pilot.pause(1.0)
        assert cron.id not in view.display_lane
    engine.stop()


def test_the_terminal_palette_meets_the_legibility_floor():
    """DESIGN 4.10 for the TUI: every text colour 4.5:1 on its background (no DOM, so the colours themselves)."""
    import re
    from alm import tui

    def lum(c):
        f = lambda v: v / 255 / 12.92 if v / 255 <= 0.03928 else ((v / 255 + 0.055) / 1.055) ** 2.4
        return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])

    def ratio(a, b):
        x, y = sorted((lum(a), lum(b)), reverse=True)
        return (x + 0.05) / (y + 0.05)

    text = [tui.INK_DIM, tui.ACCENT_CATCH, tui.ACCENT_REPLAY, *tui.LEVEL_COLOR.values(), *tui.MSG_COLOR.values()]
    for c in text:
        assert ratio(c, tui.BG) >= 4.5, c
    css = tui.DetailScreen.DEFAULT_CSS + tui.LogRainApp.DEFAULT_CSS
    panel = (14, 21, 16)
    for m in re.finditer(r"(?<!background: )(?<!border: round )rgb\((\d+),(\d+),(\d+)\)", css):
        c = tuple(int(x) for x in m.groups())
        if c in ((11, 16, 13), panel):
            continue
        assert ratio(c, panel) >= 4.5, c
