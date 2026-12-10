"""`mole fix` — locate an error in the codebase and suggest solutions. No AI.

Pipeline:  parse stack frames → map them onto project files → add map context
(part, callers, callees, git blame, linter) → run deterministic rules
(symbol index, difflib "did you mean", import graph, ast checks) → suggestions.
It never edits anything: suggestions are shown as before/after lines.
"""
from __future__ import annotations

import ast
import builtins
import difflib
import os
import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from . import tools
from .core import Project
from .model import SourceFile, Symbol

EXTS = "py|js|jsx|mjs|cjs|ts|tsx|c|h|cc|cpp|cxx|hpp|hh|go|rs|java|kt|rb|php|cs|swift|lua|zig"
PY_FRAME = re.compile(r'File "([^"]+)", line (\d+)(?:, in ([^\n]+))?')
GEN_FRAME = re.compile(r"((?:[A-Za-z]:)?[\w@./\\~+-]+\.(?:%s)):(\d+)(?::(\d+))?" % EXTS)
JAVA_FRAME = re.compile(r"at [\w.$<>]+\(([\w$]+\.(?:java|kt)):(\d+)\)")
FOREIGN = ("site-packages", "dist-packages", "node_modules", "/usr/lib/", "/usr/local/lib/",
           "<frozen", "<string>", "/rustc/", "/.cargo/", "/go/pkg/")
HDR = (".h", ".hpp", ".hh")
C_STD = {"printf": "stdio.h", "fprintf": "stdio.h", "puts": "stdio.h", "fopen": "stdio.h", "malloc": "stdlib.h",
         "free": "stdlib.h", "calloc": "stdlib.h", "realloc": "stdlib.h", "exit": "stdlib.h", "atoi": "stdlib.h",
         "memcpy": "string.h", "memset": "string.h", "strlen": "string.h", "strcmp": "string.h",
         "strcpy": "string.h", "strncpy": "string.h", "strdup": "string.h", "assert": "assert.h",
         "sqrt": "math.h", "pow": "math.h", "close": "unistd.h", "read": "unistd.h", "write": "unistd.h"}
LINK_LIBS = [(r"^(sqrt|pow|sin|cos|tan|floor|ceil|log|exp)f?$", "-lm"), (r"^pthread_", "-lpthread"),
             (r"^(dlopen|dlsym|dlclose)$", "-ldl"), (r"^(clock_gettime|shm_open)$", "-lrt"),
             (r"^(SSL_|TLS_)", "-lssl -lcrypto"), (r"^(deflate|inflate|compress|uncompress)", "-lz")]


@dataclass
class Frame:
    raw: str
    line: int
    func: str = ""


@dataclass
class Suggestion:
    conf: str                       # high | medium | low
    title: str
    notes: List[str] = field(default_factory=list)
    edit: Optional[Tuple[str, str, int, str, str]] = None   # (kind, path, line, old, new)


# ───────────────────────── parsing ─────────────────────────

def parse_frames(text: str) -> List[Frame]:
    out: List[Frame] = []
    for ln in text.splitlines():
        ln = re.sub(r"^E\s{2,}", "", ln)
        m = PY_FRAME.search(ln)
        if m:
            out.append(Frame(m.group(1), int(m.group(2)), (m.group(3) or "").strip()))
            continue
        m = JAVA_FRAME.search(ln)
        if m:
            out.append(Frame(m.group(1), int(m.group(2))))
            continue
        for m in GEN_FRAME.finditer(ln):
            out.append(Frame(m.group(1), int(m.group(2))))
            break
    dedup: List[Frame] = []
    for fr in out:
        if not dedup or (dedup[-1].raw, dedup[-1].line) != (fr.raw, fr.line):
            dedup.append(fr)
    return dedup


def locate(proj: Project, raw: str) -> Optional[str]:
    p = raw.replace("\\", "/")
    root = str(proj.root).replace("\\", "/")
    if p.startswith(root + "/"):
        p = p[len(root) + 1:]
    elif any(x in p for x in FOREIGN):
        return None
    p = p[2:] if p.startswith("./") else p
    if p in proj.files:
        return p
    absolute = p.startswith("/") or re.match(r"^[A-Za-z]:/", p) is not None
    cands = [q for q in proj.files if (q.endswith("/" + p)) or (p.endswith("/" + q) and (q.count("/") >= 1 or not absolute))]
    if not cands and "/" not in p:
        cands = [q for q in proj.files if posixpath.basename(q) == p]
    return max(cands, key=len) if cands else None


ERR_PATTERNS = [   # (regex, kind-group-or-literal, message-group)
    (re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Warning)):\s*(.*)$"), 1, 2),
    (re.compile(r"^(?:Uncaught\s+)?([A-Za-z]*Error):\s*(.*)$"), 1, 2),
    (re.compile(r"^(?:fatal )?error(?:\[(E\d+)\])?:\s*(.*)$"), "error", 2),
    (re.compile(r".*?:\d+(?::\d+)?:\s*(?:fatal )?error:\s*(.*)$"), "error", 1),
    (re.compile(r"^panic:\s*(.*)$"), "panic", 1),
    (re.compile(r".*?(undefined reference to .*)$"), "linker", 1),
]


