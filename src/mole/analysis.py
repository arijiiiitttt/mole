"""Architecture & risk analysis on top of the map. Deterministic, local, no AI.

impact    blast radius of a file or symbol (transitive dependents, tests to run)
arch      dependency cycles (Tarjan SCC) and architectural layers of the parts
hotspots  complexity × git churn × importance → where bugs are most likely to live
coupling  files that change together in git history but share no dependency (hidden coupling)
dead      definitions nothing else mentions (candidates only: dynamic use is invisible)
callers   every place a symbol is used, grouped by part
review    changed files → parts → blast radius → tests → risk
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict, deque
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import tools
from .core import Project

_IDENT = re.compile(r"[A-Za-z_]\w+")
TEST_RX = re.compile(r"(^|/)(tests?|spec|specs|__tests__|e2e|integration)(/|$)|(^|/)test_[^/]*$|[._-](test|spec)\.[a-z]+$|_test\.(go|py|rs|cc|cpp|c)$", re.I)
BRANCH_RX = re.compile(r"\b(?:if|elif|else if|for|while|case|catch|except|switch|when|match)\b|&&|\|\||\?\s")


def is_test(path: str) -> bool:
    return bool(TEST_RX.search(path))


def runnable(paths: Iterable[str]) -> List[str]:
    """Test files you would actually run (not fixtures / package markers)."""
    skip = ("conftest.py", "__init__.py", "setup.py", "helpers.py", "utils.py", "support.js")
    return sorted(p for p in paths if is_test(p) and p.rsplit("/", 1)[-1] not in skip and "/support/" not in p and "/fixtures/" not in p)


# ───────────── graph algorithms ─────────────

def sccs(nodes: Iterable[str], adj: Dict[str, Iterable[str]]) -> List[List[str]]:
    """Tarjan's strongly connected components (iterative, safe for deep graphs)."""
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on: Set[str] = set()
    stack: List[str] = []
    res: List[List[str]] = []
    i = 0
    for v0 in nodes:
        if v0 in index:
            continue
        index[v0] = low[v0] = i
        i += 1
        stack.append(v0)
        on.add(v0)
        work = [(v0, iter(adj.get(v0, ())))]
        while work:
            v, it = work[-1]
            pushed = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = i
                    i += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(adj.get(w, ()))))
                    pushed = True
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            if pushed:
                continue
            work.pop()
            if work:
                u = work[-1][0]
                low[u] = min(low[u], low[v])
            if low[v] == index[v]:
                comp: List[str] = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                res.append(sorted(comp))
    return res


def file_cycles(proj: Project) -> List[List[str]]:
    comps = [c for c in sccs(proj.files, {p: list(o) for p, o in proj.graph.out_rt.items()}) if len(c) > 1]
    return sorted(comps, key=lambda c: (-len(c), c[0]))


def weakest_link(proj: Project, comp: List[str]) -> Optional[Tuple[str, str, int]]:
    inside = set(comp)
    edges = [(a, b, w) for a in comp for b, w in proj.graph.out_rt.get(a, {}).items() if b in inside]
    return min(edges, key=lambda e: (e[2], proj.files[e[1]].rank, e[0], e[1])) if edges else None


def layers(proj: Project) -> Tuple[List[List[str]], List[List[str]]]:
    """(layers top→bottom as part-id lists, part-level cycles). Layer 0 = nothing depends on it."""
    adj = {p.id: list(p.depends_on) for p in proj.parts}
    comps = sccs(adj, adj)
    cid = {n: i for i, c in enumerate(comps) for n in c}
    preds: Dict[int, Set[int]] = defaultdict(set)
    succ: Dict[int, Set[int]] = defaultdict(set)
    for a, targets in adj.items():
        for b in targets:
            if cid[a] != cid[b]:
                succ[cid[a]].add(cid[b])
                preds[cid[b]].add(cid[a])
    level: Dict[int, int] = {}
    q = deque(i for i in range(len(comps)) if not preds[i])
    indeg = {i: len(preds[i]) for i in range(len(comps))}
    for i in q:
        level[i] = 0
    while q:
        c = q.popleft()
        for d in succ[c]:
            level[d] = max(level.get(d, 0), level[c] + 1)
            indeg[d] -= 1
            if indeg[d] == 0:
                q.append(d)
    out: Dict[int, List[str]] = defaultdict(list)
    for i, comp in enumerate(comps):
        out[level.get(i, 0)] += comp
    return [sorted(out[k]) for k in sorted(out)], [c for c in comps if len(c) > 1]


