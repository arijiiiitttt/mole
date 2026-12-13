"""Turn raw import strings into file → file edges, add cross-reference edges, rank files.

Dedicated resolvers: Python, JS/TS (+tsconfig aliases), C/C++/ObjC, Go (+go.mod), Rust (+Cargo
workspaces), Java/Kotlin, Zig.  Everything else goes through a *generic* path/suffix resolver, and
a name-based cross-reference pass (a file that uses a symbol defined in exactly one other file
depends on it) covers dynamic or unresolvable code.
"""
from __future__ import annotations

import os
import posixpath
import re
from collections import defaultdict, deque
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .analyzer import fam
from .config import ProjectConfig
from .model import SourceFile
from .scanner import LANGS

JS_EXTS = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", ".json"]
HDR = (".h", ".hpp", ".hh", ".hxx", ".cuh")
IMPL = (".c", ".cc", ".cpp", ".cxx", ".cu", ".m", ".mm")
ASSET_EXTS = (".css", ".scss", ".sass", ".less", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".woff", ".woff2", ".ttf",
              ".md", ".mdx", ".html", ".txt", ".yml", ".yaml", ".graphql", ".gql", ".wasm", ".ico", ".mp3", ".mp4", ".csv")
STRONG = {"python", "javascript", "typescript", "vue", "svelte", "c", "cpp", "objc", "cuda", "go", "rust",
          "java", "kotlin", "zig"}
STOP = set("""main init test tests setup run start stop self this that with from none true false null data name
value type types list dict args kwargs result results error errors info debug warn print format parse load save
read write open close get set add remove update delete create build default config options option handler
callback index item items node nodes name names size length count next prev call apply map filter reduce
string number object array bool boolean void util utils helper helpers common base core""".split())


def _noext(p: str) -> str:
    return os.path.splitext(p)[0]


