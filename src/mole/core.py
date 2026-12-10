"""Build a Project: scan → analyze → resolve → partition → annotate.

Partitioning strategy ("follow the folders, then follow the wires"):
  1. Split recursively along the directory tree until each group fits the token budget.
  2. A directory that is still too big is clustered by its *dependency graph*
     (label propagation), and oversized clusters are chunked in BFS order so
     tightly-coupled files stay together.
  3. Tiny groups are merged into the neighbour they are most connected to.
Files are only ever *grouped*; nothing is moved, rewritten or renamed.
"""
from __future__ import annotations

import math
import posixpath
from functools import lru_cache
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import ctags, tools
from .analyzer import analyze_many
from .cache import Cache
from .config import ProjectConfig
from .graph import Graph, Resolver, add_cross_references, STOP
from .model import Part, SourceFile
from .scanner import scan


@dataclass
class Project:
    root: Path
    files: Dict[str, SourceFile]
    graph: Graph
    parts: List[Part]
    skipped: List[Tuple[str, str]]
    max_tokens: int
    min_tokens: int
    part_of: Dict[str, str] = field(default_factory=dict)
    config: Optional[ProjectConfig] = None
    engine: str = "regex"

    def entry_files(self) -> List[str]:
        """Detected entry points; if none, the best-ranked files nothing else imports (likely roots)."""
        found = [p for p in sorted(self.files) if self.files[p].entry]
        if found:
            return found
        roots = [p for p in self.files if not self.graph.inn.get(p) and self.graph.out.get(p)]
        return sorted(roots, key=lambda p: (-len(self.graph.out[p]), p))[:3]

    def part(self, key: str) -> Optional[Part]:
        key = key.lower().strip()
        for p in self.parts:
            if p.id == key or p.name.lower() == key:
                return p
        hits = [p for p in self.parts if key in p.name.lower() or key in p.id]
        return hits[0] if len(hits) >= 1 else None

    def part_by_id(self, pid: str) -> Part:
        return next(p for p in self.parts if p.id == pid)


# ───────────── partitioning ─────────────

def _common_dir(paths: List[str]) -> List[str]:
    dirs = [p.split("/")[:-1] for p in paths]
    out: List[str] = []
    for comp in zip(*dirs):
        if len(set(comp)) == 1:
            out.append(comp[0])
        else:
            break
    return out


def _size(paths: Iterable[str], files: Dict[str, SourceFile]) -> int:
    return sum(files[p].tokens for p in paths)


def _chunk(grp: List[str], g: Graph, files: Dict[str, SourceFile], max_tokens: int) -> List[List[str]]:
    S = set(grp)
    order: List[str] = []
    seen: Set[str] = set()
    for start in sorted(grp, key=lambda p: (-g.centrality(p), p)):
        if start in seen:
            continue
        seen.add(start)
        queue = deque([start])
        while queue:
            p = queue.popleft()
            order.append(p)
            for q, _w in sorted(g.und.get(p, {}).items(), key=lambda kv: (-kv[1], kv[0])):
                if q in S and q not in seen:
                    seen.add(q)
                    queue.append(q)
    chunks: List[List[str]] = [[]]
    cur = 0
    for p in order:
        t = files[p].tokens
        if chunks[-1] and cur + t > max_tokens:
            chunks.append([])
            cur = 0
        chunks[-1].append(p)
        cur += t
    return chunks


def _cluster(paths: List[str], g: Graph, files: Dict[str, SourceFile], max_tokens: int) -> List[List[str]]:
    S = set(paths)
    labels = {p: p for p in paths}
    order = sorted(paths)
    for _ in range(15):
        changed = False
        for p in order:
            score: Dict[str, float] = defaultdict(float)
            for q, w in g.und.get(p, {}).items():
                if q in S:
                    score[labels[q]] += w
            if not score:
                continue
            best = max(sorted(score), key=lambda lab: score[lab])
            if best != labels[p]:
                labels[p] = best
                changed = True
        if not changed:
            break
    groups: Dict[str, List[str]] = defaultdict(list)
    for p in paths:
        groups[labels[p]].append(p)
    out: List[List[str]] = []
    for grp in groups.values():
        out += _chunk(grp, g, files, max_tokens) if _size(grp, files) > max_tokens else [grp]
    return out


