"""Plain data containers shared by every stage of the pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set, Tuple


@dataclass
class Symbol:
    name: str
    kind: str          # function | method | class | struct | interface | enum | type | const | macro | trait
    line: int
    sig: str           # one-line signature, used for "stubs"
    doc: str = ""
    parent: str = ""
    end: int = 0       # last line of the definition (0 = unknown)


@dataclass
class SourceFile:
    path: str          # posix path relative to the project root
    lang: str
    text: str
    lines: int = 0
    tokens: int = 0    # rough estimate (chars / 4)
    sha: str = ""
    doc: str = ""      # first meaningful comment / docstring of the file
    imports: List[str] = field(default_factory=list)
    system: Set[str] = field(default_factory=set)
    symbols: List[Symbol] = field(default_factory=list)
    entry: bool = False
    pkg: str = ""      # python dotted package (for relative imports)
    modname: str = ""  # python dotted module name (for import hints)
    deps: Dict[str, int] = field(default_factory=dict)   # resolved project-internal imports
    external: Set[str] = field(default_factory=set)      # stdlib / third-party names
    refs: Dict[str, int] = field(default_factory=dict)   # weak edges: uses names defined in other files
    typeonly: Set[str] = field(default_factory=set)      # import specs that never run at import time (TYPE_CHECKING / function-level / `import type`)
    type_deps: Set[str] = field(default_factory=set)     # resolved files reached ONLY through deferred imports
    unresolved: List[str] = field(default_factory=list)  # relative imports that point at nothing in the project
    rank: float = 0.0  # PageRank importance
    terms: Dict[str, float] = field(default_factory=dict)  # weighted keywords (for search / naming)


Link = Tuple[str, str]  # (file in this part, file in other part)


@dataclass
class Part:
    id: str
    name: str
    files: List[str]
    tokens: int = 0
    lines: int = 0
    purpose: str = ""
    entries: List[str] = field(default_factory=list)
    depends_on: Dict[str, List[Link]] = field(default_factory=dict)
    used_by: Dict[str, List[Link]] = field(default_factory=dict)
    external: Dict[str, int] = field(default_factory=dict)
    keywords: List[str] = field(default_factory=list)