class Resolver:
    def __init__(self, files: List[SourceFile], root_name: str = "", config: Optional[ProjectConfig] = None):
        self.root_name = root_name
        self.cfg = config
        self.by_path: Dict[str, SourceFile] = {f.path: f for f in files}
        self.paths = set(self.by_path)
        self.pymods: Dict[str, str] = {}
        self.by_base: Dict[str, List[str]] = defaultdict(list)
        self.by_stem: Dict[str, List[str]] = defaultdict(list)
        self.by_stem_l: Dict[str, List[str]] = defaultdict(list)
        self.go_dirs: Dict[str, List[str]] = defaultdict(list)
        self.exts: Dict[str, Set[str]] = defaultdict(set)
        for f in files:
            self.exts[fam(f.lang)].add(os.path.splitext(f.path)[1])
            self.by_stem[os.path.basename(_noext(f.path))].append(f.path)
            self.by_stem_l[os.path.basename(_noext(f.path)).lower()].append(f.path)
            if f.lang == "python":
                self._index_py(f)
            if fam(f.lang) in ("c", "cpp"):
                self.by_base[os.path.basename(f.path)].append(f.path)
            if f.lang == "go" and not f.path.endswith("_test.go"):
                self.go_dirs[posixpath.dirname(f.path)].append(f.path)

    # ── python ──
    def _index_py(self, f: SourceFile) -> None:
        parts = f.path.split("/")
        dir_parts = parts[:-1]
        stem = _noext(parts[-1])
        j = len(dir_parts)
        while j > 0 and "/".join(dir_parts[:j]) + "/__init__.py" in self.paths:
            j -= 1
        pkg_parts = dir_parts[j:]
        f.pkg = ".".join(pkg_parts) or ".".join(dir_parts)
        mod = pkg_parts if stem == "__init__" else pkg_parts + [stem]
        root_mod = dir_parts if stem == "__init__" else dir_parts + [stem]
        f.modname = ".".join(mod)
        keys = {".".join(mod), ".".join(root_mod)}
        if root_mod and root_mod[0] in ("src", "lib"):
            keys.add(".".join(root_mod[1:]))
        if self.root_name and "__init__.py" in self.paths:      # the project root is itself a package
            keys |= {f"{self.root_name}.{k}" if k else self.root_name for k in list(keys)}
            f.modname = f"{self.root_name}.{f.modname}" if f.modname else self.root_name
        for k in keys:
            if k:
                self.pymods.setdefault(k, f.path)

    def _py(self, f: SourceFile, name: str) -> Optional[str]:
        return self._py2(f, name)[0]

    def _py2(self, f: SourceFile, name: str) -> Tuple[Optional[str], int]:
        """(file, number of trailing segments that did NOT match a module). left >= 2 means a missing submodule."""
        if name.startswith("."):
            level = len(name) - len(name.lstrip("."))
            rest = name[level:]
            base = f.pkg.split(".") if f.pkg else []
            cut = level - 1
            base = base[: len(base) - cut] if cut <= len(base) else []
            parts = base + (rest.split(".") if rest else [])
        else:
            parts = name.split(".")
        total, left = len(parts), 0
        while parts:
            hit = self.pymods.get(".".join(parts))
            if hit:
                return hit, total - len(parts)
            parts = parts[:-1]
        return None, total

    # ── js / ts ──
    def _js_try(self, base: str) -> Optional[str]:
        base = base.strip("/")
        if base == ".":
            base = ""
        cands = ([base] if base else []) + [base + e for e in JS_EXTS if base] + \
            [posixpath.join(base, "index" + e) for e in JS_EXTS]
        if base.endswith((".js", ".mjs", ".cjs")):
            stem = _noext(base)
            cands += [stem + e for e in (".ts", ".tsx", ".jsx")]
        for c in cands:
            if c in self.paths:
                return c
        return None

    def _js(self, f: SourceFile, spec: str) -> Optional[str]:
        if spec.startswith("."):
            return self._js_try(posixpath.normpath(posixpath.join(posixpath.dirname(f.path), spec)))
        if spec.startswith("/"):
            return self._js_try(spec)
        if self.cfg:                                            # tsconfig/jsconfig `paths` + baseUrl
            for alias, targets, base in self.cfg.ts_paths:
                if alias and not spec.startswith(alias):
                    continue
                rest = spec[len(alias):] if alias else spec
                for t in targets:
                    r = self._js_try(posixpath.normpath(posixpath.join(base, t, rest)))
                    if r:
                        return r
        cands = [spec, "src/" + spec]
        if spec.startswith(("@/", "~/")):
            cands = ["src/" + spec[2:], spec[2:]]
        for c in cands:
            r = self._js_try(c)
            if r:
                return r
        return None

    # ── c / c++ ──
    def _c(self, f: SourceFile, spec: str) -> Optional[str]:
        local = posixpath.normpath(posixpath.join(posixpath.dirname(f.path), spec))
        if local in self.paths:
            return local
        if spec in self.paths:
            return spec
        tail = spec.lstrip("./")
        cands = [p for p in self.by_base.get(os.path.basename(spec), []) if p == spec or p.endswith("/" + tail)]
        if not cands:
            return None
        here = f.path.split("/")

        def closeness(p: str) -> int:
            n = 0
            for a, b in zip(here, p.split("/")):
                if a != b:
                    break
                n += 1
            return n
        return max(cands, key=closeness)

    # ── go ──
    def _go(self, spec: str) -> List[str]:
        if self.cfg and self.cfg.go_module and spec.startswith(self.cfg.go_module):
            d = spec[len(self.cfg.go_module):].strip("/")
            if d in self.go_dirs:
                return self.go_dirs[d]
        parts = spec.split("/")
        for i in range(len(parts)):
            d = "/".join(parts[i:])
            if d in self.go_dirs:
                return self.go_dirs[d]
        return []

    # ── rust ──
    def _rust_walk(self, root: str, segs: List[str]) -> Optional[str]:
        for i in range(len(segs), 0, -1):
            base = posixpath.join(root, *segs[:i])
            for c in (base + ".rs", posixpath.join(base, "mod.rs")):
                if c in self.paths:
                    return c
        for c in (posixpath.join(root, "lib.rs"), posixpath.join(root, "main.rs")):
            if c in self.paths and not segs:
                return c
        return None

    def _rust(self, f: SourceFile, spec: str) -> Optional[str]:
        d = posixpath.dirname(f.path)
        if "::" not in spec:                                    # `mod x;`
            if os.path.basename(f.path) not in ("mod.rs", "lib.rs", "main.rs"):
                d = posixpath.join(d, _noext(os.path.basename(f.path)))
            for c in (posixpath.join(d, spec + ".rs"), posixpath.join(d, spec, "mod.rs")):
                if c in self.paths:
                    return c
            return None
        segs = spec.split("::")
        if segs[0] == "crate":
            root = d
            while True:
                if posixpath.join(root, "lib.rs") in self.paths or posixpath.join(root, "main.rs") in self.paths:
                    break
                if not root:
                    return None
                root = posixpath.dirname(root)
            return self._rust_walk(root, segs[1:])
        if self.cfg and segs[0] in self.cfg.cargo:              # workspace member crate
            cdir = self.cfg.cargo[segs[0]]
            return self._rust_walk(posixpath.join(cdir, "src"), segs[1:]) or \
                self._rust_walk(posixpath.join(cdir, "src"), [])
        return None

    # ── java / kotlin ──
    def _jvm(self, spec: str) -> Optional[str]:
        parts = spec.split(".")
        for k in range(len(parts), 0, -1):
            slash = "/".join(parts[:k])
            for p in self.by_stem.get(parts[k - 1], []):
                if _noext(p).endswith(slash):
                    return p
        return None

    # ── generic (any other language) ──
    def _generic(self, f: SourceFile, spec: str) -> Optional[str]:
        s = spec.strip().strip("'\"").replace("\\", "/")
        if not s or s.startswith(("http:", "https:")):
            return None
        if ":" in s and "::" not in s:                          # scheme-like: package:app/x.dart
            s = s.split(":", 1)[1]
        s = s.replace("::", "/")
        d = posixpath.dirname(f.path)
        exts = sorted(self.exts.get(fam(f.lang), {os.path.splitext(f.path)[1]}))
        dotted = "/" not in s and "." in s and os.path.splitext(s)[1] not in exts
        if dotted:
            s = s.replace(".", "/")

        def cands(base: str):
            yield base
            for e in exts:
                yield base + e
            for e in exts:
                for stem in ("index", "mod", "__init__", "main"):
                    yield posixpath.join(base, stem + e)
        if s.startswith("./") or s.startswith("../") or "/" in s or not dotted:
            for base in (posixpath.normpath(posixpath.join(d, s)), s.lstrip("./")):
                for c in cands(base):
                    if c in self.paths:
                        return c
        key = _noext(s.lstrip("./")).lower()
        stem = os.path.basename(key)
        same = [p for p in self.by_stem_l.get(stem, []) if fam(self.by_path[p].lang) == fam(f.lang)]
        hits = [p for p in same if _noext(p).lower() == key or _noext(p).lower().endswith("/" + key)]
        if not hits and "/" in key:                             # namespaces often drop leading dirs
            parts = key.split("/")
            hits = [p for p in same if any(_noext(p).lower().endswith("/" + "/".join(parts[i:])) for i in range(1, len(parts)))]
        if len(hits) > 1:
            here = f.path.split("/")
            hits.sort(key=lambda p: -sum(1 for a, b in zip(here, p.split("/")) if a == b))
        return hits[0] if hits and (len(hits) == 1 or "/" in key) else None

    # ── driver ──
    def resolve(self, f: SourceFile) -> None:
        def add(t: Optional[str]) -> None:
            if t and t != f.path:
                f.deps[t] = f.deps.get(t, 0) + 1

        lang = fam(f.lang)
        type_targets, runtime_targets = set(), set()
        for spec in f.imports:
            hit: Optional[str] = None
            if lang == "python":
                hit, left = self._py2(f, spec)
                if not hit:
                    f.external.add(spec.lstrip(".").split(".")[0])
                    if spec.startswith(".") and spec.strip("."):
                        f.unresolved.append(spec)
                elif left >= 2:                              # the package exists but the submodule named in the import does not
                    f.unresolved.append(spec)
            elif lang in ("javascript", "typescript"):
                hit = self._js(f, spec)
                if not hit and not spec.startswith("."):
                    f.external.add("/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0])
                elif not hit and not spec.lower().endswith(ASSET_EXTS):
                    f.unresolved.append(spec)
            elif lang in ("c", "cpp"):
                hit = self._c(f, spec)
            elif lang == "go":
                targets = self._go(spec)
                for t in targets:
                    add(t)
                    runtime_targets.add(t)
                if not targets:
                    f.external.add(spec)
                continue
            elif lang == "rust":
                hit = self._rust(f, spec)
                if not hit and "::" in spec:
                    f.external.add(spec.split("::")[0])
            elif lang in ("java", "kotlin"):
                hit = self._jvm(spec)
                if not hit:
                    f.external.add(".".join(spec.split(".")[:2]))
            elif lang == "zig":
                hit = self._js_try(posixpath.normpath(posixpath.join(posixpath.dirname(f.path), spec)))
            else:
                hit = self._generic(f, spec)
                if not hit:
                    f.external.add(re.split(r"[./:\\]", spec.strip("'\"@"))[0] or spec)
            add(hit)
            if hit:
                (type_targets if spec in f.typeonly else runtime_targets).add(hit)
        f.type_deps = type_targets - runtime_targets
        for s in f.system:
            f.external.add(s)
        if lang in ("c", "cpp") and f.path.endswith(IMPL):      # x.c and x.h belong together
            stem = _noext(f.path)
            for h in HDR:
                if stem + h in self.paths:
                    add(stem + h)


_IDENT = re.compile(r"[A-Za-z_]\w{3,}")


def add_cross_references(files: List[SourceFile]) -> None:
    """Weak edges from *use*: file A mentions a symbol that exactly one other file defines."""
    owners: Dict[str, Set[str]] = defaultdict(set)
    for f in files:
        for s in f.symbols:
            if (not s.parent or len(s.name) >= 6) and len(s.name) >= 4 and s.name.lower() not in STOP and s.kind != "const":
                owners[s.name].add(f.path)
    unique = {n: next(iter(p)) for n, p in owners.items() if len(p) == 1}
    if not unique:
        return
    names = set(unique)
    df: Dict[str, int] = defaultdict(int)
    hits_by_file: Dict[str, Set[str]] = {}
    for f in files:
        h = set(_IDENT.findall(f.text)) & names
        hits_by_file[f.path] = h
        for n in h:
            df[n] += 1
    ubiq = max(30, len(files) * 0.3)
    for f in files:
        counts: Dict[str, int] = defaultdict(int)
        for n in hits_by_file[f.path]:
            tgt = unique[n]
            if tgt != f.path and df[n] <= ubiq:
                counts[tgt] += 1
        f.refs = dict(counts)
        if fam(f.lang) not in STRONG:                           # no real resolver → references ARE the dependencies
            for t, c in counts.items():
                if t not in f.deps and c >= 1:
                    f.deps[t] = c
        elif not f.deps:
            for t, c in counts.items():
                if c >= 3:
                    f.deps[t] = c


class Graph:
    def __init__(self, files: Iterable[SourceFile]):
        files = list(files)
        self.out: Dict[str, Dict[str, int]] = {}
        self.out_rt: Dict[str, Dict[str, int]] = {}          # runtime edges only (type-only imports removed)
        self.inn: Dict[str, Dict[str, int]] = defaultdict(dict)
        self.und: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for f in files:
            self.out[f.path] = dict(f.deps)
            self.out_rt[f.path] = {t: w for t, w in f.deps.items() if t not in f.type_deps}
            for t, w in f.deps.items():
                self.inn[t][f.path] = w
                self.und[f.path][t] += w
                self.und[t][f.path] += w
            for t, w in f.refs.items():                         # weak: only helps clustering
                self.und[f.path][t] += 0.3 * w
                self.und[t][f.path] += 0.3 * w
        self.rank = self._pagerank(files)
        for f in files:
            f.rank = self.rank.get(f.path, 0.0)

    def _pagerank(self, files: List[SourceFile], d: float = 0.85, iters: int = 30) -> Dict[str, float]:
        n = len(files)
        if not n:
            return {}
        r = {f.path: 1.0 / n for f in files}
        outw = {p: sum(o.values()) for p, o in self.out.items()}
        for _ in range(iters):
            dangling = sum(r[p] for p in r if not outw.get(p))
            new = {p: (1 - d) / n + d * dangling / n for p in r}
            for p, o in self.out.items():
                if outw[p]:
                    share = d * r[p] / outw[p]
                    for t, w in o.items():
                        if t in new:
                            new[t] += share * w
            delta = sum(abs(new[p] - r[p]) for p in r)
            r = new
            if delta < 1e-9:
                break
        return r

    def centrality(self, p: str) -> float:
        return self.rank.get(p, 0.0) * len(self.rank) + 0.01 * len(self.inn.get(p, {}))