# ───────────── symbol usage ─────────────

def token_sets(proj: Project) -> Dict[str, Set[str]]:
    cache = getattr(proj, "_tok", None)
    if cache is None:
        cache = {p: set(_IDENT.findall(f.text)) for p, f in proj.files.items()}
        proj._tok = cache  # type: ignore[attr-defined]
    return cache


def usages(proj: Project, name: str, limit: int = 400) -> List[Tuple[str, int, str]]:
    rx = re.compile(rf"\b{re.escape(name)}\b")
    defs = {(p, s.line) for p, f in proj.files.items() for s in f.symbols if s.name == name}
    toks = token_sets(proj)
    out: List[Tuple[str, int, str]] = []
    for p, f in proj.files.items():
        if name not in toks[p]:
            continue
        for i, ln in enumerate(f.text.splitlines(), 1):
            if rx.search(ln) and (p, i) not in defs:
                out.append((p, i, ln.strip()[:120]))
                if len(out) >= limit:
                    return out
    return out


# ───────────── impact ─────────────

def reverse_reach(proj: Project, seeds: Iterable[str], max_depth: int = 6) -> Dict[str, int]:
    depth = {s: 0 for s in seeds}
    q = deque(depth)
    while q:
        p = q.popleft()
        if depth[p] >= max_depth:
            continue
        for u in proj.graph.inn.get(p, {}):
            if u not in depth:
                depth[u] = depth[p] + 1
                q.append(u)
    return depth


def _related_tests(proj: Project, paths: Iterable[str]) -> Set[str]:
    stems = {re.sub(r"^test_|_test$|\.test$|\.spec$", "", p.rsplit("/", 1)[-1].rsplit(".", 1)[0]) for p in paths}
    return {p for p in runnable(proj.files) if re.sub(r"^test_|_test$|\.test$|\.spec$", "", p.rsplit("/", 1)[-1].rsplit(".", 1)[0]) in stems}


def impact(proj: Project, target: str, max_depth: int = 6) -> Dict:
    key = target.strip().lstrip("./")
    seeds = [p for p in proj.files if p == key] or [p for p in proj.files if p.endswith("/" + key)]
    kind, direct_use = "file", []
    if not seeds:
        kind = "symbol"
        seeds = sorted({p for p, f in proj.files.items() for s in f.symbols if s.name == key})
        direct_use = sorted({p for p, _, _ in usages(proj, key)} - set(seeds))
        if not seeds:
            raise KeyError(target)
    reach = reverse_reach(proj, seeds + direct_use, max_depth)
    for d in direct_use:
        reach[d] = max(reach.get(d, 0), 1)
    dependents = {p: d for p, d in reach.items() if p not in seeds}
    tests = set(runnable(dependents)) | _related_tests(proj, seeds)
    parts = Counter(proj.part_of[p] for p in dependents)
    score = math.log2(1 + len(dependents)) * (1 + sum(proj.files[s].rank for s in seeds) * len(proj.files) / 4)
    risk = "HIGH" if score > 8 else "MEDIUM" if score > 4 else "LOW"
    return dict(kind=kind, seeds=seeds, dependents=dependents, tests=sorted(tests), parts=parts, risk=risk, score=score)


# ───────────── hotspots / coupling ─────────────

def complexity(proj: Project, path: str) -> float:
    f = proj.files[path]
    return len(BRANCH_RX.findall(f.text)) + f.lines / 20.0


