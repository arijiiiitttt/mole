"""Read the build/config files that change how imports resolve (all read-only, all optional)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Tuple

from .scanner import SKIP_DIRS


def _strip_jsonc(t: str) -> str:
    t = re.sub(r'("(?:\\.|[^"\\])*")|/\*.*?\*/|//[^\n]*', lambda m: m.group(1) or "", t, flags=re.S)
    return re.sub(r",(\s*[}\]])", r"\1", t)


class ProjectConfig:
    def __init__(self, root: Path):
        self.root = root
        self.ts_paths: List[Tuple[str, List[str], str]] = []   # (alias-prefix, [target prefixes], baseUrl)
        self.cargo: Dict[str, str] = {}                        # crate name → crate dir (relative)
        self.go_module = ""
        self.manifests: List[Tuple[str, str]] = []             # (relative path, kind)
        self._load()

    def _walk(self):
        stack = [self.root]
        while stack:
            d = stack.pop()
            try:
                for e in sorted(d.iterdir()):
                    if e.is_dir():
                        if e.name not in SKIP_DIRS and not e.name.startswith("."):
                            stack.append(e)
                    else:
                        yield e
            except OSError:
                continue

    def _load(self) -> None:
        names = {"tsconfig.json": "typescript", "jsconfig.json": "javascript", "Cargo.toml": "rust",
                 "go.mod": "go", "package.json": "node", "pyproject.toml": "python", "pom.xml": "java",
                 "build.gradle": "gradle", "CMakeLists.txt": "cmake", "Makefile": "make", "setup.py": "python",
                 "composer.json": "php", "Gemfile": "ruby", "mix.exs": "elixir", "pubspec.yaml": "dart",
                 "build.zig": "zig", "dune-project": "ocaml", "stack.yaml": "haskell"}
        count = 0
        for p in self._walk():
            count += 1
            if count > 20000:
                break
            kind = names.get(p.name)
            if not kind:
                continue
            rel = p.relative_to(self.root).as_posix()
            if rel.count("/") <= 3:
                self.manifests.append((rel, kind))
            try:
                if kind in ("typescript", "javascript"):
                    self._tsconfig(p)
                elif kind == "rust":
                    m = re.search(r'(?m)^\s*name\s*=\s*"([^"]+)"', p.read_text(errors="ignore")
                                  .split("[dependencies]")[0])
                    if m and "[package]" in p.read_text(errors="ignore"):
                        self.cargo[m.group(1).replace("-", "_")] = p.parent.relative_to(self.root).as_posix()
                elif kind == "go" and p.parent == self.root:
                    m = re.search(r"(?m)^module\s+(\S+)", p.read_text(errors="ignore"))
                    self.go_module = m.group(1) if m else ""
            except OSError:
                continue

    def _tsconfig(self, p: Path) -> None:
        try:
            cfg = json.loads(_strip_jsonc(p.read_text(errors="ignore")))
        except ValueError:
            return
        co = cfg.get("compilerOptions", {}) or {}
        base = (p.parent / co.get("baseUrl", ".")).resolve()
        try:
            base_rel = base.relative_to(self.root).as_posix()
        except ValueError:
            return
        base_rel = "" if base_rel == "." else base_rel
        for alias, targets in (co.get("paths") or {}).items():
            self.ts_paths.append((alias.rstrip("*"), [t.rstrip("*") for t in targets], base_rel))
        if co.get("baseUrl"):
            self.ts_paths.append(("", [""], base_rel))
