"""`mole tui` — LazyVim-style terminal UI (curses, standard library only)."""
from __future__ import annotations

import os
from typing import Optional

from .app import App
from .canvas import Canvas, CursesCanvas, GridCanvas, PairCache
from .theme import ST

__all__ = ["App", "Canvas", "GridCanvas", "run"]


def run(proj, build_kwargs: Optional[dict] = None, watch: bool = True, interval: float = 1.0,
        start_view: str = "dash", since: str = "12 months ago", nerd: bool = False, loaded_in: float = 0.0) -> None:
    import curses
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
            if app.watcher:
                app.watcher.stop()

    curses.wrapper(_main)
