"""Colours: swappable palettes (hex → nearest xterm-256) and the named styles built from them."""
from __future__ import annotations

from typing import Dict, List, NamedTuple, Optional, Tuple, Union


class Style(NamedTuple):
    fg: int
    bg: int
    bold: bool = False
    italic: bool = False
    rev: bool = False


# ───────────────────────── palettes ─────────────────────────
def _p(**kw) -> Dict[str, str]:
    return kw


PALETTES: Dict[str, Dict[str, str]] = {
    "tokyonight": _p(bg="#1a1b26", bg_dark="#16161e", bg_hl="#292e42", bg_sel="#283457", fg="#c0caf5", dim="#737aa2", comment="#565f89",
                     blue="#7aa2f7", cyan="#7dcfff", green="#9ece6a", magenta="#bb9af7", orange="#ff9e64", red="#f7768e", yellow="#e0af68",
                     teal="#1abc9c", white="#ffffff", border="#3b4261", fborder="#29a4bd", pill="#15161e"),
    "tokyonight-storm": _p(bg="#24283b", bg_dark="#1f2335", bg_hl="#292e42", bg_sel="#2e3c64", fg="#c0caf5", dim="#737aa2", comment="#565f89",
                           blue="#7aa2f7", cyan="#7dcfff", green="#9ece6a", magenta="#bb9af7", orange="#ff9e64", red="#f7768e", yellow="#e0af68",
                           teal="#1abc9c", white="#ffffff", border="#3b4261", fborder="#29a4bd", pill="#1f2335"),
    "tokyonight-day": _p(bg="#e1e2e7", bg_dark="#d0d5e3", bg_hl="#c4c8da", bg_sel="#b7c1e3", fg="#3760bf", dim="#6172b0", comment="#848cb5",
                         blue="#2e7de9", cyan="#007197", green="#587539", magenta="#9854f1", orange="#b15c00", red="#f52a65", yellow="#8c6c3e",
                         teal="#118c74", white="#1a1b26", border="#a8aecb", fborder="#188092", pill="#e9e9ed"),
    "catppuccin": _p(bg="#1e1e2e", bg_dark="#181825", bg_hl="#313244", bg_sel="#45475a", fg="#cdd6f4", dim="#9399b2", comment="#6c7086",
                     blue="#89b4fa", cyan="#89dceb", green="#a6e3a1", magenta="#cba6f7", orange="#fab387", red="#f38ba8", yellow="#f9e2af",
                     teal="#94e2d5", white="#ffffff", border="#45475a", fborder="#74c7ec", pill="#11111b"),
    "gruvbox": _p(bg="#282828", bg_dark="#1d2021", bg_hl="#3c3836", bg_sel="#504945", fg="#ebdbb2", dim="#a89984", comment="#7c6f64",
                  blue="#83a598", cyan="#8ec07c", green="#b8bb26", magenta="#d3869b", orange="#fe8019", red="#fb4934", yellow="#fabd2f",
                  teal="#8ec07c", white="#fbf1c7", border="#504945", fborder="#83a598", pill="#1d2021"),
    "nord": _p(bg="#2e3440", bg_dark="#272c36", bg_hl="#3b4252", bg_sel="#434c5e", fg="#d8dee9", dim="#8f9bb3", comment="#616e88",
               blue="#81a1c1", cyan="#88c0d0", green="#a3be8c", magenta="#b48ead", orange="#d08770", red="#bf616a", yellow="#ebcb8b",
               teal="#8fbcbb", white="#eceff4", border="#4c566a", fborder="#88c0d0", pill="#2e3440"),
    "dracula": _p(bg="#282a36", bg_dark="#21222c", bg_hl="#343746", bg_sel="#44475a", fg="#f8f8f2", dim="#a9b0d0", comment="#6272a4",
                  blue="#bd93f9", cyan="#8be9fd", green="#50fa7b", magenta="#ff79c6", orange="#ffb86c", red="#ff5555", yellow="#f1fa8c",
                  teal="#8be9fd", white="#ffffff", border="#44475a", fborder="#bd93f9", pill="#21222c"),
    "rose-pine": _p(bg="#191724", bg_dark="#13111e", bg_hl="#1f1d2e", bg_sel="#26233a", fg="#e0def4", dim="#908caa", comment="#6e6a86",
                    blue="#9ccfd8", cyan="#9ccfd8", green="#95b1ac", magenta="#c4a7e7", orange="#ebbcba", red="#eb6f92", yellow="#f6c177",
                    teal="#31748f", white="#ffffff", border="#403d52", fborder="#c4a7e7", pill="#13111e"),
}
DEFAULT_THEME = "tokyonight"


