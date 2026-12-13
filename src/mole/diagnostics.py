"""Project diagnostics — like LSP diagnostics, but about *structure*, computed from mole's own analysis.

  cycle       a file sits inside a dependency cycle (warn)
  import      a relative import points at nothing in the project (warn)
  long        a very long function/method (warn ≥120 lines, info ≥80)
  complexity  a function with a lot of branching (warn)
  dead        a definition nothing else mentions (hint; candidates only)
  todo        TODO / FIXME / HACK / XXX / BUG / NOTE comments
  untested    an important file that no test reaches (info)
Everything is deterministic and local; nothing is executed.
"""
from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from . import analysis as an
from .core import Project

SEV_ORDER = {"error": 0, "warn": 1, "info": 2, "hint": 3}
SEV_ICON = {"error": "E", "warn": "W", "info": "I", "hint": "H"}
TODO_RX = re.compile(r"(?:#|//|/\*|\*|--|;|<!--|%)\s*(TODO|FIXME|HACK|XXX|BUG|NOTE)\b\s*(?:\([^)]*\))?\s*:?\s*(.*)")
TODO_SEV = {"FIXME": "warn", "BUG": "warn", "HACK": "warn", "XXX": "warn", "TODO": "info", "NOTE": "hint"}
SOURCES = ("cycle", "import", "long", "complexity", "dead", "todo", "untested")


@dataclass(frozen=True)
class Diag:
    path: str
    line: int
    sev: str
    msg: str
    source: str


def _find_line(text_lines: List[str], needle: str, import_only: bool = True) -> int:
    pat = re.compile(re.escape(needle))
    for i, ln in enumerate(text_lines[:400], 1):
        if pat.search(ln) and (not import_only or re.search(r"\b(import|require|include|from|use)\b", ln)):
            return i
    for i, ln in enumerate(text_lines[:400], 1):
        if pat.search(ln):
            return i
    return 1


def _find_spec_line(text_lines: List[str], spec: str) -> int:
    """Line of the import that mentions the longest findable prefix of the dotted spec."""
    parts = [x for x in spec.strip(".").split(".") if x]
    for k in range(len(parts), 0, -1):
        needle = ".".join(parts[:k])
        for i, ln in enumerate(text_lines[:400], 1):
            if needle in ln and re.search(r"\b(import|require|include|from|use)\b", ln):
                return i
    return 1


def _forward_covered(proj: Project, depth: int = 3) -> set:
    tests = an.runnable(proj.files)
    seen = set(tests)
    q = deque((t, 0) for t in tests)
    while q:
        p, d = q.popleft()
        if d >= depth:
            continue
        for t in proj.graph.out.get(p, {}):
            if t not in seen:
                seen.add(t)
                q.append((t, d + 1))
    return seen


def compute(proj: Project, sources: Optional[Iterable[str]] = None) -> List[Diag]:
    want = set(sources) if sources else set(SOURCES)
    out: List[Diag] = []
    lines_of = {p: f.text.splitlines() for p, f in proj.files.items()} if want & {"cycle", "import", "complexity"} else {}

    if "cycle" in want:
        for comp in an.file_cycles(proj)[:60]:
            inside = set(comp)
            for p in comp:
                partners = sorted(set(proj.graph.out_rt.get(p, {})) & inside)
                if not partners:
                    continue
                other = partners[0]
                stem = other.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                ln = _find_line(lines_of[p], stem)
                out.append(Diag(p, ln, "warn", f"runtime dependency cycle with {other}" + (f" (+{len(comp) - 2} more)" if len(comp) > 2 else ""), "cycle"))

    if "import" in want:
        for p, f in proj.files.items():
            for spec in dict.fromkeys(f.unresolved):
                out.append(Diag(p, _find_spec_line(lines_of[p], spec), "warn", f"cannot resolve {'relative ' if spec.startswith('.') else ''}import '{spec}'", "import"))

    if "long" in want or "complexity" in want:
        for p, f in proj.files.items():
            if an.is_test(p):
                continue
            ls = lines_of.get(p) or f.text.splitlines()
            for s in f.symbols:
                if s.kind not in ("function", "method") or not s.end:
                    continue
                size = s.end - s.line + 1
                if "long" in want and size >= 80:
                    out.append(Diag(p, s.line, "warn" if size >= 120 else "info", f"long {s.kind} `{s.name}` ({size} lines)", "long"))
                if "complexity" in want and size >= 20:
                    n = len(an.BRANCH_RX.findall("\n".join(ls[s.line - 1:s.end])))
                    if n >= 25:
                        out.append(Diag(p, s.line, "warn", f"high complexity in `{s.name}` ({n} branches)", "complexity"))

    if "dead" in want:
        for size, p, s in an.dead_candidates(proj, 300):
            out.append(Diag(p, s.line, "hint", f"unused {s.kind} `{s.name}` (nothing else mentions it)", "dead"))

    if "todo" in want:
        for p, f in proj.files.items():
            if not re.search(r"TODO|FIXME|HACK|XXX|BUG|NOTE", f.text):
                continue
            for i, ln in enumerate(f.text.splitlines(), 1):
                m = TODO_RX.search(ln)
                if m:
                    tag = m.group(1)
                    out.append(Diag(p, i, TODO_SEV[tag], f"{tag}: {m.group(2).strip()[:110]}".rstrip(": "), "todo"))

    if "untested" in want and an.runnable(proj.files):
        covered = _forward_covered(proj)
        n = len(proj.files)
        for p, f in proj.files.items():
            if an.is_test(p) or p in covered or f.rank * n < 2.0 or f.lines < 15:
                continue
            out.append(Diag(p, 1, "info", f"no test reaches this file (importance ×{f.rank * n:.1f})", "untested"))

    out.sort(key=lambda d: (SEV_ORDER[d.sev], d.path, d.line, d.source))
    return out


def by_path(diags: Iterable[Diag]) -> Dict[str, List[Diag]]:
    d: Dict[str, List[Diag]] = defaultdict(list)
    for x in diags:
        d[x.path].append(x)
    for v in d.values():
        v.sort(key=lambda x: (x.line, SEV_ORDER[x.sev]))
    return d


def counts(diags: Iterable[Diag]) -> Dict[str, int]:
    c = {"error": 0, "warn": 0, "info": 0, "hint": 0}
    for d in diags:
        c[d.sev] += 1
    return c