def error_summary(text: str) -> Tuple[str, str]:
    best: Tuple[str, str] = ("", "")
    for ln in text.splitlines():
        ln = re.sub(r"^E\s{2,}", "", ln.strip())
        for rx, kind, mg in ERR_PATTERNS:
            m = rx.match(ln)
            if m:
                best = (m.group(kind) if isinstance(kind, int) else kind, m.group(mg))
                break
    return best


# ───────────────────────── context ─────────────────────────

class Ctx:
    def __init__(self, proj: Project, text: str, kind: str, msg: str, located: List[Tuple[str, int, str]]):
        self.proj, self.text, self.kind, self.msg = proj, text, kind, msg
        self.frames = located
        self.idx: Dict[str, List[Tuple[str, Symbol]]] = defaultdict(list)
        for p, f in proj.files.items():
            for s in f.symbols:
                self.idx[s.name].append((p, s))
        self._ast: Dict[str, Optional[ast.AST]] = {}
        py_tb = "Traceback (most recent call last)" in text
        self.culprit: Optional[Tuple[str, int, str]] = (located[-1] if py_tb else located[0]) if located else None

    @property
    def cf(self) -> Optional[SourceFile]:
        return self.proj.files[self.culprit[0]] if self.culprit else None

    @property
    def line_text(self) -> str:
        if not self.culprit:
            return ""
        lines = self.cf.text.splitlines()
        i = self.culprit[1]
        return lines[i - 1] if 0 < i <= len(lines) else ""

    def tree(self, path: str):
        if path not in self._ast:
            try:
                self._ast[path] = ast.parse(self.proj.files[path].text)
            except (SyntaxError, ValueError, RecursionError):
                self._ast[path] = None
        return self._ast[path]

    def top_defs(self, name: str) -> List[Tuple[str, Symbol]]:
        return [d for d in self.idx.get(name, []) if not d[1].parent]

    def replace_edit(self, old: str, new: str):
        if self.culprit and re.search(rf"\b{re.escape(old)}\b", self.line_text):
            return ("replace", self.culprit[0], self.culprit[1], self.line_text.rstrip(),
                    re.sub(rf"\b{re.escape(old)}\b", new, self.line_text, count=1).rstrip())
        return None

    def find_edit(self, old: str, new: str):
        """Edit on the failing line if it has `old`, else the first line anywhere in the project that does."""
        e = self.replace_edit(old, new)
        if e:
            return e
        rx = re.compile(rf"\b{re.escape(old)}\b")
        for p, f in self.proj.files.items():
            for i, ln in enumerate(f.text.splitlines(), 1):
                if rx.search(ln) and not ln.lstrip().startswith(("#", "//")):
                    return ("replace", p, i, ln.rstrip(), rx.sub(new, ln, count=1).rstrip())
        return None

    def insert_after(self) -> int:
        f = self.cf
        if not f:
            return 0
        lines = f.text.splitlines()
        if f.lang == "python":
            tree = self.tree(f.path)
            last = 0
            if tree is not None:
                for n in tree.body:
                    if isinstance(n, (ast.Import, ast.ImportFrom)):
                        last = max(last, getattr(n, "end_lineno", n.lineno))
                if not last and tree.body and isinstance(tree.body[0], ast.Expr) \
                        and isinstance(getattr(tree.body[0], "value", None), ast.Constant):
                    last = getattr(tree.body[0], "end_lineno", 0)
            return last
        pat = r"^\s*#\s*include" if f.lang in ("c", "cpp") else r"^\s*(import\b|use\b|const\s.*require\()"
        last = 0
        for i, ln in enumerate(lines[:200], 1):
            if re.match(pat, ln):
                last = i
        return last

    def import_hint(self, def_path: str, name: str) -> Optional[str]:
        cf, df = self.cf, self.proj.files[def_path]
        if not cf or def_path == cf.path:
            return None
        if cf.lang == "python" and df.lang == "python":
            return f"from {df.modname} import {name}" if df.modname else None
        if cf.lang in ("javascript", "typescript") and df.lang in ("javascript", "typescript"):
            rel = posixpath.relpath(os.path.splitext(def_path)[0], posixpath.dirname(cf.path) or ".")
            rel = rel if rel.startswith(".") else "./" + rel
            rel = rel[:-6] if rel.endswith("/index") else rel
            return f"import {{ {name} }} from '{rel}';   // or default import, depending on how it is exported"
        if cf.lang in ("c", "cpp"):
            hdr = def_path if def_path.endswith(HDR) else next(
                (os.path.splitext(def_path)[0] + h for h in HDR if os.path.splitext(def_path)[0] + h in self.proj.files), None)
            if hdr:
                return f'#include "{posixpath.relpath(hdr, posixpath.dirname(cf.path) or ".")}"'
        if cf.lang == "rust" and df.lang == "rust":
            parts = def_path.split("/")
            parts = parts[parts.index("src") + 1:] if "src" in parts else parts
            stem = os.path.splitext(parts[-1])[0]
            segs = parts[:-1] + ([] if stem in ("lib", "main", "mod") else [stem])
            return "use crate::" + "::".join(segs + [name]) + ";"
        return None