def _rgb(h: str) -> Tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


_LEVELS = (0, 95, 135, 175, 215, 255)


def to256(h: str) -> int:
    r, g, b = _rgb(h)
    ci = [min(range(6), key=lambda i: abs(_LEVELS[i] - v)) for v in (r, g, b)]
    cube = 16 + 36 * ci[0] + 6 * ci[1] + ci[2]
    cr, cg, cb = (_LEVELS[i] for i in ci)
    d_cube = (cr - r) ** 2 + (cg - g) ** 2 + (cb - b) ** 2
    gray_i = max(0, min(23, round((((r + g + b) / 3) - 8) / 10)))
    gv = 8 + 10 * gray_i
    d_gray = 3 * (gv - (r + g + b) / 3) ** 2 + 0
    d_gray = (gv - r) ** 2 + (gv - g) ** 2 + (gv - b) ** 2
    return 232 + gray_i if d_gray < d_cube else cube


def _mix(a: str, b: str, t: float) -> str:
    ra, rb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ra, rb))


# ───────────────────────── live state (mutated in place by apply) ─────────────────────────
ST: Dict[str, Style] = {}
C: Dict[str, int] = {}
LOGO_GRADIENT: List[int] = []
BG = BG_DARK = BG_HL = BG_SEL = BG_FLOAT = BG_BAR = 0
CURRENT = ""
IS_LIGHT = False


