"""Colours (tokyonight-night, mapped to xterm-256) and named styles."""
from __future__ import annotations

from typing import Dict, NamedTuple, Optional, Union


class Style(NamedTuple):
    fg: int
    bg: int
    bold: bool = False
    italic: bool = False
    rev: bool = False


BG, BG_DARK, BG_HL, BG_SEL, BG_FLOAT, BG_BAR = 234, 233, 236, 238, 235, 235
C = dict(fg=189, dim=103, comment=60, blue=111, cyan=117, green=149, magenta=141, orange=215, red=204,
         yellow=179, teal=79, white=255, black=233, border=60, fborder=74)

ST: Dict[str, Style] = {}
for _n in ("blue", "cyan", "green", "magenta", "orange", "red", "yellow", "teal", "dim", "comment"):
    ST[_n] = Style(C[_n], BG)
    ST[_n + "_b"] = Style(C[_n], BG, True)
ST.update({
    "base": Style(C["fg"], BG), "title": Style(C["white"], BG, True), "border": Style(C["border"], BG),
    "float": Style(C["fg"], BG_FLOAT), "fborder": Style(C["fborder"], BG_FLOAT), "ftitle": Style(C["blue"], BG_FLOAT, True),
    "fdim": Style(C["dim"], BG_FLOAT), "fsel": Style(C["white"], BG_SEL, True), "fmatch": Style(C["orange"], BG_FLOAT, True),
    "fmatch_sel": Style(C["orange"], BG_SEL, True), "fgreen": Style(C["green"], BG_FLOAT), "forange": Style(C["orange"], BG_FLOAT),
    "fblue": Style(C["blue"], BG_FLOAT, True), "fmag": Style(C["magenta"], BG_FLOAT, True), "fred": Style(C["red"], BG_FLOAT),
    # semantic aliases used by the pages
    "acc": Style(C["yellow"], BG, True), "ok": Style(C["green"], BG, True), "warn": Style(C["orange"], BG, True),
    "bad": Style(C["red"], BG, True), "sec": Style(C["blue"], BG, True), "chip": Style(C["cyan"], BG_HL),
    "barf": Style(C["blue"], BG), "bare": Style(238, BG),
    # code
    "kw": Style(C["magenta"], BG, False, True), "fn": Style(C["blue"], BG), "type": Style(C["yellow"], BG),
    "const": Style(C["orange"], BG), "str": Style(C["green"], BG), "num": Style(C["orange"], BG),
    "com": Style(C["comment"], BG, False, True), "dec": Style(C["cyan"], BG), "selfkw": Style(C["red"], BG, False, True),
    "def_fn": Style(C["blue"], BG, True), "def_cls": Style(C["yellow"], BG, True), "lnr": Style(C["comment"], BG),
    "lnr_cur": Style(C["orange"], BG, True),
    # chrome
    "tab": Style(C["dim"], BG_DARK), "tab_on": Style(C["white"], BG, True), "tab_mark": Style(C["blue"], BG, True),
    "tab_bar": Style(C["comment"], BG_DARK), "tab_changed": Style(C["orange"], BG_BAR, True),
    "line_bar": Style(C["fg"], BG_BAR), "line_dim": Style(C["dim"], BG_BAR), "line_green": Style(C["green"], BG_BAR),
    "line_red": Style(C["red"], BG_BAR, True), "line_orange": Style(C["orange"], BG_BAR), "line_blue": Style(C["blue"], BG_BAR),
    "pill_normal": Style(235, C["blue"], True), "pill_cmd": Style(235, C["orange"], True),
    "pill_search": Style(235, C["green"], True), "pill_find": Style(235, C["magenta"], True),
    "cmd": Style(C["fg"], BG), "cmd_dim": Style(C["dim"], BG),
    "sign_add": Style(C["green"], BG), "sign_mod": Style(C["yellow"], BG), "sign_del": Style(C["red"], BG),
    "hl_line": Style(C["fg"], BG_HL), "search_hit": Style(235, C["yellow"], True), "sticky": Style(C["blue"], BG_HL, True),
    "tree_dir": Style(C["blue"], BG, True), "tree_file": Style(C["fg"], BG), "tree_sel": Style(C["white"], BG_SEL, True),
    "dash_key": Style(C["magenta"], BG, True), "dash_dim": Style(C["comment"], BG),
})
LOGO_GRADIENT = [75, 75, 111, 111, 105, 105, 141, 141, 177, 177]


def resolve(style: Union[str, Style]) -> Style:
    return ST[style] if isinstance(style, str) else style


def S(style: Union[str, Style], bg: Optional[int] = None, fg: Optional[int] = None,
      bold: Optional[bool] = None, italic: Optional[bool] = None, rev: Optional[bool] = None) -> Style:
    s = resolve(style)
    return Style(s.fg if fg is None else fg, s.bg if bg is None else bg, s.bold if bold is None else bold,
                 s.italic if italic is None else italic, s.rev if rev is None else rev)