def hotspots(proj: Project, since: str = "12 months ago", limit: int = 15):
    git = tools.in_git(proj.root)
    churn = tools.git_churn(proj.root, since) if git else {}
    rows = []
    cx = {p: complexity(proj, p) for p in proj.files}
    mx_c = max(cx.values()) or 1.0
    mx_ch = max((churn.get(p, (0, 0))[0] for p in proj.files), default=0) or 1
    n = len(proj.files)
    for p, f in proj.files.items():
        commits, lines = churn.get(p, (0, 0))
        c_n = cx[p] / mx_c
        h_n = commits / mx_ch if git else 0.0
        imp = min(1.0, f.rank * n / 10)
        score = (c_n ** 0.7) * ((h_n ** 0.7) if git else 1.0) * (0.5 + imp)
        rows.append((score, p, commits, lines, cx[p]))
    rows.sort(key=lambda r: (-r[0], r[1]))
    return rows[:limit], git


def hidden_coupling(proj: Project, min_count: int = 3, min_conf: float = 0.4, limit: int = 20):
    if not tools.in_git(proj.root):
        return None
    single, pairs = tools.git_cochange(proj.root)
    res = []
    for (a, b), c in pairs.items():
        if c < min_count or a not in proj.files or b not in proj.files:
            continue
        conf = c / min(single[a], single[b])
        linked = b in proj.graph.out.get(a, {}) or a in proj.graph.out.get(b, {})
        if conf >= min_conf and not linked:
            res.append((c, conf, a, b, proj.part_of[a] != proj.part_of[b]))
    res.sort(key=lambda r: (-r[0], -r[1], r[2]))
    return res[:limit]


# ───────────── dead code candidates ─────────────

def dead_candidates(proj: Project, limit: int = 40):
    toks = token_sets(proj)
    owners: Dict[str, int] = Counter(s.name for f in proj.files.values() for s in f.symbols)
    rows = []
    for p, f in proj.files.items():
        if is_test(p) or f.entry:
            continue
        for s in f.symbols:
            if s.parent or s.kind not in ("function", "class", "struct", "interface", "trait") or len(s.name) < 4:
                continue
            if s.name in ("main", "setup", "teardown", "init", "run") or s.name.startswith("__") or owners[s.name] > 1:
                continue
            if any(s.name in toks[q] for q in toks if q != p):
                continue
            own = len(re.findall(rf"\b{re.escape(s.name)}\b", f.text))
            if own <= 1:
                rows.append(((s.end - s.line + 1) if s.end else 1, p, s))
    rows.sort(key=lambda r: (-r[0], r[1]))
    return rows[:limit]


# ───────────── review ─────────────

def review(proj: Project, ref: str = "HEAD") -> Dict:
    if not tools.in_git(proj.root):
        raise RuntimeError("not a git repository")
    changed = [p for p in tools.git_changed(proj.root, ref) if p in proj.files]
    if not changed:
        return dict(changed=[], parts={}, reach={}, tests=[], risk="NONE", reasons=[])
    reach = reverse_reach(proj, changed, 3)
    blast = {p: d for p, d in reach.items() if p not in changed}
    tests = sorted(set(runnable(blast)) | _related_tests(proj, changed))
    parts = Counter(proj.part_of[p] for p in changed)
    reasons: List[str] = []
    n = len(proj.files)
    hubs = [p for p in changed if proj.files[p].rank * n >= 3]
    if hubs:
        reasons.append(f"touches {len(hubs)} high-importance file(s): {', '.join(hubs[:3])}")
    if len(blast) >= 20:
        reasons.append(f"blast radius is {len(blast)} files")
    if len(parts) >= 3:
        reasons.append(f"spans {len(parts)} parts")
    if not tests and any(not is_test(p) for p in changed):
        reasons.append("no related tests found")
    cyc = {p for c in file_cycles(proj) for p in c}
    if cyc & set(changed):
        reasons.append("changes a file inside a dependency cycle")
    risk = "HIGH" if len(reasons) >= 3 else "MEDIUM" if len(reasons) >= 1 else "LOW"
    return dict(changed=changed, parts=parts, reach=blast, tests=tests, risk=risk, reasons=reasons)


