"""Keyword search over the map (BM25 over path + symbol + doc terms). No AI, no index files."""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Dict, List, Tuple

from .core import Project, split_terms


def search(proj: Project, query: str, limit: int = 8) -> Tuple[List[Tuple[float, str, List[str]]], List[Tuple[float, str]]]:
    qt = list(dict.fromkeys(split_terms(query)))
    raw = [w.lower() for w in query.replace("_", " ").split() if len(w) > 2]
    if not qt:
        return [], []
    files = proj.files
    n = len(files)
    df: Dict[str, int] = defaultdict(int)
    lens: Dict[str, float] = {}
    for p, f in files.items():
        lens[p] = sum(f.terms.values()) or 1.0
        for t in qt:
            if t in f.terms:
                df[t] += 1
    avg = sum(lens.values()) / n
    k1, b = 1.4, 0.75
    scored: List[Tuple[float, str, List[str]]] = []
    for p, f in files.items():
        sc = 0.0
        for t in qt:
            tf = f.terms.get(t, 0.0)
            if tf:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                sc += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * lens[p] / avg))
        hits = [s.name for s in f.symbols if any(w in s.name.lower() for w in raw)]
        sc += 0.8 * min(len(hits), 5)
        if sc > 0:
            scored.append((sc * (1 + 2 * f.rank * n / (n + 10)), p, hits[:4]))
    scored.sort(key=lambda t: (-t[0], t[1]))
    by_part: Dict[str, float] = defaultdict(float)
    for sc, p, _ in scored[:30]:
        by_part[proj.part_of[p]] += sc
    parts = sorted(((v, k) for k, v in by_part.items()), reverse=True)
    return scored[:limit], parts[:3]
