"""Live watching: poll a cheap fingerprint of the tree, rebuild only when it changes.

Polling (stdlib only) is portable and fast enough: the fingerprint is one `stat` per source
file, and rebuilds reuse the per-file analysis cache, so only changed files are re-parsed.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional

from .core import Project, build_project
from .diffmap import Change, Event, diff_projects, diff_snapshots
from .scanner import snapshot


class Watcher(threading.Thread):
    def __init__(self, root: Path, build_kwargs: Dict, on_event: Callable[[Event, Optional[Project]], None],
                 proj: Optional[Project] = None, interval: float = 1.0, settle: float = 0.35):
        super().__init__(daemon=True)
        self.root = Path(root).resolve()
        self.kw = build_kwargs
        self.on_event = on_event
        self.proj = proj
        self.interval, self.settle = interval, settle
        self.paused = False
        self._halt = threading.Event()
        self._force = threading.Event()
        self._snap_kw = dict(exclude=build_kwargs.get("exclude", ()), max_file_kb=build_kwargs.get("max_file_kb", 1024),
                             langs=build_kwargs.get("langs"), include_vendored=build_kwargs.get("include_vendored", False))
        self.snap = snapshot(self.root, **self._snap_kw)

    def stop(self) -> None:
        self._halt.set()

    def refresh_now(self) -> None:
        self._force.set()

    def _rebuild(self, ch: Change) -> None:
        try:
            old = self.proj
            new = build_project(str(self.root), **self.kw)
            ev = diff_projects(old, new, ch)
            self.proj = new
            self.on_event(ev, new)
        except Exception as e:                                   # never kill the watcher
            self.on_event(Event(when=time.strftime("%H:%M:%S"), error=f"{e.__class__.__name__}: {e}"), None)

    def run(self) -> None:
        while not self._halt.is_set():
            forced = self._force.wait(self.interval)
            if self._halt.is_set():
                return
            if self.paused and not forced:
                continue
            self._force.clear()
            new = snapshot(self.root, **self._snap_kw)
            ch = diff_snapshots(self.snap, new)
            if not ch and not forced:
                continue
            for _ in range(6):                                   # let an editor / git finish writing
                time.sleep(self.settle)
                again = snapshot(self.root, **self._snap_kw)
                if again == new:
                    break
                new = again
            ch = diff_snapshots(self.snap, new)
            self.snap = new
            if ch or forced:
                self._rebuild(ch)