def apply(name: str) -> bool:
    """Switch palette (in place, so every module sees the new colours). Returns False for unknown names."""
    global BG, BG_DARK, BG_HL, BG_SEL, BG_FLOAT, BG_BAR, CURRENT, IS_LIGHT
    pal = PALETTES.get(name)
    if pal is None:
        return False
    n = {k: to256(v) for k, v in pal.items()}
    bg_bar = to256(_mix(pal["bg"], pal["bg_hl"], 0.5))
    BG, BG_DARK, BG_HL, BG_SEL, BG_FLOAT, BG_BAR = n["bg"], n["bg_dark"], n["bg_hl"], n["bg_sel"], bg_bar, bg_bar
    C.clear()
    C.update(fg=n["fg"], dim=n["dim"], comment=n["comment"], blue=n["blue"], cyan=n["cyan"], green=n["green"], magenta=n["magenta"],
             orange=n["orange"], red=n["red"], yellow=n["yellow"], teal=n["teal"], white=n["white"], border=n["border"],
             fborder=n["fborder"], pill=n["pill"], black=n["pill"])
    steps = 10
    LOGO_GRADIENT[:] = [to256(_mix(pal["blue"], pal["magenta"], i / (steps - 1))) for i in range(steps)]
    st: Dict[str, Style] = {}
    for c in ("blue", "cyan", "green", "magenta", "orange", "red", "yellow", "teal", "dim", "comment"):
        st[c] = Style(C[c], BG)
        st[c + "_b"] = Style(C[c], BG, True)
    st.update({
        "base": Style(C["fg"], BG), "title": Style(C["white"], BG, True), "border": Style(C["border"], BG),
        "float": Style(C["fg"], BG_FLOAT), "fborder": Style(C["fborder"], BG_FLOAT), "ftitle": Style(C["blue"], BG_FLOAT, True),
        "fdim": Style(C["dim"], BG_FLOAT), "fsel": Style(C["white"], BG_SEL, True), "fmatch": Style(C["orange"], BG_FLOAT, True),
        "fmatch_sel": Style(C["orange"], BG_SEL, True), "fgreen": Style(C["green"], BG_FLOAT), "forange": Style(C["orange"], BG_FLOAT),
        "fblue": Style(C["blue"], BG_FLOAT, True), "fmag": Style(C["magenta"], BG_FLOAT, True), "fred": Style(C["red"], BG_FLOAT),
        "acc": Style(C["yellow"], BG, True), "ok": Style(C["green"], BG, True), "warn": Style(C["orange"], BG, True),
        "bad": Style(C["red"], BG, True), "sec": Style(C["blue"], BG, True), "chip": Style(C["cyan"], BG_HL),
        "barf": Style(C["blue"], BG), "bare": Style(BG_SEL, BG),
        "kw": Style(C["magenta"], BG, False, True), "fn": Style(C["blue"], BG), "type": Style(C["yellow"], BG),
        "const": Style(C["orange"], BG), "str": Style(C["green"], BG), "num": Style(C["orange"], BG),
        "com": Style(C["comment"], BG, False, True), "dec": Style(C["cyan"], BG), "selfkw": Style(C["red"], BG, False, True),
        "def_fn": Style(C["blue"], BG, True), "def_cls": Style(C["yellow"], BG, True), "lnr": Style(C["comment"], BG),
        "lnr_cur": Style(C["orange"], BG, True),
        "tab": Style(C["dim"], BG_DARK), "tab_on": Style(C["white"], BG, True), "tab_mark": Style(C["blue"], BG, True),
        "tab_bar": Style(C["comment"], BG_DARK), "tab_changed": Style(C["orange"], BG_DARK, True),
        "line_bar": Style(C["fg"], BG_BAR), "line_dim": Style(C["dim"], BG_BAR), "line_green": Style(C["green"], BG_BAR),
        "line_red": Style(C["red"], BG_BAR, True), "line_orange": Style(C["orange"], BG_BAR), "line_blue": Style(C["blue"], BG_BAR),
        "pill_normal": Style(C["pill"], C["blue"], True), "pill_cmd": Style(C["pill"], C["orange"], True),
        "pill_search": Style(C["pill"], C["green"], True), "pill_find": Style(C["pill"], C["magenta"], True),
        "cmd": Style(C["fg"], BG), "cmd_dim": Style(C["dim"], BG),
        "sign_add": Style(C["green"], BG), "sign_mod": Style(C["yellow"], BG), "sign_del": Style(C["red"], BG),
        "hl_line": Style(C["fg"], BG_HL), "search_hit": Style(C["pill"], C["yellow"], True), "sticky": Style(C["blue"], BG_HL, True),
        "tree_dir": Style(C["blue"], BG, True), "tree_file": Style(C["fg"], BG), "tree_sel": Style(C["white"], BG_SEL, True),
        "dash_key": Style(C["magenta"], BG, True), "dash_dim": Style(C["comment"], BG),
    })
    ST.clear()
    ST.update(st)
    CURRENT = name
    IS_LIGHT = name.endswith("day")
    return True


apply(DEFAULT_THEME)


def resolve(style: Union[str, Style]) -> Style:
    return ST[style] if isinstance(style, str) else style


def S(style: Union[str, Style], bg: Optional[int] = None, fg: Optional[int] = None,
      bold: Optional[bool] = None, italic: Optional[bool] = None, rev: Optional[bool] = None) -> Style:
    s = resolve(style)
    return Style(s.fg if fg is None else fg, s.bg if bg is None else bg, s.bold if bold is None else bold,
                 s.italic if italic is None else italic, s.rev if rev is None else rev)
