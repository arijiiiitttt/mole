"""Small, fast, language-agnostic syntax highlighter (regex tokens + block-comment/docstring state)."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..analyzer import fam
from ..model import Symbol

Seg = Tuple[str, str]

KW = {
    "python": "and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case None True False",
    "js": "async await break case catch class const continue debugger default delete do else export extends finally for function if import in instanceof let new null of return static super switch this throw try typeof undefined var void while with yield true false interface type enum implements namespace readonly public private protected abstract as from",
    "c": "auto break case const continue default do else enum extern for goto if inline register return sizeof static struct switch typedef union volatile while class namespace template typename public private protected virtual override new delete using nullptr true false NULL try catch throw operator this",
    "go": "break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var nil true false",
    "rust": "as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while",
    "jvm": "abstract as assert break case catch class const continue default do else enum extends final finally for fun if implements import in instanceof interface is new null object override package private protected public return static super switch this throw throws try val var void when while true false namespace using internal sealed record struct readonly async await def trait lazy",
    "ruby": "alias and begin break case class def defined? do else elsif end ensure false for if in module next nil not or redo rescue retry return self super then true undef unless until when while yield require require_relative",
    "php": "abstract and array as break case catch class clone const continue declare default do echo else elseif extends final finally for foreach function global if implements include interface namespace new null or private protected public require return static switch throw trait try use var while yield true false",
    "lua": "and break do else elseif end false for function goto if in local nil not or repeat return then true until while",
    "shell": "if then else elif fi for while until do done case esac function in return export local readonly source echo exit set unset",
    "generic": "if else for while return function def fn func class struct interface enum import from use module end do then let const var true false null nil new this self public private static",
}
FAMILY_KW = {"python": "python", "javascript": "js", "typescript": "js", "c": "c", "cpp": "c", "go": "go", "rust": "rust",
             "java": "jvm", "kotlin": "jvm", "scala": "jvm", "csharp": "jvm", "groovy": "jvm", "dart": "jvm", "swift": "jvm",
             "ruby": "ruby", "php": "php", "lua": "lua", "shell": "shell"}
HASH = {"python", "ruby", "shell", "perl", "r", "elixir", "julia", "terraform", "powershell", "tcl", "nim", "crystal"}
DASH = {"lua", "haskell", "sql", "elm", "ocaml_", "vhdl", "purescript"}
NO_SQ = {"rust", "ocaml", "haskell", "elm", "lisp", "clojure", "erlang"}
_CACHE: Dict[str, Tuple[re.Pattern, set]] = {}


def _rx(lang: str):
    lang = fam(lang)
    if lang in _CACHE:
        return _CACHE[lang]
    cm = r"#" if lang in HASH else r"--" if lang in DASH else r"//" if lang not in ("lisp", "clojure", "asm", "fortran") else r";"
    sq = r"'(?:\\.|[^'\\])'" if lang in NO_SQ else r"'(?:\\.|[^'\\])*'?"
    parts = [r"(?P<bco>/\*)" if cm == "//" else r"(?P<bco>(?!x)x)",
             r'(?P<tq>"""|\'\'\')' if lang == "python" else r"(?P<tq>(?!x)x)",
             rf"(?P<com>{cm}.*)",
             rf'(?P<str>"(?:\\.|[^"\\])*"?|{sq}|`(?:\\.|[^`\\])*`?)',
             r"(?P<dec>@[A-Za-z_][\w.]*)",
             r"(?P<num>\b0[xX][0-9a-fA-F_]+\b|\b\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?\b)",
             r"(?P<id>[A-Za-z_$][\w$]*)"]
    rx = re.compile("|".join(parts))
    kws = set(KW[FAMILY_KW.get(lang, "generic")].split())
    _CACHE[lang] = (rx, kws)
    return _CACHE[lang]


def _merge(segs: List[Seg]) -> List[Seg]:
    out: List[Seg] = []
    for t, s in segs:
        if not t:
            continue
        if out and out[-1][1] == s:
            out[-1] = (out[-1][0] + t, s)
        else:
            out.append((t, s))
    return out


def highlight(lines: List[str], lang: str, symbols: Optional[List[Symbol]] = None) -> List[List[Seg]]:
    rx, kws = _rx(lang)
    defs: Dict[int, Symbol] = {}
    for s in symbols or []:
        defs.setdefault(s.line, s)
    out: List[List[Seg]] = []
    block: Optional[str] = None                       # '"""', "'''" or '*/'
    for ln, line in enumerate(lines, 1):
        segs: List[Seg] = []
        pos = 0
        n = len(line)
        while pos < n:
            if block:
                end = line.find(block, pos)
                style = "com" if block == "*/" else "str"
                if end < 0:
                    segs.append((line[pos:], style))
                    pos = n
                else:
                    segs.append((line[pos:end + len(block)], style))
                    pos = end + len(block)
                    block = None
                continue
            m = rx.search(line, pos)
            if not m:
                segs.append((line[pos:], "base"))
                break
            if m.start() > pos:
                segs.append((line[pos:m.start()], "base"))
            kind, text = m.lastgroup, m.group()
            pos = m.end()
            if kind == "bco":
                end = line.find("*/", pos)
                if end < 0:
                    segs.append((line[m.start():], "com"))
                    block, pos = "*/", n
                else:
                    segs.append((line[m.start():end + 2], "com"))
                    pos = end + 2
            elif kind == "tq":
                end = line.find(text, pos)
                if end < 0:
                    segs.append((line[m.start():], "str"))
                    block, pos = text, n
                else:
                    segs.append((line[m.start():end + 3], "str"))
                    pos = end + 3
            elif kind in ("com", "str", "num", "dec"):
                segs.append((text, kind))
            else:                                       # identifier
                nxt = line[pos:pos + 1]
                if text in kws:
                    st = "kw"
                elif text in ("self", "cls", "this"):
                    st = "selfkw"
                elif nxt == "(":
                    st = "fn"
                elif text[:1].isupper() and not text.isupper():
                    st = "type"
                elif text.isupper() and len(text) > 1:
                    st = "const"
                else:
                    st = "base"
                segs.append((text, st))
        sym = defs.get(ln)
        if sym:
            for i, (t, s) in enumerate(segs):
                if t == sym.name and s in ("fn", "type", "base"):
                    segs[i] = (t, "def_cls" if sym.kind in ("class", "struct", "interface", "trait", "enum", "impl", "module") else "def_fn")
                    break
        out.append(_merge(segs) or [("", "base")])
    return out
