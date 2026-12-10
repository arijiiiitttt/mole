"""Drawing surface abstraction: real curses, or a plain grid for tests / headless rendering."""
from __future__ import annotations

from typing import Dict, List, Tuple, Union

from .theme import Style, ST, S, resolve

Seg = Tuple[str, Union[str, Style]]
Line = List[Seg]

ROUND = dict(tl="╭", tr="╮", bl="╰", br="╯", h="─", v="│")
SQUARE = dict(tl="┌", tr="┐", bl="└", br="┘", h="─", v="│")


def seg_len(line: Line) -> int:
    return sum(len(t) for t, _ in line)


class Canvas:
    def __init__(self, h: int, w: int):
        self.h, self.w = h, w

    def put(self, y: int, x: int, text: str, style: Union[str, Style] = "base") -> None:
        raise NotImplementedError

    def fill(self, y: int, x: int, w: int, style: Union[str, Style] = "base", h: int = 1) -> None:
        for i in range(h):
            self.put(y + i, x, " " * max(0, w), style)

    def segs(self, y: int, x: int, width: int, segs: Line, bg: int = None) -> int:
        """Draw segments left to right (clipped to `width`); returns the x after the last char."""
        cx = x
        for text, style in segs:
            if cx >= x + width:
                break
            text = text[: x + width - cx]
            self.put(y, cx, text, S(style, bg=bg) if bg is not None else style)
            cx += len(text)
        return cx

    def box(self, y: int, x: int, h: int, w: int, style: Union[str, Style] = "fborder", title: str = "",
            title_style: Union[str, Style] = "ftitle", fill: Union[str, Style, None] = "float", rounded: bool = True) -> None:
        if h < 2 or w < 2:
            return
        ch = ROUND if rounded else SQUARE
        if fill is not None:
            self.fill(y, x, w, fill, h)
        self.put(y, x, ch["tl"] + ch["h"] * (w - 2) + ch["tr"], style)
        for i in range(1, h - 1):
            self.put(y + i, x, ch["v"], style)
            self.put(y + i, x + w - 1, ch["v"], style)
        self.put(y + h - 1, x, ch["bl"] + ch["h"] * (w - 2) + ch["br"], style)
        if title:
            t = f" {title} "[: w - 4]
            self.put(y, x + 2, t, title_style)


class GridCanvas(Canvas):
    def __init__(self, h: int, w: int):
        super().__init__(h, w)
        base = resolve("base")
        self.cells = [[(" ", base) for _ in range(w)] for _ in range(h)]

    def put(self, y: int, x: int, text: str, style: Union[str, Style] = "base") -> None:
        if not 0 <= y < self.h:
            return
        st = resolve(style)
        for i, ch in enumerate(text):
            if 0 <= x + i < self.w:
                self.cells[y][x + i] = (ch, st)

    def text(self) -> str:
        return "\n".join("".join(c for c, _ in row).rstrip() for row in self.cells)

    def row(self, y: int) -> str:
        return "".join(c for c, _ in self.cells[y])

    def style_at(self, y: int, x: int) -> Style:
        return self.cells[y][x][1]


class PairCache:
    """Lazily allocates curses colour pairs for (fg, bg) combinations."""

    def __init__(self, rich: bool):
        self.rich = rich
        self.pairs: Dict[Tuple[int, int], int] = {}

    def attr(self, st: Style) -> int:
        import curses
        key = (st.fg, st.bg)
        pid = self.pairs.get(key)
        if pid is None:
            pid = len(self.pairs) + 1
            if pid >= getattr(curses, "COLOR_PAIRS", 64):
                pid = 1
            else:
                f, b = (st.fg, st.bg) if self.rich else (_to8(st.fg), _to8(st.bg))
                try:
                    curses.init_pair(pid, f, b)
                except curses.error:
                    pid = 1
            self.pairs[key] = pid
        a = curses.color_pair(pid)
        if st.bold:
            a |= curses.A_BOLD
        if st.italic and hasattr(curses, "A_ITALIC"):
            a |= curses.A_ITALIC
        if st.rev:
            a |= curses.A_REVERSE
        return a


def _to8(n: int) -> int:
    if n < 0:
        return -1
    if n < 16:
        return n % 8
    if n >= 232:
        return 0 if n < 240 else 7
    n -= 16
    r, g, b = n // 36, (n // 6) % 6, n % 6
    return (1 if r > 2 else 0) | (2 if g > 2 else 0) | (4 if b > 2 else 0)


class CursesCanvas(Canvas):
    def __init__(self, scr, cache: PairCache):
        h, w = scr.getmaxyx()
        super().__init__(h, w)
        self.scr, self.cache = scr, cache

    def put(self, y: int, x: int, text: str, style: Union[str, Style] = "base") -> None:
        if not 0 <= y < self.h or x >= self.w or not text:
            return
        if x < 0:
            text, x = text[-x:], 0
        text = text[: self.w - x]
        try:
            self.scr.addstr(y, x, text, self.cache.attr(resolve(style)))
        except Exception:                      # writing the bottom-right cell raises; harmless
            pass
