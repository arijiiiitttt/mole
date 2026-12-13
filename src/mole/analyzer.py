"""Extract imports, symbols (with line ranges + nesting), docs and entry points from any source file.

* Python: the real `ast`.
* ~60 other languages: one combined regex per language (a single C-speed alternation per
  line instead of N patterns), tuned rules for the popular ones, and a keyword-driven
  *universal* extractor (fn/func/def/class/struct/module/…) for everything else.
* Braces are matched with a tokenising regex (strings/comments skipped) to find where each
  definition ends, which also recovers class → method nesting without a parser.
* Optional: `universal-ctags` can replace the symbol pass for 130+ languages (see ctags.py).
"""
from __future__ import annotations

import ast
import bisect
import multiprocessing
import os
import re
from concurrent.futures import ProcessPoolExecutor
from typing import Dict, List, Optional, Tuple

from .model import SourceFile, Symbol

LICENSE_WORDS = re.compile(
    r"copyright|licen[sc]e|spdx|warranty|permission is hereby|all rights reserved", re.I)
CMT = re.compile(r"^(//+!?|/\*+!?|\*+(?!/)|#+|--|;+|%+)\s?(.*)$")
MAX_SYMBOLS = 600
FAMILY = {"vue": "javascript", "svelte": "javascript", "coffeescript": "javascript", "cuda": "cpp",
          "objc": "c", "glsl": "c", "haxe": "typescript"}
BRACE = {"c", "cpp", "java", "kotlin", "scala", "groovy", "csharp", "javascript", "typescript", "go", "rust",
         "php", "swift", "dart", "zig", "d", "solidity", "proto", "odin", "perl", "powershell", "r"}
CONTAINERS = {"class", "struct", "interface", "trait", "impl", "enum", "object", "module", "namespace"}
NO_SQUOTE = {"rust", "ocaml", "lisp", "clojure", "haskell", "elm", "erlang", "fsharp"}   # ' is not a string delimiter


def fam(lang: str) -> str:
    return FAMILY.get(lang, lang)


def _clip(s: str, n: int = 160) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _first(doc: Optional[str]) -> str:
    return _clip(doc.strip().split("\n\n")[0], 140) if doc else ""


# ───────────────────────── Python (ast) ─────────────────────────

def _fn_sig(n) -> str:
    kw = "async def" if isinstance(n, ast.AsyncFunctionDef) else "def"
    try:
        args = ast.unparse(n.args)
    except Exception:
        args = "..."
    ret = ""
    if n.returns is not None:
        try:
            ret = " -> " + ast.unparse(n.returns)
        except Exception:
            pass
    return _clip(f"{kw} {n.name}({args}){ret}", 200)


def _cls_sig(n: ast.ClassDef) -> str:
    try:
        bases = ", ".join(ast.unparse(b) for b in n.bases)
    except Exception:
        bases = ""
    return f"class {n.name}({bases})" if bases else f"class {n.name}"


_PY_DYN = re.compile(r"""(?:import_module|__import__)\(\s*['"]([\w.]+)['"]""")