# ───────────────────────── rules ─────────────────────────

def _bound_names(ctx: Ctx, path: str) -> Set[str]:
    names: Set[str] = set()
    tree = ctx.tree(path)
    if tree is None:
        return names
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            names.add(n.id)
        elif isinstance(n, ast.arg):
            names.add(n.arg)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                names.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names.add(n.name)
    return names


def _close(word: str, pool, n: int = 3, cutoff: float = 0.72) -> List[str]:
    return difflib.get_close_matches(word, [p for p in set(pool) if p != word], n, cutoff)


def _where(ctx: Ctx, name: str) -> str:
    d = ctx.top_defs(name)
    return f"{d[0][0]}:{d[0][1].line}" if d else "this file"


def r_symbol_missing(ctx: Ctx, name: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    cf = ctx.cf
    for path, s in ctx.top_defs(name)[:3]:
        if cf and path == cf.path:
            continue
        hint = ctx.import_hint(path, name)
        sug = Suggestion("high", f"`{name}` exists in the project ({path}:{s.line}) but is not visible in "
                                 f"{cf.path if cf else 'the failing file'}")
        if hint and cf:
            sug.title += " — add the import"
            sug.edit = ("insert", cf.path, ctx.insert_after(), "", hint)
        out.append(sug)
    pool: Set[str] = {n for n in ctx.idx if len(n) > 2 and any(not s.parent for _, s in ctx.idx[n])}
    if cf:
        if cf.lang == "python":
            pool |= _bound_names(ctx, cf.path) | set(dir(builtins))
        else:
            pool |= set(re.findall(r"\b[A-Za-z_]\w{2,}\b", cf.text)[:20000])
    for c in _close(name, pool):
        loc = _where(ctx, c)
        sug = Suggestion("high" if not out else "medium", f"Possible typo: `{name}` → `{c}` (defined in {loc})")
        sug.edit = ctx.find_edit(name, c)
        out.append(sug)
    if not out:
        out.append(Suggestion("medium", f"`{name}` is not defined anywhere in this project", [
            "Third-party or standard-library name? Check the import / dependency is present.",
            "Defined in a different scope (inside another function, or after this line runs)?"]))
    return out


def r_module_not_found(ctx: Ctx, mod: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    tail = mod.replace(".", "/")
    local = [p for p in ctx.proj.files if p.endswith((tail + ".py", tail + "/__init__.py"))]
    if local:
        p = local[0]
        missing = []
        parts = p.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if f"{d}/__init__.py" not in ctx.proj.files:
                missing.append(d)
        notes = [f"A local module exists at {p}, so the import path itself is plausible.",
                 "Run from the project root, or install the project (`pip install -e .`), or set PYTHONPATH."]
        if missing:
            notes.append("Folders without __init__.py (namespace-package pitfalls): " + ", ".join(missing[:4]))
        out.append(Suggestion("high", f"`{mod}` exists in this project but is not importable from where you ran it", notes))
    top = mod.split(".")[0]
    pool = {f.modname.split(".")[0] for f in ctx.proj.files.values() if f.modname}
    for c in _close(top, pool):
        out.append(Suggestion("medium", f"Possible typo: `{top}` → `{c}` (a package in this project)"))
    if not local:
        cfg = tools.search_config(ctx.proj.root, top)
        if cfg:
            out.append(Suggestion("high", f"`{top}` is declared as a dependency but not installed in this environment",
                                  ["Declared in: " + "; ".join(cfg[:2]), "Activate the right virtualenv and reinstall dependencies."]))
        else:
            out.append(Suggestion("medium", f"`{top}` looks like a third-party package that is not installed",
                                  [f"Try: pip install {top}   (the import name can differ from the PyPI name)",
                                   "If you use it, add it to requirements / pyproject."]))
    return out


def r_import_name(ctx: Ctx, name: str, mod: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    tail = mod.strip(".").replace(".", "/")
    target = next((p for p in ctx.proj.files if p.endswith((tail + ".py", tail + "/__init__.py"))), None)
    if target:
        syms = {s.name for s in ctx.proj.files[target].symbols if not s.parent}
        for c in _close(name, syms):
            sug = Suggestion("high", f"`{mod}` has no `{name}` — did you mean `{c}`? (defined at {target})")
            sug.edit = ctx.find_edit(name, c)
            out.append(sug)
        if name not in syms:
            for path, s in ctx.top_defs(name)[:2]:
                hint = ctx.import_hint(path, name)
                out.append(Suggestion("high", f"`{name}` is actually defined in {path}:{s.line}",
                                      [f"Use: {hint}"] if hint else []))
        cf = ctx.cf
        if cf and target in ctx.proj.graph.out.get(cf.path, {}) and cf.path in ctx.proj.graph.out.get(target, {}):
            out.append(Suggestion("high", f"Circular import: {cf.path} ⇄ {target}",
                                  ["Move the shared piece into a third module, or import inside the function that needs it."]))
        elif name in syms:
            out.append(Suggestion("medium", f"`{name}` exists in {target}; the failure is probably a circular import or a stale .pyc",
                                  ["Check whether that module imports this one (directly or indirectly)."]))
    else:
        out.append(Suggestion("medium", f"`{mod}` is not a project module — likely an installed package whose version lacks `{name}`",
                              ["Check the installed version vs. the version your code expects."]))
    return out


_PY_BUILTIN_TYPES = {n: getattr(builtins, n) for n in ("str", "list", "dict", "set", "tuple", "int", "float", "bytes")}


def _returns_value(ctx: Ctx, path: str, sym: Symbol) -> Optional[bool]:
    tree = ctx.tree(path)
    if tree is None:
        return None
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == sym.name and n.lineno == sym.line:
            stack = list(n.body)
            while stack:
                x = stack.pop()
                if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    continue
                if isinstance(x, ast.Return) and x.value is not None and not (
                        isinstance(x.value, ast.Constant) and x.value.value is None):
                    return True
                if isinstance(x, (ast.Yield, ast.YieldFrom)):
                    return True
                stack.extend(ast.iter_child_nodes(x))
            return False
    return None


def r_none(ctx: Ctx, attr: str = "") -> List[Suggestion]:
    out: List[Suggestion] = []
    line = ctx.line_text
    fns = list(dict.fromkeys(re.findall(r"\b(\w+)\(", line)))
    m = re.search(rf"\b(\w+)\.{re.escape(attr)}\b", line) if attr else None
    if m and ctx.cf:                                  # where was the receiver assigned?
        lines = ctx.cf.text.splitlines()
        for j in range(ctx.culprit[1] - 2, max(-1, ctx.culprit[1] - 40), -1):
            a = re.match(rf"\s*{m.group(1)}\s*=\s*(?:await\s+)?([\w.]+)\(", lines[j])
            if a:
                fns.insert(0, a.group(1).split(".")[-1])
                out.append(Suggestion("medium", f"`{m.group(1)}` was assigned from `{a.group(1)}()` at line {j + 1}"))
                break
    for fn in dict.fromkeys(fns):
        for path, s in ctx.idx.get(fn, []):
            if s.kind in ("function", "method") and ctx.proj.files[path].lang == "python":
                if _returns_value(ctx, path, s) is False:
                    out.insert(0, Suggestion("high", f"`{fn}()` ({path}:{s.line}) never returns a value, so it returns None",
                                             ["Add a `return`, or don't use its result."]))
    window = "\n".join(ctx.cf.text.splitlines()[max(0, ctx.culprit[1] - 40):ctx.culprit[1]]) if ctx.cf else line
    for pat, what in ((r"\.get\(", "dict.get() returns None for a missing key"),
                      (r"re\.(?:match|search|fullmatch)\(", "re.match/search return None when nothing matches"),
                      (r"os\.environ\.get\(|os\.getenv\(", "an unset environment variable gives None"),
                      (r"\.find\(|\.first\(\)|\.one_or_none\(", "this lookup can return None")):
        if re.search(pat, window):
            out.append(Suggestion("medium", f"Nearby code: {what}", ["Guard it: `if x is None:` … or give a default."]))
    out.append(Suggestion("low", "A value is None where an object was expected",
                          ["Trace back where the variable on this line is assigned and which branch skips it."]))
    return out


def r_attr(ctx: Ctx, owner: str, attr: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    if owner == "NoneType":
        return r_none(ctx, attr)
    if owner in _PY_BUILTIN_TYPES:
        for c in _close(attr, dir(_PY_BUILTIN_TYPES[owner]), cutoff=0.6):
            sug = Suggestion("high", f"`{owner}` has no `{attr}` — did you mean `.{c}`?")
            sug.edit = ctx.find_edit(attr, c)
            out.append(sug)
        return out or [Suggestion("medium", f"`{attr}` is not a method of `{owner}`", ["Check the variable's real type (print(type(x)))."])]
    for path, s in ctx.idx.get(owner, []):
        if s.kind == "class":
            f = ctx.proj.files[path]
            members = {t.name for t in f.symbols if t.parent == owner}
            members |= set(re.findall(r"self\.(\w+)\s*(?::[^=\n]+)?=", f.text))
            for c in _close(attr, members, cutoff=0.6):
                sug = Suggestion("high", f"Class `{owner}` ({path}:{s.line}) has no `{attr}` — did you mean `{c}`?")
                sug.edit = ctx.find_edit(attr, c)
                out.append(sug)
            if not out:
                other = [(p, t) for p, t in ctx.idx.get(attr, []) if t.parent and t.parent != owner]
                if other:
                    out.append(Suggestion("medium", f"`{attr}` exists on another class: {other[0][0]}:{other[0][1].line} (`{other[0][1].parent}`)",
                                          ["Is the object a different type than you expect?"]))
                out.append(Suggestion("medium", f"`{owner}` defines no `{attr}`", [f"Defined in {path}:{s.line}; add it or fix the caller."]))
            return out
    mod = next((p for p in ctx.proj.files if ctx.proj.files[p].modname.split(".")[-1] == owner.split(".")[-1]), None)
    if mod:
        names = {s.name for s in ctx.proj.files[mod].symbols if not s.parent}
        for c in _close(attr, names):
            sug = Suggestion("high", f"Module {mod} has no `{attr}` — did you mean `{c}`?")
            sug.edit = ctx.find_edit(attr, c)
            out.append(sug)
    return out or [Suggestion("medium", f"`{owner}` object has no attribute `{attr}`",
                              ["Inspect its type; it may be a different class, or a property that is defined conditionally."])]


def r_key(ctx: Ctx, key: str) -> List[Suggestion]:
    pat = re.compile(r"""['"]%s['"]""" % re.escape(key))
    hits = [(p, i, ln.strip()) for p, f in ctx.proj.files.items() for i, ln in enumerate(f.text.splitlines(), 1) if pat.search(ln)]
    notes = [f"{p}:{i}  {t[:90]}" for p, i, t in hits[:6]]
    sets = [h for h in hits if re.search(r"""\[['"]%s['"]\]\s*=|['"]%s['"]\s*:""" % (re.escape(key), re.escape(key)), h[2])]
    out = []
    if not sets:
        out.append(Suggestion("high", f"Key `{key}` is read but never assigned anywhere in the project", notes))
    else:
        out.append(Suggestion("medium", f"Key `{key}` is set in {len(sets)} place(s) — the failing path didn't set it", notes))
    if ctx.cf:
        keys = set(re.findall(r"""['"]([A-Za-z_]\w*)['"]""", ctx.cf.text))
        for c in _close(key, keys):
            sug = Suggestion("medium", f"Possible typo: `{key}` → `{c}` (used elsewhere in this file)")
            sug.edit = ctx.replace_edit(key, c)
            out.append(sug)
    out.append(Suggestion("low", "Use `.get(key, default)` if the key is legitimately optional"))
    return out


def r_args(ctx: Ctx, fname: str, rest: str) -> List[Suggestion]:
    parts = fname.split(".")
    name = parts[-2] if parts[-1] == "__init__" and len(parts) > 1 else parts[-1]
    sigs = [(p, s) for p, s in ctx.idx.get(name, []) if s.kind in ("function", "method", "class")]
    notes: List[str] = []
    for p, s in sigs[:3]:
        notes.append(f"definition: {s.sig}   [{p}:{s.line}]")
        if s.kind == "class":
            init = [(q, t) for q, t in ctx.idx.get("__init__", []) if t.parent == name]
            notes += [f"__init__:   {t.sig}   [{q}:{t.line}]" for q, t in init[:1]]
    calls = [(p, i, ln.strip()) for p, f in ctx.proj.files.items() for i, ln in enumerate(f.text.splitlines(), 1)
             if re.search(rf"\b{re.escape(name)}\(", ln) and not re.match(r"\s*(def|class|async def)\b", ln)]
    notes += [f"call site: {p}:{i}  {t[:80]}" for p, i, t in calls[:5]]
    return [Suggestion("high", f"Call to `{name}` doesn't match its signature ({rest.strip()[:80]})",
                       notes + ["Pass the missing/extra argument, or change the signature (and update all call sites above)."])]


def r_file(ctx: Ctx, path: str) -> List[Suggestion]:
    notes = [f"Relative paths resolve against the current directory: {os.getcwd()}",
             "Build paths from the script location: Path(__file__).parent / 'name'"]
    out = [Suggestion("high", f"File not found: `{path}`", notes)]
    base = os.path.basename(path)
    d = (ctx.proj.root / path).parent
    near: List[str] = []
    if d.is_dir():
        near = _close(base, os.listdir(d), cutoff=0.6)
        ci = [x for x in os.listdir(d) if x.lower() == base.lower() and x != base]
        near = ci + near
    near += [f"{p}" for p in ctx.proj.files if posixpath.basename(p) == base][:3]
    for n in near[:4]:
        out.append(Suggestion("medium", f"Similar existing file: `{n}`"))
    return out


def r_syntax(ctx: Ctx) -> List[Suggestion]:
    cf = ctx.cf
    out: List[Suggestion] = []
    if cf and cf.lang == "python":
        try:
            ast.parse(cf.text)
        except SyntaxError as e:
            out.append(Suggestion("high", f"{cf.path}:{e.lineno} — {e.msg}"))
    lines = cf.text.splitlines() if cf else []
    if ctx.culprit and lines:
        i = ctx.culprit[1]
        for j in range(max(0, i - 4), min(len(lines), i)):
            ln = lines[j].rstrip()
            if re.match(r"\s*(def|if|elif|else|for|while|class|try|except|finally|with)\b", ln) and not ln.endswith((":", ",", "(", "\\")) and "#" not in ln:
                out.append(Suggestion("medium", f"Line {j + 1} looks like a block header missing a trailing colon", [ln.strip()]))
        window = "\n".join(lines[max(0, i - 6):i])
        if window.count("(") != window.count(")") or window.count("[") != window.count("]") or window.count("{") != window.count("}"):
            out.append(Suggestion("medium", "Unbalanced brackets in the lines just above the failure — look for a missing closer"))
    return out or [Suggestion("medium", "Syntax error: read the line and the one before it; mismatched brackets/quotes are the usual cause")]


def r_js_module(ctx: Ctx, spec: str) -> List[Suggestion]:
    cf = ctx.cf
    if spec.startswith("."):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(cf.path) if cf else "", spec))
        d, stem = posixpath.dirname(base), posixpath.basename(base)
        pool = [posixpath.splitext(p)[0] for p in ctx.proj.files if posixpath.dirname(p) == d]
        near = _close(stem, [posixpath.basename(x) for x in pool], cutoff=0.6)
        ci = [posixpath.basename(x) for x in pool if posixpath.basename(x).lower() == stem.lower() and posixpath.basename(x) != stem]
        out = [Suggestion("high", f"`{spec}` doesn't resolve to a file (looked in {d or '.'})")]
        for c in ci + near:
            sug = Suggestion("high", f"Did you mean `{posixpath.join(posixpath.dirname(spec), c)}`?"
                             + ("  (case mismatch — fails on Linux/CI)" if c in ci else ""))
            sug.edit = ctx.replace_edit(spec, posixpath.join(posixpath.dirname(spec), c)) if cf else None
            out.append(sug)
        return out
    cfg = tools.search_config(ctx.proj.root, f'"{spec.split("/")[0]}"')
    if cfg:
        return [Suggestion("high", f"`{spec}` is listed in package.json but not installed", ["Run: npm install   (or yarn / pnpm install)", cfg[0]])]
    return [Suggestion("medium", f"`{spec}` is not a dependency yet", [f"Run: npm install {spec}"])]


def r_js_undef_prop(ctx: Ctx, what: str, prop: str) -> List[Suggestion]:
    sug = Suggestion("medium", f"Something is {what} before `.{prop}` is read",
                     ["Find where the object on this line is created; a lookup or async call returned nothing.",
                      f"Safe read: `?.{prop}` (and a fallback with `??`)."])
    if ctx.culprit and f".{prop}" in ctx.line_text:
        sug.edit = ("replace", ctx.culprit[0], ctx.culprit[1], ctx.line_text.rstrip(),
                    ctx.line_text.replace(f".{prop}", f"?.{prop}", 1).rstrip())
    return [sug]


def r_not_function(ctx: Ctx, name: str) -> List[Suggestion]:
    last = name.split(".")[-1]
    notes = [f"{p}:{s.line}  {s.kind} `{s.sig[:70]}`" for p, s in ctx.idx.get(last, [])[:4]]
    return [Suggestion("medium", f"`{name}` is not a function at runtime",
                       notes + ["Common cause: default vs named export mismatch (`import x` vs `import { x }`), or a circular import leaving it undefined."])]


def r_undefined_ref(ctx: Ctx, sym: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    defs = ctx.idx.get(sym, [])
    impl = [(p, s) for p, s in defs if not p.endswith(HDR)]
    if impl:
        p, s = impl[0]
        base = posixpath.basename(p)
        cfg = tools.search_config(ctx.proj.root, base) or tools.search_config(ctx.proj.root, os.path.splitext(base)[0] + ".o")
        out.append(Suggestion("high", f"`{sym}` is defined in {p}:{s.line} — make sure that file is compiled and linked",
                              ["A build file references it: " + cfg[0] + "  (check it is in the link step)" if cfg
                               else "No Makefile/CMake/meson entry mentions that file — add it to the build."]))
    elif defs:
        out.append(Suggestion("high", f"`{sym}` is declared in {defs[0][0]} but never defined", ["Implement it in a .c/.cpp file (check extern \"C\" for C++/C mixes)."]))
    for pat, flag in LINK_LIBS:
        if re.match(pat, sym):
            out.append(Suggestion("high", f"`{sym}` comes from a system library — add `{flag}` to the link command"))
    if not out:
        out.append(Suggestion("medium", f"`{sym}` is not defined in this project",
                              ["External library? Add its -l flag / link target.", "C++ name mangling mismatch? Wrap the declaration in extern \"C\"."]))
    return out


def r_missing_header(ctx: Ctx, hdr: str) -> List[Suggestion]:
    base = posixpath.basename(hdr)
    found = [p for p in ctx.proj.files if posixpath.basename(p) == base]
    out = [Suggestion("high", f"`{hdr}` exists at {p}", [f"Add `-I{posixpath.dirname(p) or '.'}` to the compiler flags, or include it by relative path."]) for p in found[:3]]
    for c in _close(base, [posixpath.basename(p) for p in ctx.proj.files if p.endswith(HDR)]):
        out.append(Suggestion("medium", f"Possible typo: `{base}` → `{c}`"))
    return out or [Suggestion("medium", f"`{hdr}` is not in this project — a system/third-party header; install its dev package")]


def r_implicit_decl(ctx: Ctx, sym: str) -> List[Suggestion]:
    out: List[Suggestion] = []
    for path, s in ctx.idx.get(sym, []):
        hint = ctx.import_hint(path, sym)
        if hint and ctx.cf:
            sug = Suggestion("high", f"`{sym}` is declared/defined in {path}:{s.line} — include its header")
            sug.edit = ("insert", ctx.cf.path, ctx.insert_after(), "", hint)
            out.append(sug)
            break
    if not out and sym in C_STD and ctx.cf:
        sug = Suggestion("high", f"`{sym}` needs `<{C_STD[sym]}>`")
        sug.edit = ("insert", ctx.cf.path, ctx.insert_after(), "", f"#include <{C_STD[sym]}>")
        out.append(sug)
    return out or [Suggestion("medium", f"No declaration of `{sym}` found in the project — add a prototype or the right include")]


def r_generic(ctx: Ctx) -> List[Suggestion]:
    out: List[Suggestion] = []
    msg = ctx.msg or ctx.text.strip().splitlines()[-1] if ctx.text.strip() else ""
    lit = max((s for s in re.split(r"['\"`{}\d]+", msg) if len(s.strip()) >= 12), key=len, default="").strip()
    if lit:
        hits = [(p, i) for p, f in ctx.proj.files.items() for i, ln in enumerate(f.text.splitlines(), 1) if lit in ln]
        if hits:
            out.append(Suggestion("high", "This message text is produced here:", [f"{p}:{i}" for p, i in hits[:5]]))
    words = [w for w in re.findall(r"[`'\"]([A-Za-z_]\w{2,})[`'\"]", msg)] or re.findall(r"\b[A-Za-z_]\w{4,}\b", msg)
    for w in dict.fromkeys(words):
        d = ctx.idx.get(w)
        if d:
            out.append(Suggestion("medium", f"`{w}` appears in the error and is defined at " + ", ".join(f"{p}:{s.line}" for p, s in d[:3])))
    return out[:5] or [Suggestion("low", "No rule matched. Use the located code + context above, or `--llm` to build a prompt for a model")]


RULES = [
    (r"NameError: name '(\w+)' is not defined", lambda c, m: r_symbol_missing(c, m[1])),
    (r"UnboundLocalError.*?'(\w+)'", lambda c, m: [Suggestion("high", f"`{m[1]}` is assigned later in the function, so Python treats it as local here",
        ["Initialise it before this line, or declare `global`/`nonlocal` if you mean the outer one."])]),
    (r"(?:ModuleNotFoundError|ImportError): No module named '([\w.]+)'", lambda c, m: r_module_not_found(c, m[1])),
    (r"ImportError: cannot import name '(\w+)' from '([\w.]+)'", lambda c, m: r_import_name(c, m[1], m[2])),
    (r"AttributeError: '([\w.]+)' object has no attribute '(\w+)'", lambda c, m: r_attr(c, m[1], m[2])),
    (r"AttributeError: (?:module|type object) '([\w.]+)' has no attribute '(\w+)'", lambda c, m: r_attr(c, m[1], m[2])),
    (r"KeyError: ['\"]?([^'\"\n]+)['\"]?", lambda c, m: r_key(c, m[1])),
    (r"TypeError: ([\w.]+)\(\) (missing \d+ required.*|takes .*|got an unexpected keyword.*)", lambda c, m: r_args(c, m[1], m[2])),
    (r"(?:FileNotFoundError|IOError|ENOENT).*?['\"]([^'\"]+)['\"]", lambda c, m: r_file(c, m[1])),
    (r"(?:SyntaxError|IndentationError|TabError)", lambda c, m: r_syntax(c)),
    (r"Cannot find module '([^']+)'", lambda c, m: r_js_module(c, m[1])),
    (r"Cannot read propert(?:y|ies) of (undefined|null) \(reading '(\w+)'\)", lambda c, m: r_js_undef_prop(c, m[1], m[2])),
    (r"(?:ReferenceError: (\w+) is not defined|Cannot find name '(\w+)')", lambda c, m: r_symbol_missing(c, m[1] or m[2])),
    (r"([\w.$]+) is not a function", lambda c, m: r_not_function(c, m[1])),
    (r"undefined reference to [`'‘]?(\w+)", lambda c, m: r_undefined_ref(c, m[1])),
    (r"fatal error: ([\w./+-]+): No such file", lambda c, m: r_missing_header(c, m[1])),
    (r"implicit declaration of function [`'‘]?(\w+)", lambda c, m: r_implicit_decl(c, m[1])),
    (r"cannot find (?:value|function|type|struct|macro|trait|name) [`'](\w+)[`']", lambda c, m: r_symbol_missing(c, m[1])),
    (r"unresolved import [`']([\w:]+)[`']", lambda c, m: r_symbol_missing(c, m[1].split("::")[-1])),
    (r"undefined: (\w+)", lambda c, m: r_symbol_missing(c, m[1])),
    (r"cannot find symbol[\s\S]*?symbol:\s+(?:class|variable|method)\s+(\w+)", lambda c, m: r_symbol_missing(c, m[1])),
]


def diagnose(ctx: Ctx) -> List[Suggestion]:
    hay = ctx.text
    for rx, fn in RULES:
        m = re.search(rx, hay)
        if m:
            res = fn(ctx, m)
            if res:
                return res
    return r_generic(ctx)


# ───────────────────────── report ─────────────────────────

def _enclosing(ctx: Ctx, path: str, line: int) -> Optional[Symbol]:
    f = ctx.proj.files[path]
    if f.lang == "python":
        tree = ctx.tree(path)
        best = None
        if tree is not None:
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.lineno <= line <= getattr(n, "end_lineno", n.lineno):
                    if best is None or n.lineno >= best.lineno:
                        best = n
        if best:
            return next((s for s in f.symbols if s.line == best.lineno and s.name == best.name), None)
    cands = [s for s in f.symbols if s.line <= line and s.kind in ("function", "method")]
    return max(cands, key=lambda s: s.line) if cands else None


def fix_report(proj: Project, text: str, context: int = 4, use_git: bool = True, use_lint: bool = True) -> Tuple[str, Ctx]:
    kind, msg = error_summary(text)
    located: List[Tuple[str, int, str]] = []
    for fr in parse_frames(text):
        p = locate(proj, fr.raw)
        if p:
            located.append((p, fr.line, fr.func))
    ctx = Ctx(proj, text, kind, msg, located)
    L: List[str] = []
    L.append(f"mole fix — {kind + ': ' if kind else ''}{msg[:140] or '(no recognisable error line)'}\n")

    if ctx.culprit:
        path, line, func = ctx.culprit
        f = proj.files[path]
        part = proj.part_by_id(proj.part_of[path])
        enc = _enclosing(ctx, path, line)
        L.append("WHERE IT BREAKS")
        L.append(f"  {path}:{line}" + (f"  in {enc.sig}" if enc else (f"  in {func}" if func else "")))
        lines = f.text.splitlines()
        for i in range(max(1, line - context), min(len(lines), line + context) + 1):
            L.append(f"  {'>' if i == line else ' '} {i:>4} | {lines[i - 1][:140]}")
        others = [x for x in located if x != ctx.culprit]
        if others:
            L.append("  call chain (other project frames): " + " → ".join(f"{p}:{n}" for p, n, _ in others[:5]))
        L.append("\nCONTEXT FROM THE MAP")
        L.append(f"  part {part.id} `{part.name}` — {part.purpose[:90]}")
        callers = sorted(proj.graph.inn.get(path, {}))[:5]
        callees = sorted(proj.graph.out.get(path, {}))[:5]
        L.append(f"  imported by: {', '.join(callers) or '—'}")
        L.append(f"  imports:     {', '.join(callees) or '—'}")
        if use_git and tools.in_git(proj.root):
            b = tools.git_blame(proj.root, path, line)
            if b:
                L.append(f"  git blame L{line}: {b}")
            for r in tools.git_recent(proj.root, path, 3):
                L.append(f"  git log: {r}")
            near = tools.git_diff_near(proj.root, path, line)
            if near:
                L.append("  ⚠ UNCOMMITTED CHANGES near this line (likely culprit if it worked before):")
                L += [f"    {x}" for x in near]
        if use_lint and f.lang == "python":
            tool, issues = tools.lint_python(proj.root, path)
            if issues:
                L.append(f"  {tool} on this file:")
                L += [f"    {i}" for i in issues]
            elif not tool:
                L.append("  (tip: install `ruff` for extra lint checks here)")
        L.append("")
    else:
        L.append("No stack frame points into this project — searching by message instead.\n")

    sugs = diagnose(ctx)
    L.append("DIAGNOSIS & SUGGESTED FIXES  (nothing is changed automatically)")
    for i, s in enumerate(sugs[:6], 1):
        L.append(f"  {i}. [{s.conf}] {s.title}")
        for n in s.notes[:6]:
            L.append(f"       {n}")
        if s.edit:
            k, p, ln, old, new = s.edit
            if k == "replace":
                L.append(f"       edit {p}:{ln}\n         - {old.strip()}\n         + {new.strip()}")
            else:
                L.append(f"       edit {p}: add after line {ln}\n         + {new}")
    L.append("")
    if ctx.culprit:
        L.append(f"NEXT:  mole focus {ctx.culprit[0]}   ·   mole pack {proj.part_of[ctx.culprit[0]]}   ·   add --llm to build a prompt only if the rules above don't solve it")
    return "\n".join(L), ctx
