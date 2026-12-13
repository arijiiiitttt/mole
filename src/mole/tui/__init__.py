"""`mole tui` — LazyVim-style terminal UI (curses, standard library only)."""
from __future__ import annotations

import os
from typing import Optional

from .app import App
from .canvas import Canvas, CursesCanvas, GridCanvas, PairCache
from .theme import ST

__all__ = ["App", "Canvas", "GridCanvas", "run"]


def _ensure_utf8_locale() -> None:
    """curses only draws box characters / icons correctly when the C locale is UTF-8."""
    import locale
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    if "utf" not in (locale.getpreferredencoding(False) or "").lower():
        for loc in ("C.UTF-8", "en_US.UTF-8", "UTF-8"):
            try:
                locale.setlocale(locale.LC_ALL, loc)
                break
            except locale.Error:
                continue


def run(proj, build_kwargs: Optional[dict] = None, watch: bool = True, interval: float = 1.0,
        start_view: str = "dash", since: str = "12 months ago", nerd: bool = False, loaded_in: float = 0.0,
        theme: Optional[str] = None, session: bool = True) -> None:
    import curses
    _ensure_utf8_locale()
    os.environ.setdefault("ESCDELAY", "25")
    from ..watch import Watcher

    def _main(scr) -> None:
        curses.curs_set(0)
        curses.start_color()
        curses.use_default_colors()
        cache = PairCache(curses.COLORS >= 256)
        scr.bkgd(" ", cache.attr(ST["base"]))
        scr.keypad(True)
        scr.timeout(100)
        try:
            curses.mousemask(curses.ALL_MOUSE_EVENTS)
            curses.mouseinterval(0)
        except curses.error:
            pass
        app = App(proj, since=since, nerd=nerd, loaded_in=loaded_in)
        if theme and app.set_theme(theme, persist=False):
            cache.reset()
            scr.bkgd(" ", cache.attr(ST["base"]))
        if session:
            n = app.restore_session()
            if n:
                app.notify(f"Restored {n} buffer(s) from your last session", "info", "session", 4)
        if start_view != "dash":
            app._page(start_view)
        if watch and build_kwargs is not None:
            w = Watcher(proj.root, build_kwargs, app.on_event, proj, interval)
            app.watcher = w
            w.start()
        else:
            app.watching = False
        try:
            while not app.quit:
                if app.tick():
                    app.dirty = True
                if app.theme_dirty:
                    app.theme_dirty = False
                    cache.reset()
                    scr.bkgd(" ", cache.attr(ST["base"]))
                    app.dirty = True
                if app.dirty:
                    scr.erase()
                    app.dirty = False
                    app.draw(CursesCanvas(scr, cache))
                    scr.refresh()
                k = scr.getch()
                if k == -1:
                    continue
                if k == curses.KEY_RESIZE:
                    app.dirty = True
                elif k == curses.KEY_MOUSE:
                    try:
                        _, mx, my, _, bstate = curses.getmouse()
                        app.mouse(my, mx, bstate)
                    except curses.error:
                        pass
                else:
                    app.handle(k)
        finally:
            if session:
                app.save_session()
            if app.watcher:
                app.watcher.stop()

    curses.wrapper(_main)