def _py(f: SourceFile) -> bool:
    try:
        tree = ast.parse(f.text)
    except (SyntaxError, ValueError, RecursionError):
        return False
    f.doc = _first(ast.get_docstring(tree))

    def specs(node) -> List[str]:
        if isinstance(node, ast.Import):
            return [a.name for a in node.names]
        prefix, mod = "." * (node.level or 0), node.module or ""
        return [prefix + mod if a.name == "*" else prefix + (f"{mod}.{a.name}" if mod else a.name) for a in node.names]

    def is_tc(test) -> bool:
        return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or \
            (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")

    type_nodes = set()          # imports that do not run at import time: TYPE_CHECKING blocks and function bodies
    for node in ast.walk(tree):
        if (isinstance(node, ast.If) and is_tc(node.test)) or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in node.body:
                type_nodes.update(id(n) for n in ast.walk(sub))
    runtime, typed = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            sp = specs(node)
            f.imports += sp
            (typed if id(node) in type_nodes else runtime).update(sp)
    f.typeonly = typed - runtime
    f.imports += _PY_DYN.findall(f.text)                  # importlib.import_module("pkg.mod")

    def visit(body, parent=""):
        for n in body:
            if len(f.symbols) >= MAX_SYMBOLS:
                return
            end = getattr(n, "end_lineno", 0) or 0
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                f.symbols.append(Symbol(n.name, "method" if parent else "function", n.lineno,
                                        _fn_sig(n), _first(ast.get_docstring(n)), parent, end))
            elif isinstance(n, ast.ClassDef):
                f.symbols.append(Symbol(n.name, "class", n.lineno, _cls_sig(n),
                                        _first(ast.get_docstring(n)), parent, end))
                visit(n.body, n.name)
            elif isinstance(n, (ast.If, ast.Try)) and not parent:
                for blk in (n.body, getattr(n, "orelse", []), getattr(n, "finalbody", [])):
                    visit(blk)
                for h in getattr(n, "handlers", []):
                    visit(h.body)
            elif isinstance(n, ast.Assign) and not parent:
                for t in n.targets:
                    if isinstance(t, ast.Name) and t.id.isupper():
                        try:
                            val = _clip(ast.unparse(n.value), 40)
                        except Exception:
                            val = "..."
                        f.symbols.append(Symbol(t.id, "const", n.lineno, f"{t.id} = {val}", "", parent, end))

    visit(tree.body)
    base = os.path.basename(f.path)
    f.entry = bool(re.search(r"""if\s+__name__\s*==\s*['"]__main__['"]""", f.text)) or \
        base in ("__main__.py", "manage.py", "wsgi.py", "asgi.py")
    return True


# ───────────────────────── rule tables ─────────────────────────
# Symbol patterns are per-line, anchored at the start, with a (?P<n>…) name group.

_JS_IMPORTS = [
    r"""(?:import|export)\s[^'";]*?from\s*['"]([^'"]+)['"]""",
    r"""import\s*['"]([^'"]+)['"]""",
    r"""require\(\s*['"]([^'"]+)['"]\s*\)""",
    r"""import\(\s*['"]([^'"]+)['"]\s*\)""",
]
_JS_SYMS = [
    (r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\*?\s+(?P<n>\w+)", "function"),
    (r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(?P<n>\w+)", "class"),
    (r"^\s*(?:export\s+)?(?:const|let|var)\s+(?P<n>\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*(?::[^=]+)?=>|\w+\s*=>)", "function"),
    (r"^\s*(?:export\s+)?interface\s+(?P<n>\w+)", "interface"),
    (r"^\s*(?:export\s+)?(?:const\s+)?enum\s+(?P<n>\w+)", "enum"),
    (r"^\s*export\s+type\s+(?P<n>\w+)", "type"),
]
_C_KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof", "else", "do", "case", "defined"}
_C_SYMS = [
    (r"^(?:typedef\s+)?(?:struct|union|enum|class)\s+(?P<n>\w+)\s*(?:[:{].*)?$", "struct"),
    (r"^\s*#\s*define\s+(?P<n>[A-Za-z_]\w*)\(", "macro"),
    (r"^(?!\s)(?:[A-Za-z_][\w\*&:<>,~]*[\s\*&]+)+(?P<n>~?\w+)\s*\([^;]*$", "function"),
    (r"^(?!\s)(?:[A-Za-z_][\w\*&:<>,~]*[\s\*&]+)+(?P<n>~?\w+)\s*\([^;{]*\)\s*(?:const\s*)?\{.*\}\s*$", "function"),
    (r"^[-+]\s*\([^)]*\)\s*(?P<n>\w+)", "method"),                 # Objective-C
    (r"^@(?:interface|implementation|protocol)\s+(?P<n>\w+)", "class"),
]
# universal fallback: keyword-driven, works for almost any language
G_SYMS = [
    (r"^[ \t]*(?:(?:pub|public|private|protected|static|export|async|final|abstract|override|virtual|inline|extern|"
     r"unsafe|const|open|internal|suspend|local|def|defp|defmacro|impure|pure|recursive|elemental)[ \t]+)*"
     r"(?:fn|func|function|fun|def|defp|sub|proc|method|procedure|defun|defn|defmacro|subroutine|macro|template|iterator)"
     r"[ \t]+(?P<n>[A-Za-z_][\w.:!?$-]*)", "function"),
    (r"^[ \t]*(?:(?:pub|public|private|protected|export|abstract|final|open|sealed|data|case|partial|static|internal)[ \t]+)*"
     r"(?:class|struct|interface|trait|enum|module|object|protocol|record|namespace|actor|union|contract|message|service|mixin|extension)"
     r"[ \t]+(?P<n>[A-Za-z_][\w.:]*)", "class"),
]
G_IMPORT = r"""(?m)^[ \t]*(?:import|from|using|use|require|require_relative|include|load|source|open|with|extern crate|@import|#import|#include|\.)[ \t]+\(?["']?([\w./\\:@-]+)"""

RULES: Dict[str, dict] = {
    "javascript": dict(imports=_JS_IMPORTS, syms=_JS_SYMS),
    "typescript": dict(imports=_JS_IMPORTS, syms=_JS_SYMS),
    "c": dict(imports=[r'(?m)^\s*#\s*(?:include|import)\s*"([^"]+)"'], syms=_C_SYMS,
              entry=r"(?m)^\s*(?:int|void)\s+main\s*\("),
    "cpp": dict(imports=[r'(?m)^\s*#\s*(?:include|import)\s*"([^"]+)"'], syms=_C_SYMS,
                entry=r"(?m)^\s*(?:int|void)\s+main\s*\("),
    "go": dict(imports=[], entry=r"(?m)^func\s+main\s*\(\s*\)", syms=[
        (r"^func\s+(?:\([^)]*\)\s*)?(?P<n>\w+)\s*[\[(]", "function"),
        (r"^type\s+(?P<n>\w+)\s+struct", "struct"), (r"^type\s+(?P<n>\w+)\s+interface", "interface")]),
    "rust": dict(
        imports=[r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+(\w+)\s*;",
                 r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?use\s+(\w+(?:::\w+)*)"],
        entry=r"(?m)^\s*fn\s+main\s*\(", syms=[
            (r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?(?:extern\s+\"C\"\s+)?fn\s+(?P<n>\w+)", "function"),
            (r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+(?P<n>\w+)", "struct"),
            (r"^\s*(?:pub(?:\([^)]*\))?\s+)?enum\s+(?P<n>\w+)", "enum"),
            (r"^\s*(?:pub(?:\([^)]*\))?\s+)?trait\s+(?P<n>\w+)", "trait"),
            (r"^\s*impl(?:<[^>]*>)?\s+(?:[\w:<>, ]+\s+for\s+)?(?P<n>\w+)", "impl")]),
    "java": dict(imports=[r"(?m)^\s*import\s+(?:static\s+)?([\w.]+)\s*;"], entry=r"static\s+void\s+main\s*\(", syms=[
        (r"^\s*(?:public\s+|protected\s+|private\s+|abstract\s+|final\s+|static\s+)*(?:class|interface|enum|record)\s+(?P<n>\w+)", "class"),
        (r"^\s+(?:public|protected)\s+(?:static\s+|final\s+|abstract\s+|synchronized\s+)*[\w<>\[\],.? ]+?\s+(?P<n>\w+)\s*\(", "method")]),
    "kotlin": dict(imports=[r"(?m)^\s*import\s+([\w.]+)"], entry=r"(?m)^\s*fun\s+main\s*\(", syms=[
        (r"^\s*(?:\w+\s+)*(?:class|interface|object)\s+(?P<n>\w+)", "class"),
        (r"^\s*(?:\w+\s+)*fun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?(?P<n>\w+)\s*\(", "function")]),
    "scala": dict(imports=[r"(?m)^\s*import\s+([\w.]+)"], entry=r"def\s+main\s*\(", syms=[
        (r"^\s*(?:\w+\s+)*(?:class|trait|object)\s+(?P<n>\w+)", "class"),
        (r"^\s*(?:\w+\s+)*def\s+(?P<n>\w+)", "function")]),
    "groovy": dict(imports=[r"(?m)^\s*import\s+(?:static\s+)?([\w.]+)"], syms=[
        (r"^\s*(?:\w+\s+)*(?:class|interface|trait)\s+(?P<n>\w+)", "class"),
        (r"^\s*(?:\w+\s+)*def\s+(?P<n>\w+)\s*\(", "function")]),
    "csharp": dict(imports=[r"(?m)^\s*using\s+(?:static\s+)?([\w.]+)\s*;"],
                   entry=r"static\s+(?:async\s+)?(?:void|int|Task)\s+Main\s*\(", syms=[
        (r"^\s*(?:public\s+|internal\s+|protected\s+|private\s+|static\s+|abstract\s+|sealed\s+|partial\s+)*(?:class|interface|struct|enum|record)\s+(?P<n>\w+)", "class"),
        (r"^\s+(?:public|protected|internal)\s+(?:static\s+|virtual\s+|override\s+|async\s+|abstract\s+)*[\w<>\[\],.? ]+?\s+(?P<n>\w+)\s*\(", "method")]),
    "ruby": dict(imports=[r"""(?m)^\s*require(?:_relative)?\s*\(?\s*['"]([^'"]+)['"]"""], syms=[
        (r"^\s*class\s+(?P<n>\w+)", "class"), (r"^\s*module\s+(?P<n>\w+)", "module"),
        (r"^\s*def\s+(?:self\.)?(?P<n>\w+[?!=]?)", "function")]),
    "php": dict(imports=[r"""(?m)^\s*(?:require|include)(?:_once)?\s*\(?\s*['"]([^'"]+)['"]""", r"(?m)^\s*use\s+([\w\\]+)"], syms=[
        (r"^\s*(?:abstract\s+|final\s+)?(?:class|interface|trait)\s+(?P<n>\w+)", "class"),
        (r"^\s*(?:public\s+|protected\s+|private\s+|static\s+)*function\s+(?P<n>\w+)", "function")]),
    "swift": dict(imports=[r"(?m)^\s*import\s+(\w+)"], syms=[
        (r"^\s*(?:public\s+|open\s+|final\s+|private\s+|internal\s+)*(?:class|struct|enum|protocol|actor|extension)\s+(?P<n>\w+)", "class"),
        (r"^\s*(?:public\s+|open\s+|private\s+|internal\s+|static\s+)*func\s+(?P<n>\w+)", "function")]),
    "dart": dict(imports=[r"""(?m)^\s*(?:import|export|part)\s+['"]([^'"]+)['"]"""], entry=r"(?m)^\s*(?:Future<void>|void)\s+main\s*\(", syms=[
        (r"^\s*(?:abstract\s+|final\s+|base\s+|sealed\s+)*(?:class|mixin|extension|enum)\s+(?P<n>\w+)", "class"),
        (r"^\s*(?:static\s+)?(?:Future<[\w<>?, ]*>|Stream<[\w<>?, ]*>|[A-Za-z_][\w<>?,]*)\s+(?P<n>[A-Za-z_]\w*)\s*\([^;]*\)\s*(?:async\*?\s*)?(?:\{|=>)", "function")]),
    "lua": dict(imports=[r"""require\s*\(?\s*['"]([^'"]+)['"]"""], syms=[(r"^\s*(?:local\s+)?function\s+(?P<n>[\w.:]+)", "function")]),
    "shell": dict(imports=[r"""(?m)^\s*(?:source|\.)\s+["']?([\w./$-]+)"""], syms=[(r"^\s*(?:function\s+)?(?P<n>\w+)\s*\(\)\s*\{?", "function")]),
    "zig": dict(imports=[r"""@import\(\s*"([^"]+)"\s*\)"""], entry=r"(?m)^\s*pub\s+fn\s+main\s*\(", syms=[
        (r"^\s*(?:pub\s+)?(?:export\s+)?fn\s+(?P<n>\w+)", "function"),
        (r"^\s*(?:pub\s+)?const\s+(?P<n>\w+)\s*=\s*(?:extern\s+|packed\s+)?(?:struct|enum|union)", "struct")]),
    "asm": dict(imports=[r'(?m)^\s*\.?include\s+"([^"]+)"'], syms=[(r"^(?P<n>[A-Za-z_.][\w.]*):", "label")], generic=False),
    "haskell": dict(imports=[r"(?m)^import\s+(?:qualified\s+)?([\w.]+)"], entry=r"(?m)^main\s*::", syms=[
        (r"^(?P<n>[a-z_][\w']*)\s*::", "function"), (r"^(?:data|newtype|type|class|instance)\s+(?:\([^)]*\)\s*=>\s*)?(?P<n>[A-Z][\w']*)", "type")], generic=False),
    "ocaml": dict(imports=[r"(?m)^\s*open\s+([\w.]+)"], syms=[
        (r"^\s*let\s+(?:rec\s+)?(?P<n>[a-z_]\w*)", "function"), (r"^\s*(?:module|type)\s+(?P<n>\w+)", "type")], generic=False),
    "fsharp": dict(imports=[r"(?m)^\s*open\s+([\w.]+)"], syms=[
        (r"^\s*let\s+(?:rec\s+|inline\s+|private\s+)*(?P<n>\w+)", "function"), (r"^\s*(?:module|type)\s+(?P<n>\w+)", "type")], generic=False),
    "elixir": dict(imports=[r"(?m)^\s*(?:alias|import|use|require)\s+([\w.]+)"], syms=[
        (r"^\s*defmodule\s+(?P<n>[\w.]+)", "module"), (r"^\s*defp?\s+(?P<n>\w+[?!]?)", "function"), (r"^\s*defmacrop?\s+(?P<n>\w+)", "function")], generic=False),
    "erlang": dict(imports=[r'(?m)^-(?:include|include_lib)\("([^"]+)"\)'], syms=[
        (r"^-module\((?P<n>\w+)\)", "module"), (r"^(?P<n>[a-z]\w*)\(.*\)\s*(?:when\b.*)?->", "function")], generic=False),
    "clojure": dict(imports=[r"\(:?require\s+'?\[?([\w.-]+)"], syms=[
        (r"^\s*\(ns\s+(?P<n>[\w.-]+)", "module"), (r"^\s*\(def(?:n-?|macro|record|protocol|type|multi)?\s+(?P<n>[^\s()\[\]]+)", "function")], generic=False),
    "lisp": dict(imports=[], syms=[(r"^\s*\((?:defun|defmacro|define|defgeneric|defmethod)\s+\(?(?P<n>[^\s()]+)", "function"),
                                   (r"^\s*\((?:defclass|defstruct)\s+(?P<n>[^\s()]+)", "class")], generic=False),
    "r": dict(imports=[r"library\(\s*['\"]?(\w+)", r"""source\(\s*['"]([^'"]+)['"]"""], syms=[
        (r"^(?P<n>[A-Za-z_.][\w.]*)\s*(?:<-|=)\s*function\s*\(", "function")], generic=False),
    "perl": dict(imports=[r"(?m)^\s*(?:use|require)\s+([\w:]+)"], syms=[
        (r"^\s*package\s+(?P<n>[\w:]+)", "class"), (r"^\s*sub\s+(?P<n>\w+)", "function")], generic=False),
    "julia": dict(imports=[r"(?m)^\s*(?:using|import)\s+([\w.]+)", r"""include\(\s*"([^"]+)"\s*\)"""], syms=[
        (r"^\s*(?:function|macro)\s+(?P<n>[\w.!]+)", "function"), (r"^\s*(?:mutable\s+)?struct\s+(?P<n>\w+)", "struct"), (r"^\s*module\s+(?P<n>\w+)", "module")], generic=False),
    "fortran": dict(imports=[r"(?mi)^\s*use\s+(\w+)"], syms=[
        (r"(?i:^\s*(?:pure\s+|recursive\s+|elemental\s+)*(?:subroutine|function|program|module)\s+(?P<n>\w+))", "function")], generic=False),
    "sql": dict(imports=[], syms=[(r"(?i:^\s*create\s+(?:or\s+replace\s+)?(?:table|view|function|procedure|trigger|index|type)\s+(?:if\s+not\s+exists\s+)?(?P<n>[\w.\"`]+))", "function")], generic=False),
    "proto": dict(imports=[r'(?m)^\s*import\s+(?:public\s+)?"([^"]+)"'], syms=[
        (r"^\s*(?:message|service|enum)\s+(?P<n>\w+)", "class"), (r"^\s*rpc\s+(?P<n>\w+)", "function")], generic=False),
    "solidity": dict(imports=[r"""(?m)^\s*import\s+(?:[^'"]*from\s+)?['"]([^'"]+)['"]"""], syms=[
        (r"^\s*(?:abstract\s+)?(?:contract|interface|library)\s+(?P<n>\w+)", "class"), (r"^\s*(?:function|modifier|event)\s+(?P<n>\w+)", "function")], generic=False),
    "terraform": dict(imports=[r'(?m)^\s*source\s*=\s*"([^"]+)"'], syms=[
        (r'^(?:resource|data)\s+"[^"]+"\s+"(?P<n>[^"]+)"', "class"), (r'^(?:module|variable|output)\s+"(?P<n>[^"]+)"', "class")], generic=False),
    "powershell": dict(imports=[r"""(?mi)^\s*(?:Import-Module|\.)\s+['"]?([\w./\\-]+)"""], syms=[(r"(?i:^\s*function\s+(?P<n>[\w-]+))", "function")], generic=False),
    "graphql": dict(imports=[], syms=[(r"^\s*(?:type|input|interface|enum|union|scalar)\s+(?P<n>\w+)", "type")], generic=False),
    "elm": dict(imports=[r"(?m)^import\s+([\w.]+)"], syms=[(r"^(?P<n>[a-z]\w*)\s*:", "function"), (r"^type(?:\s+alias)?\s+(?P<n>\w+)", "type")], generic=False),
    "nim": dict(imports=[r"(?m)^\s*(?:import|include)\s+([\w/]+)"], syms=[(r"^\s*(?:proc|func|method|iterator|template|macro)\s+`?(?P<n>\w+)", "function"), (r"^\s*type\s+(?P<n>\w+)", "type")], generic=False),
    "vhdl": dict(imports=[], syms=[(r"(?i:^\s*(?:module|entity|architecture|package)\s+(?P<n>\w+))", "module")], generic=False),
    "verilog": dict(imports=[r'(?m)^\s*`include\s+"([^"]+)"'], syms=[(r"(?i:^\s*(?:module|interface|package)\s+(?P<n>\w+))", "module")], generic=False),
}


class _Compiled:
    __slots__ = ("imports", "sym_rx", "kinds", "entry")

    def __init__(self, lang: str):
        rules = RULES.get(lang)
        specific = rules.get("syms", []) if rules else []
        use_generic = (not rules) or (rules.get("generic", True) and lang not in ("c", "cpp"))
        syms = list(specific) + (G_SYMS if use_generic else [])
        parts, self.kinds = [], []
        for i, (pat, kind) in enumerate(syms):
            parts.append(f"(?P<k{i}>{pat.replace('(?P<n>', f'(?P<n{i}>')})")
            self.kinds.append(kind)
        self.sym_rx = re.compile("|".join(parts)) if parts else None
        imps = rules["imports"] if rules and "imports" in rules else None
        self.imports = [re.compile(p) for p in (imps if imps is not None else [G_IMPORT])]
        e = (rules or {}).get("entry")
        self.entry = re.compile(e) if e else None


_COMPILED: Dict[str, _Compiled] = {}


def _compiled(lang: str) -> _Compiled:
    c = _COMPILED.get(lang)
    if c is None:
        c = _COMPILED[lang] = _Compiled(lang)
    return c


def _top_comment(lines: List[str], lang: str) -> str:
    blocks: List[List[str]] = []
    cur: List[str] = []
    cfam = lang in BRACE and lang not in ("go", "perl", "r", "powershell")
    for ln in lines[:80]:
        s = ln.strip()
        if s.startswith("#!"):
            continue
        if not s:
            if cur:
                blocks.append(cur)
                cur = []
            continue
        m = CMT.match(s)
        if m and not (cfam and s.startswith("#")):
            t = m.group(2).strip(" */-=")
            if t:
                cur.append(t)
            continue
        break
    if cur:
        blocks.append(cur)
    for b in blocks:
        txt = " ".join(b)
        if not LICENSE_WORDS.search(txt):
            return _clip(txt, 200)
    return ""


def _prev_comment(lines: List[str], idx: int) -> str:
    if idx <= 0:
        return ""
    m = re.match(r"^\s*(?:///?|\*|#|--|;+|%+)\s?(.*)$", lines[idx - 1])
    if m and m.group(1).strip() and not m.group(1).startswith("/"):
        return _clip(m.group(1).strip(" */"), 120)
    return ""


# ───────────────────────── block ends & nesting ─────────────────────────

_TOK_SQ = re.compile(r"""[{}]|//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`""", re.S)
_TOK_NQ = re.compile(r"""[{}]|//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*\"""", re.S)
_TOK_RS = re.compile(r"""[{}]|//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\\n])'""", re.S)


def _brace_pairs(text: str, lang: str) -> List[Tuple[int, int]]:
    """[(open_line, close_line)] ordered by the opening brace; strings and comments are skipped."""
    offs = [m.start() for m in re.finditer("\n", text)]
    rx = _TOK_RS if lang == "rust" else _TOK_NQ if lang in NO_SQUOTE else _TOK_SQ
    pairs: List[List[int]] = []
    stack: List[int] = []
    for m in rx.finditer(text):
        t = m.group()
        if t == "{":
            stack.append(len(pairs))
            pairs.append([bisect.bisect_right(offs, m.start()) + 1, 0])
        elif t == "}" and stack:
            pairs[stack.pop()][1] = bisect.bisect_right(offs, m.start()) + 1
    return [(a, b) for a, b in pairs if b]


def _indent(ln: str) -> int:
    return len(ln) - len(ln.lstrip())


def _fill_ends(f: SourceFile, lang: str) -> None:
    syms = f.symbols
    if not syms:
        return
    lines = f.text.splitlines()
    n = len(lines)
    if lang in BRACE:
        pairs = _brace_pairs(f.text, lang)
        opens = [p[0] for p in pairs]
        for s in syms:
            if s.end:
                continue
            i = bisect.bisect_left(opens, s.line)
            s.end = s.line
            if i < len(pairs) and pairs[i][0] <= s.line + 3:
                # a `;` before the brace means the definition has no body (`struct S;`, `namespace X;`)
                if not any(";" in lines[j] for j in range(s.line - 1, min(pairs[i][0] - 1, n))):
                    s.end = pairs[i][1]
    else:                                   # indentation / `end` keyword languages
        for s in syms:
            if s.end or s.line > n:
                continue
            ind, j, limit = _indent(lines[s.line - 1]), s.line, min(n, s.line + 3000)
            while j < limit:
                ln = lines[j]
                if ln.strip() and _indent(ln) <= ind:
                    if ln.strip().startswith(("end", "}", ")")):
                        j += 1
                    break
                j += 1
            s.end = max(j, s.line)
    stack: List[Symbol] = []                # recover nesting: functions inside class-like blocks become methods
    for s in sorted(syms, key=lambda x: (x.line, -x.end)):
        while stack and stack[-1].end < s.line:
            stack.pop()
        if stack and not s.parent:
            s.parent = stack[-1].name
            if s.kind == "function":
                s.kind = "method"
        if s.kind in CONTAINERS and s.end > s.line:
            stack.append(s)


# ───────────────────────── generic driver ─────────────────────────

def _rx(f: SourceFile) -> None:
    lang = fam(f.lang)
    c = _compiled(lang)
    lines = f.text.splitlines()
    f.doc = _top_comment(lines, lang)
    stem = os.path.splitext(os.path.basename(f.path))[0]

    for rx in c.imports:
        f.imports += [m if isinstance(m, str) else m[0] for m in rx.findall(f.text)]
    if lang in ("javascript", "typescript"):
        from collections import Counter
        total = Counter(f.imports)
        typec = Counter(re.findall(r"""(?:import|export)\s+type\s[^'";]*?from\s*['"]([^'"]+)['"]""", f.text))
        f.typeonly = {s for s, n in typec.items() if n >= total.get(s, 0)}
    if lang == "go":
        for blk in re.findall(r"import\s*\(([^)]*)\)", f.text):
            f.imports += re.findall(r'"([^"]+)"', blk)
        f.imports += re.findall(r'(?m)^\s*import\s+(?:[\w.]+\s+)?"([^"]+)"', f.text)
    if lang in ("c", "cpp"):
        f.system |= set(re.findall(r"(?m)^\s*#\s*include\s*<([^>]+)>", f.text))
    f.imports = [i.strip() for i in f.imports if i and i.strip()]

    if c.sym_rx is not None:
        match, kinds = c.sym_rx.match, c.kinds
        cfam = lang in ("c", "cpp")
        for i, line in enumerate(lines, 1):
            if not line or len(line) > 400 or len(f.symbols) >= MAX_SYMBOLS:
                continue
            m = match(line)
            if not m:
                continue
            k = int(m.lastgroup[1:])
            name, kind = m.group(f"n{k}"), kinds[k]
            if cfam and kind == "function" and (name in _C_KEYWORDS or line.split()[0] in
                                                ("return", "else", "typedef", "goto", "case")):
                continue
            f.symbols.append(Symbol(name, kind, i, _clip(line.strip().rstrip("{").strip(), 140),
                                    _prev_comment(lines, i)))

    if c.entry is not None and c.entry.search(f.text):
        f.entry = True
    if stem in ("index", "main", "app", "server", "cli", "program", "manage") and f.path.count("/") <= 1:
        f.entry = True
    if any(s.name == "main" and not s.parent and s.kind in ("function", "method") for s in f.symbols):
        f.entry = True


def analyze(f: SourceFile) -> None:
    if f.lang == "python" and _py(f):
        _fill_ends(f, "python")
        return
    _rx(f)
    _fill_ends(f, fam(f.lang))


def _work(item):
    path, lang, text = item
    f = SourceFile(path=path, lang=lang, text=text, lines=text.count("\n") + 1)
    analyze(f)
    return (path, f.doc, f.imports, sorted(f.system), f.entry,
            [(s.name, s.kind, s.line, s.sig, s.doc, s.parent, s.end) for s in f.symbols], sorted(f.typeonly))


def analyze_many(files: List[SourceFile], jobs: int = 0) -> None:
    """Analyse files, in parallel when it pays off (many files and more than one CPU)."""
    jobs = jobs or (os.cpu_count() or 1)
    if jobs > 1 and len(files) >= 200:
        by = {f.path: f for f in files}
        try:
            methods = multiprocessing.get_all_start_methods()
            ctx = multiprocessing.get_context("forkserver" if "forkserver" in methods else "spawn")
            with ProcessPoolExecutor(max_workers=jobs, mp_context=ctx) as ex:
                for path, doc, imps, system, entry, rows, tonly in ex.map(
                        _work, [(f.path, f.lang, f.text) for f in files], chunksize=32):
                    f = by[path]
                    f.doc, f.imports, f.system, f.entry, f.typeonly = doc, imps, set(system), entry, set(tonly)
                    f.symbols = [Symbol(*r) for r in rows]
            return
        except Exception:                      # restricted environments: fall back to serial
            for f in files:
                f.imports, f.symbols = [], []
    for f in files:
        analyze(f)
