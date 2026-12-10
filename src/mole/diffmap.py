"""What changed between two versions of the map? Used by `mole watch` and the TUI."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from . import analysis as an
from .core import Project

Snap = Dict[str, Tuple[int, int]]


@dataclass
class Change:
    added: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    modified: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.added or self.removed or self.modified)

    @property
    def total(self) -> int:
        return len(self.added) + len(self.removed) + len(self.modified)


def diff_snapshots(old: Snap, new: Snap) -> Change:
    return Change(
        added=sorted(set(new) - set(old)),
        removed=sorted(set(old) - set(new)),
        modified=sorted(p for p in set(old) & set(new) if old[p] != new[p]),
    )


@dataclass
class FileDelta:
    path: str
    status: str                       # added | removed | modified
    sym_added: List[str] = field(default_factory=list)
    sym_removed: List[str] = field(default_factory=list)
    deps_added: List[str] = field(default_factory=list)
    deps_removed: List[str] = field(default_factory=list)
    lines_delta: int = 0


@dataclass
class Event:
    when: str
    files: List[FileDelta] = field(default_factory=list)
    parts: List[str] = field(default_factory=list)          # "p03 lib" labels in the NEW map
    blast: int = 0
    tests: List[str] = field(default_factory=list)
    new_cycles: List[List[str]] = field(default_factory=list)
    resolved_cycles: List[List[str]] = field(default_factory=list)
    part_count: Tuple[int, int] = (0, 0)
    error: str = ""
    rewrote: bool = False

    @property
    def headline(self) -> str:
        if self.error:
            return f"rebuild failed: {self.error[:60]}"
        n = len(self.files)
        return f"{n} file{'s' if n != 1 else ''} changed · {len(self.parts)} part{'s' if len(self.parts) != 1 else ''} · blast {self.blast}"


def _syms(proj: Project, path: str) -> Set[str]:
    return {f"{s.kind} {s.name}" if not s.parent else f"{s.kind} {s.parent}.{s.name}" for s in proj.files[path].symbols} \
        if path in proj.files else set()


def _cycles(proj: Project) -> Set[frozenset]:
    return {frozenset(c) for c in an.file_cycles(proj)}


def diff_projects(old: Optional[Project], new: Project, ch: Change) -> Event:
    ev = Event(when=time.strftime("%H:%M:%S"), part_count=(len(old.parts) if old else 0, len(new.parts)))
    for status, paths in (("added", ch.added), ("modified", ch.modified), ("removed", ch.removed)):
        for p in paths:
            d = FileDelta(p, status)
            before = _syms(old, p) if old else set()
            after = _syms(new, p)
            d.sym_added = sorted(after - before)
            d.sym_removed = sorted(before - after)
            od = set(old.files[p].deps) if old and p in old.files else set()
            nd = set(new.files[p].deps) if p in new.files else set()
            d.deps_added, d.deps_removed = sorted(nd - od), sorted(od - nd)
            d.lines_delta = (new.files[p].lines if p in new.files else 0) - (old.files[p].lines if old and p in old.files else 0)
            ev.files.append(d)
    live = [p for p in ch.added + ch.modified if p in new.files]
    ev.parts = sorted({f"{new.part_of[p]} {new.part_by_id(new.part_of[p]).name}" for p in live})
    if live:
        reach = an.reverse_reach(new, live, 3)
        blast = {p for p in reach if p not in live}
        ev.blast = len(blast)
        ev.tests = sorted(set(an.runnable(blast)) | an._related_tests(new, live))[:12]
    if old is not None:
        oc, nc = _cycles(old), _cycles(new)
        ev.new_cycles = [sorted(c) for c in nc - oc]
        ev.resolved_cycles = [sorted(c) for c in oc - nc]
    return ev
