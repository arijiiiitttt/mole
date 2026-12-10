"""Telescope-style picker: items + fuzzy query + preview. Sources are plain functions."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

from .fuzzy import rank


@dataclass
class Item:
    label: str                  # shown in the list
    text: str                   # what the fuzzy matcher sees
    path: str = ""
    line: int = 0
    kind: str = ""
    detail: str = ""
    payload: object = None


class Picker:
    def __init__(self, kind: str, title: str, items: Optional[Sequence[Item]] = None,
                 live: Optional[Callable[[str], List[Item]]] = None, query: str = ""):
        self.kind, self.title = kind, title
        self.items = list(items or [])
        self.live = live
        self.query = query
        self.sel = 0
        self.top = 0
        self.results: List[Tuple[int, Item, List[int]]] = []
        self.refresh()

    def refresh(self) -> None:
        if self.live is not None:
            self.results = [(0, i, []) for i in self.live(self.query)]
        elif not self.query.strip():
            self.results = [(0, i, []) for i in self.items[:400]]
        else:
            self.results = rank(self.items, self.query, lambda i: i.text, 400)
        self.sel = 0
        self.top = 0

    def current(self) -> Optional[Item]:
        return self.results[self.sel][1] if 0 <= self.sel < len(self.results) else None

    def move(self, d: int) -> None:
        if self.results:
            self.sel = max(0, min(len(self.results) - 1, self.sel + d))


def grep_live(proj) -> Callable[[str], List[Item]]:
    """Live grep over every analysed file (case-insensitive unless the query has capitals)."""
    def run(q: str) -> List[Item]:
        q = q.strip()
        if len(q) < 2:
            return []
        try:
            rx = re.compile(re.escape(q), 0 if any(c.isupper() for c in q) else re.IGNORECASE)
        except re.error:
            return []
        out: List[Item] = []
        for p, f in proj.files.items():
            if not rx.search(f.text):                       # C-speed whole-file prefilter
                continue
            for i, ln in enumerate(f.text.splitlines(), 1):
                if rx.search(ln):
                    out.append(Item(f"{p}:{i}", f"{p} {ln}", p, i, "grep", ln.strip()[:160]))
                    if len(out) >= 300:
                        return out
        return out
    return run
