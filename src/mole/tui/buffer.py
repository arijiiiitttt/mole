"""A read-only source buffer with a cursor, vim-style motions, in-file search and cached highlighting."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..model import SourceFile, Symbol
from .canvas import Line
from .highlight import highlight

WORD = re.compile(r"[A-Za-z_]\w*")
CONTAINERS = {"class", "struct", "interface", "trait", "enum", "impl", "module", "object", "namespace"}


class Buffer:
    def __init__(self, f: SourceFile):
        self.path, self.lang = f.path, f.lang
        self.line = self.col = self.top = 0
        self.pattern: Optional[re.Pattern] = None
        self.pattern_text = ""
        self.signs: Dict[int, str] = {}
        self.changed = False
        self.deleted = False
        self._hl: Optional[List[Line]] = None
        self.set_file(f)

    def set_file(self, f: SourceFile) -> None:
        self.sha = f.sha
        self.lines = [ln.expandtabs(4) for ln in f.text.splitlines()] or [""]
        self.symbols: List[Symbol] = sorted(f.symbols, key=lambda s: (s.line, -s.end))
        self._hl = None
        self.line = min(self.line, len(self.lines) - 1)
        self.clamp_col()

    # ── highlighting ──
    def segs(self) -> List[Line]:
        if self._hl is None:
            if len(self.lines) <= 12000:
                self._hl = highlight(self.lines, self.lang, self.symbols)
            else:
                self._hl = [[(ln, "base")] for ln in self.lines]
        return self._hl

    # ── cursor helpers ──
    def clamp_col(self) -> None:
        n = len(self.lines[self.line])
        self.col = max(0, min(self.col, max(0, n - 1)))

    def goto(self, line: int, col: int = 0) -> None:
        self.line = max(0, min(len(self.lines) - 1, line))
        self.col = col
        self.clamp_col()

    def move(self, dy: int = 0, dx: int = 0) -> None:
        if dy:
            self.line = max(0, min(len(self.lines) - 1, self.line + dy))
        self.col += dx
        self.clamp_col()

    def word_at(self, line: Optional[int] = None, col: Optional[int] = None) -> str:
        line = self.line if line is None else line
        col = self.col if col is None else col
        text = self.lines[line]
        for m in WORD.finditer(text):
            if m.start() <= col < m.end():
                return m.group()
        nxt = WORD.search(text, col)
        return nxt.group() if nxt else ""

    def word_context(self) -> Tuple[str, str]:
        """(word under cursor, receiver before it: 'self', 'obj', or '' for a bare name)."""
        text = self.lines[self.line]
        for m in WORD.finditer(text):
            if m.start() <= self.col < m.end() or (self.col < m.start() and not text[:m.start()].strip() is None):
                pre = text[:m.start()]
                r = re.search(r"([A-Za-z_]\w*)\s*(?:\.|->|::)\s*$", pre)
                return m.group(), (r.group(1) if r else "")
        return "", ""

    def next_word(self) -> None:
        for ln in range(self.line, min(len(self.lines), self.line + 200)):
            start = self.col + 1 if ln == self.line else 0
            text = self.lines[ln]
            cur = self.col if ln == self.line else -1
            for m in re.finditer(r"\w+|[^\w\s]+", text):
                if m.start() >= start and m.start() > cur:
                    self.line, self.col = ln, m.start()
                    return
        self.line, self.col = len(self.lines) - 1, 0
        self.clamp_col()

    def prev_word(self) -> None:
        for ln in range(self.line, max(-1, self.line - 200), -1):
            text = self.lines[ln]
            limit = self.col if ln == self.line else len(text) + 1
            starts = [m.start() for m in re.finditer(r"\w+|[^\w\s]+", text) if m.start() < limit]
            if starts:
                self.line, self.col = ln, starts[-1]
                return
        self.line, self.col = 0, 0

    def paragraph(self, d: int) -> None:
        i = self.line + d
        n = len(self.lines)
        while 0 <= i < n and not self.lines[i].strip():
            i += d
        while 0 <= i < n and self.lines[i].strip():
            i += d
        self.goto(max(0, min(n - 1, i)))

    # ── symbols ──
    def enclosing(self, line: Optional[int] = None) -> List[Symbol]:
        ln = (self.line if line is None else line) + 1
        return sorted((s for s in self.symbols if s.line <= ln <= (s.end or s.line)), key=lambda s: s.line)

    def next_def(self, d: int) -> None:
        lines = sorted({s.line for s in self.symbols})
        cur = self.line + 1
        tgt = next((x for x in lines if x > cur), None) if d > 0 else next((x for x in reversed(lines) if x < cur), None)
        if tgt:
            self.goto(tgt - 1)

    # ── search ──
    def set_pattern(self, text: str) -> bool:
        self.pattern_text = text
        if not text:
            self.pattern = None
            return False
        flags = 0 if any(c.isupper() for c in text) else re.IGNORECASE
        try:
            self.pattern = re.compile(text, flags)
        except re.error:
            self.pattern = re.compile(re.escape(text), flags)
        return True

    def find(self, d: int = 1) -> bool:
        if not self.pattern:
            return False
        n = len(self.lines)
        for step in range(0, n + 1):
            ln = (self.line + d * step) % n
            for m in (list(self.pattern.finditer(self.lines[ln])) if d > 0 else reversed(list(self.pattern.finditer(self.lines[ln])))):
                after = (ln, m.start()) > (self.line, self.col) if d > 0 else (ln, m.start()) < (self.line, self.col)
                if step > 0 or after:
                    if step == 0 and not after:
                        continue
                    self.line, self.col = ln, m.start()
                    return True
        return False

    def matches_in(self, ln: int) -> List[Tuple[int, int]]:
        if not self.pattern or not (0 <= ln < len(self.lines)):
            return []
        return [(m.start(), m.end()) for m in self.pattern.finditer(self.lines[ln]) if m.end() > m.start()]

    # ── viewport ──
    def ensure_visible(self, height: int, scrolloff: int = 4) -> None:
        so = min(scrolloff, max(0, height // 2 - 1))
        if self.line < self.top + so:
            self.top = max(0, self.line - so)
        if self.line > self.top + height - 1 - so:
            self.top = self.line - height + 1 + so
        self.top = max(0, min(self.top, max(0, len(self.lines) - height)))

    def percent(self) -> str:
        n = len(self.lines)
        if n <= 1 or self.top == 0 and self.line < 1:
            return "Top"
        return "Bot" if self.line >= n - 1 else f"{self.line * 100 // max(1, n - 1)}%"