# ───────────── call hierarchy ─────────────

def _def_index(proj: Project) -> Dict[str, List[Tuple[str, "object"]]]:
    idx = getattr(proj, "_defidx", None)
    if idx is None:
        idx = defaultdict(list)
        for p, f in proj.files.items():
            for s in f.symbols:
                if s.kind in ("function", "method", "class", "struct", "macro"):
                    idx[s.name].append((p, s))
        proj._defidx = idx  # type: ignore[attr-defined]
    return idx


def symbol_at(proj: Project, path: str, line: int):
    """Innermost function/method (else class) containing `line`."""
    best = None
    for s in proj.files[path].symbols:
        if s.line <= line <= (s.end or s.line):
            if best is None or (s.kind in ("function", "method")) >= (best.kind in ("function", "method")) and s.line >= best.line:
                best = s
    return best


def find_symbol(proj: Project, name: str, path: str = ""):
    defs = [(p, s) for p, s in _def_index(proj).get(name, []) if not path or p == path]
    defs.sort(key=lambda d: (bool(d[1].parent) and d[1].kind != "method", d[0], d[1].line))
    return defs


_CALL = re.compile(r"(?:\b([A-Za-z_]\w*)\s*(?:\.|->|::)\s*)?\b([A-Za-z_]\w*)\s*\(")


def _receiver_ok(recv: str, sym, def_path: str) -> bool:
    """Does a call written as `recv.name(` / `name(` plausibly target `sym` defined in `def_path`?"""
    if sym.parent or sym.kind == "method":
        return bool(recv)                                         # methods are called through a receiver
    if not recv:
        return True
    return recv in def_path.replace(".", "/").split("/")            # module-qualified call (pkg.func)


def callees(proj: Project, path: str, sym, limit: int = 40) -> List[Tuple[str, "object"]]:
    """Definitions called from inside `sym` (receiver-aware; same-file and imported files preferred)."""
    f = proj.files[path]
    body = "\n".join(f.text.splitlines()[sym.line - 1:(sym.end or sym.line)])
    near = set(proj.graph.out.get(path, {})) | {path}
    idx = _def_index(proj)
    out: List[Tuple[str, object]] = []
    seen = set()
    for recv, name in dict.fromkeys(_CALL.findall(body)):
        if name == sym.name or name not in idx or len(name) < 2:
            continue
        cands = [c for c in idx[name] if _receiver_ok(recv, c[1], c[0])]
        pref = [c for c in cands if c[0] in near] or (cands if len(cands) <= 2 else [])
        if recv in ("self", "this", "cls"):
            pref = [c for c in pref if c[0] == path] or pref
        for p, s in pref[:2]:
            if (p, s.line) not in seen and not (p == path and s.line == sym.line):
                seen.add((p, s.line))
                out.append((p, s))
    return out[:limit]


def callers(proj: Project, name: str, target=None, target_path: str = "", limit: int = 60) -> List[Tuple[str, "object", int]]:
    """(path, enclosing definition, line) for every call-like use of `name` that plausibly targets `target`."""
    defs = {(p, s.line) for p, s in _def_index(proj).get(name, [])}
    toks = token_sets(proj)
    out: List[Tuple[str, object, int]] = []
    seen = set()
    for p, f in proj.files.items():
        if name not in toks[p]:
            continue
        for i, ln in enumerate(f.text.splitlines(), 1):
            if (p, i) in defs or re.match(r"\s*(?:async\s+)?(?:def|class|function|fn|func)\b", ln):
                continue
            hit = False
            for m in _CALL.finditer(ln):
                if m.group(2) != name:
                    continue
                hit = target is None or _receiver_ok(m.group(1) or "", target, target_path or p)
                if hit:
                    break
            if not hit:
                continue
            enc = symbol_at(proj, p, i)
            key = (p, enc.line if enc else 0)
            if key in seen:
                continue
            seen.add(key)
            out.append((p, enc, i))
            if len(out) >= limit:
                return out
    return out
