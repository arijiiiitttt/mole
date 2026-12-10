"""fzf-style fuzzy matching (subsequence, boundary/consecutive bonuses, basename bonus)."""
from __future__ import annotations

from typing import Callable, List, Optional, Sequence, Tuple, TypeVar

T = TypeVar("T")
SEPS = "/_-. :"


def _score(q: str, ql: str, s: str, pos: List[int]) -> int:
    score, prev = 0, -2
    for idx, p in enumerate(pos):
        score += 16
        if p == prev + 1:
            score += 16
        if p == 0 or s[p - 1] in SEPS:
            score += 14
        elif s[p].isupper() and s[p - 1].islower():
            score += 10
        if s[p] == q[idx]:
            score += 2
        prev = p
    score -= (pos[-1] - pos[0] + 1 - len(ql)) * 3
    if pos[0] >= s.rfind("/") + 1:                       # matched inside the basename
        score += 24
    return score - len(s) // 8


def fuzzy(q: str, s: str) -> Optional[Tuple[int, List[int]]]:
    """Best subsequence match of q in s: tries several start points, keeps the highest score."""
    if not q:
        return 0, []
    ql, sl = q.lower(), s.lower()
    best: Optional[Tuple[int, List[int]]] = None
    start, tried = sl.find(ql[0]), 0
    while start >= 0 and tried < 12:
        pos, i = [start], start + 1
        ok = True
        for ch in ql[1:]:
            j = sl.find(ch, i)
            if j < 0:
                ok = False
                break
            pos.append(j)
            i = j + 1
        if not ok:
            break                                         # later starts can't match either
        sc = _score(q, ql, s, pos)
        if best is None or sc > best[0]:
            best = (sc, pos)
        start, tried = sl.find(ql[0], start + 1), tried + 1
    return best


def rank(items: Sequence[T], query: str, text: Callable[[T], str], limit: int = 200) -> List[Tuple[int, T, List[int]]]:
    toks = query.split()
    out: List[Tuple[int, T, List[int]]] = []
    for it in items:
        s = text(it)
        total, allpos, ok = 0, [], True
        for t in toks:
            m = fuzzy(t, s)
            if m is None:
                ok = False
                break
            total += m[0]
            allpos += m[1]
        if ok:
            out.append((total, it, sorted(set(allpos))))
    out.sort(key=lambda r: -r[0])
    return out[:limit]