def _split(paths: List[str], g: Graph, files: Dict[str, SourceFile], max_tokens: int) -> List[List[str]]:
    if len(paths) == 1 or _size(paths, files) <= max_tokens:
        return [paths]
    plen = len(_common_dir(paths))
    buckets: Dict[str, List[str]] = defaultdict(list)
    for p in paths:
        parts = p.split("/")
        buckets[parts[plen] if len(parts) > plen + 1 else ""].append(p)
    if len(buckets) > 1:
        out: List[List[str]] = []
        for k in sorted(buckets):
            out += _split(buckets[k], g, files, max_tokens)
        return out
    return _cluster(paths, g, files, max_tokens)


def _shared_depth(a: List[str], b: List[str]) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _merge_small(groups: List[List[str]], g: Graph, files: Dict[str, SourceFile],
                 max_tokens: int, min_tokens: int) -> List[List[str]]:
    """Merge undersized groups into their best-connected neighbour: O(E log n) via group-level adjacency."""
    import heapq
    cap = max_tokens * 1.3
    members = {i: list(gr) for i, gr in enumerate(groups)}
    size = {i: _size(gr, files) for i, gr in members.items()}
    cdir = {i: _common_dir(gr) for i, gr in members.items()}
    owner = {p: i for i, gr in members.items() for p in gr}
    adj: Dict[int, Dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for p, nbrs in g.und.items():
        i = owner.get(p)
        if i is None:
            continue
        for q, w in nbrs.items():
            j = owner.get(q)
            if j is not None and j != i:
                adj[i][j] += w
    alive = set(members)
    heap = [(size[i], i) for i in members if size[i] < min_tokens]
    heapq.heapify(heap)
    while heap:
        sz, i = heapq.heappop(heap)
        if i not in alive or sz != size[i] or sz >= min_tokens:
            continue
        best, best_s = None, -1.0
        for j, w in adj[i].items():
            if j in alive and size[i] + size[j] <= cap:
                sc = w + 0.25 * _shared_depth(cdir[i], cdir[j])
                if sc > best_s:
                    best, best_s = j, sc
        if best is None:                                  # no linked neighbour: nearest directory with room
            for j in alive:
                if j != i and size[i] + size[j] <= cap:
                    sc = 0.25 * _shared_depth(cdir[i], cdir[j]) - size[j] / (cap * 1000.0)
                    if sc > best_s:
                        best, best_s = j, sc
        if best is None:
            continue
        j = best
        members[j] += members[i]
        size[j] += size[i]
        cdir[j] = _common_dir(members[j])
        for k, w in adj[i].items():
            if k != j and k in alive:
                adj[j][k] += w
                adj[k][j] += w
                adj[k].pop(i, None)
        adj[j].pop(i, None)
        alive.discard(i)
        if size[j] < min_tokens:
            heapq.heappush(heap, (size[j], j))
    return [members[i] for i in sorted(alive)]


def _name_parts(groups: List[List[str]], g: Graph) -> List[Tuple[str, List[str]]]:
    named: List[Tuple[str, List[str]]] = []
    for gr in groups:
        cd = _common_dir(gr)
        if cd:
            name = ".".join(cd)
        else:
            dirs = defaultdict(int)
            for p in gr:
                dirs[posixpath.dirname(p)] += 1
            top = max(sorted(dirs), key=lambda d: dirs[d])
            name = (top.replace("/", ".") or "root") + (f"+{len(dirs) - 1}dirs" if len(dirs) > 1 else "")
        named.append((name, gr))
    counts: Dict[str, int] = defaultdict(int)
    for n, _ in named:
        counts[n] += 1
    final: List[Tuple[str, List[str]]] = []
    used: Set[str] = set()
    for n, gr in sorted(named, key=lambda t: (t[0], sorted(t[1])[0])):
        if counts[n] > 1:
            top = max(gr, key=lambda p: (g.centrality(p), p))
            n2 = f"{n}~{posixpath.splitext(posixpath.basename(top))[0]}"
        else:
            n2 = n
        base, k = n2, 2
        while n2 in used:
            n2 = f"{base}-{k}"
            k += 1
        used.add(n2)
        final.append((n2, gr))
    return final


# ───────────── annotation ─────────────

def part_file_order(proj: Project, part: Part) -> List[str]:
    """Beginner-friendly order: entry points, then the most-used files, then the rest."""
    inside = set(part.files)

    def key(p: str):
        f = proj.files[p]
        used_here = sum(1 for q in proj.graph.inn.get(p, {}) if q in inside)
        return (not f.entry, -used_here, -f.rank, p)
    return sorted(part.files, key=key)


def file_role(proj: Project, p: str) -> str:
    f = proj.files[p]
    n_in, n_out = len(proj.graph.inn.get(p, {})), len(proj.graph.out.get(p, {}))
    if f.entry:
        return "entry"
    if n_in >= 3:
        return "hub"
    if n_in == 0 and n_out == 0:
        return "isolated"
    if n_out == 0:
        return "leaf"
    return "module"


def _purpose(proj: Project, part: Part) -> str:
    for p in part_file_order(proj, part):
        if proj.files[p].doc:
            return proj.files[p].doc
    names: List[str] = []
    for p in part_file_order(proj, part):
        for s in proj.files[p].symbols:
            if not s.parent and not s.name.startswith("_") and s.kind in ("class", "struct", "function", "interface", "trait"):
                names.append(s.name)
    names = list(dict.fromkeys(names))
    if not names:
        return f"{len(part.files)} file(s) under `{part.name}`"
    head = ", ".join(names[:5])
    more = f" (+{len(names) - 5} more)" if len(names) > 5 else ""
    return f"Defines {head}{more}"



_SPLIT = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
TERM_STOP = set(STOP) | set("src lib index file files the and for not all new old tmp app mod pkg impl base impl self cls".split())


_DISPLAY: Dict[str, str] = {}      # stem → a readable original word (for showing keywords)


def _stem(t: str) -> str:
    if t.endswith("ies") and len(t) > 5:
        return t[:-3] + "y"
    if t.endswith("s") and len(t) > 4 and not t.endswith(("ss", "is", "us", "os")):
        return t[:-1]
    if t.endswith("ing") and len(t) > 6:
        base = t[:-3]
        return base[:-1] if len(base) > 3 and base[-1] == base[-2] and base[-1] not in "aeiouls" else base
    return t


@lru_cache(maxsize=200_000)
def _split_cached(text: str) -> Tuple[str, ...]:
    return tuple(_split_terms(text))


def split_terms(text: str) -> List[str]:
    return list(_split_cached(text)) if len(text) < 200 else _split_terms(text)


def _split_terms(text: str) -> List[str]:
    out = []
    for w in re.split(r"[^A-Za-z0-9]+", text):
        for t in _SPLIT.findall(w):
            t = t.lower()
            if len(t) > 2 and t not in TERM_STOP:
                st = _stem(t)
                if st not in _DISPLAY or len(t) <= len(_DISPLAY[st]):
                    _DISPLAY[st] = t
                out.append(st)
    return out


def compute_terms(f: SourceFile) -> None:
    t: Dict[str, float] = defaultdict(float)
    for comp in f.path.split("/"):
        for w in split_terms(posixpath.splitext(comp)[0]):
            t[w] += 3
    for s in f.symbols:
        wgt = 3 if s.kind in ("class", "struct", "interface", "trait", "module") else 2
        for w in split_terms(s.name):
            t[w] += wgt / (1 + 0.5 * bool(s.parent))
        for w in split_terms(s.doc):
            t[w] += 1
    for w in split_terms(f.doc):
        t[w] += 1.5
    f.terms = dict(t)


def _keywords(parts: List[Part], files: Dict[str, SourceFile], k: int = 5) -> None:
    tf: List[Dict[str, float]] = []
    df: Dict[str, int] = defaultdict(int)
    for p in parts:
        agg: Dict[str, float] = defaultdict(float)
        for fp in p.files:
            for w, v in files[fp].terms.items():
                agg[w] += v
        tf.append(agg)
        for w in agg:
            df[w] += 1
    n = len(parts)
    for p, agg in zip(parts, tf):
        scored = sorted(agg, key=lambda w: (-agg[w] * math.log(1 + n / df[w]), w))
        p.keywords = [_DISPLAY.get(w, w) for w in scored[:k]]


def build_project(
    root: str,
    max_tokens: int = 6000,
    min_tokens: int = 900,
    exclude: Iterable[str] = (),
    max_file_kb: int = 1024,
    langs: Optional[Set[str]] = None,
    use_cache: bool = True,
    jobs: int = 0,
    engine: str = "auto",
    include_vendored: bool = False,
    include_generated: bool = False,
    history: bool = False,
) -> Project:
    rootp = Path(root).resolve()
    flist, skipped = scan(rootp, exclude, max_file_kb, langs, include_vendored, include_generated)
    files = {f.path: f for f in flist}
    use_ctags = engine == "ctags" or (engine == "auto" and ctags.available())
    cache = Cache(rootp, use_cache, "+ctags" if use_ctags else "")
    todo = [f for f in flist if not cache.restore(f)]
    analyze_many(todo, jobs)
    if use_ctags and todo:
        ctags.apply(todo, ctags.run(rootp, todo))
    for f in todo:
        cache.put(f)
    cache.save(set(files))
    cfg = ProjectConfig(rootp)
    resolver = Resolver(flist, rootp.name, cfg)
    for f in flist:
        resolver.resolve(f)
        compute_terms(f)
    add_cross_references(flist)
    g = Graph(flist)
    if history and tools.in_git(rootp):          # files that change together belong together
        _single, pairs = tools.git_cochange(rootp)
        for (a, b), cnt in pairs.items():
            if cnt >= 2 and a in files and b in files:
                g.und[a][b] += min(cnt, 5) * 0.3
                g.und[b][a] += min(cnt, 5) * 0.3

    paths = sorted(files)
    groups = _split(paths, g, files, max_tokens) if paths else []
    groups = _merge_small(groups, g, files, max_tokens, min_tokens)
    named = _name_parts(groups, g)

    parts: List[Part] = []
    for i, (name, gr) in enumerate(named, 1):
        parts.append(Part(
            id=f"p{i:02d}", name=name, files=sorted(gr),
            tokens=_size(gr, files), lines=sum(files[p].lines for p in gr),
            entries=[p for p in sorted(gr) if files[p].entry],
        ))
    proj = Project(rootp, files, g, parts, skipped, max_tokens, min_tokens,
                   config=cfg, engine="ctags" if use_ctags else "regex")
    for p in parts:
        for fp in p.files:
            proj.part_of[fp] = p.id
    for p in parts:
        dep: Dict[str, List] = defaultdict(list)
        used: Dict[str, List] = defaultdict(list)
        ext: Dict[str, int] = defaultdict(int)
        for fp in p.files:
            for t in g.out.get(fp, {}):
                if proj.part_of[t] != p.id:
                    dep[proj.part_of[t]].append((fp, t))
            for s_ in g.inn.get(fp, {}):
                if proj.part_of[s_] != p.id:
                    used[proj.part_of[s_]].append((fp, s_))
            for e in files[fp].external:
                ext[e] += 1
        p.depends_on, p.used_by, p.external = dict(dep), dict(used), dict(ext)
    _keywords(parts, files)
    for p in parts:
        p.purpose = _purpose(proj, p)
    return proj


# ───────────── reading order ─────────────

def reading_order(proj: Project, bottom_up: bool = False) -> List[Part]:
    by_id = {p.id: p for p in proj.parts}
    ef = {proj.part_of[e] for e in proj.entry_files()}
    entries = [p for p in proj.parts if p.id in ef]
    if not entries:
        entries = sorted(proj.parts, key=lambda p: (-len(p.used_by), p.id))[:1]
    if bottom_up:
        seen: Set[str] = set()
        out: List[str] = []

        def dfs(pid: str) -> None:
            if pid in seen:
                return
            seen.add(pid)
            for q in sorted(by_id[pid].depends_on, key=lambda x: -len(by_id[pid].depends_on[x])):
                dfs(q)
            out.append(pid)
        for p in entries + sorted(proj.parts, key=lambda p: (-len(p.used_by), p.id)):
            dfs(p.id)
        return [by_id[i] for i in out]
    seen_ids: List[str] = []
    queue = [p.id for p in entries]
    while queue:
        pid = queue.pop(0)
        if pid in seen_ids:
            continue
        seen_ids.append(pid)
        queue += sorted(by_id[pid].depends_on, key=lambda x: -len(by_id[pid].depends_on[x]))
    rest = [p.id for p in sorted(proj.parts, key=lambda p: (-len(p.used_by), p.id)) if p.id not in seen_ids]
    return [by_id[i] for i in seen_ids + rest]
