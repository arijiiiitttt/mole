"""Incremental analysis cache.

Stored in the user's cache dir (XDG), NOT in the project, so a project stays
byte-for-byte untouched. A file is re-analysed only when its SHA-256 changes.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Dict, Set

from . import __version__
from .model import SourceFile, Symbol


class Cache:
    def __init__(self, root: Path, enabled: bool = True, tag: str = ""):
        self.enabled = enabled
        self.ver = __version__ + tag
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "mole"
        self.path = base / (hashlib.sha1(str(root).encode()).hexdigest()[:16] + ".json")
        self.data: Dict[str, dict] = {}
        self.hits = self.misses = 0
        if enabled and self.path.exists():
            try:
                raw = json.loads(self.path.read_text())
                if raw.get("v") == self.ver:
                    self.data = raw["files"]
            except (OSError, ValueError, KeyError):
                self.data = {}

    def restore(self, f: SourceFile) -> bool:
        e = self.data.get(f.path)
        if not (self.enabled and e and e["sha"] == f.sha):
            self.misses += 1
            return False
        f.doc, f.imports, f.system, f.entry = e["doc"], e["imports"], set(e["system"]), e["entry"]
        f.typeonly = set(e.get("typeonly", []))
        f.symbols = [Symbol(*row) for row in e["symbols"]]
        self.hits += 1
        return True

    def put(self, f: SourceFile) -> None:
        self.data[f.path] = {
            "sha": f.sha, "doc": f.doc, "imports": f.imports, "system": sorted(f.system), "entry": f.entry, "typeonly": sorted(f.typeonly),
            "symbols": [[s.name, s.kind, s.line, s.sig, s.doc, s.parent, s.end] for s in f.symbols],
        }

    def save(self, keep: Set[str]) -> None:
        if not self.enabled:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            files = {k: v for k, v in self.data.items() if k in keep}
            self.path.write_text(json.dumps({"v": self.ver, "files": files}))
        except OSError:
            pass                                    # cache is best-effort
