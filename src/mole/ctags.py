"""Optional symbol engine: universal-ctags (open source, 130+ languages, C speed).

If `ctags` (the *universal* flavour) is on PATH, mole asks it for symbols of every
non-Python file in ONE batch and prefers its answer over the built-in regexes.
Python keeps using `ast` (more exact). Anything that goes wrong → silently use regexes.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List

from .model import SourceFile, Symbol

KIND = {"function": "function", "func": "function", "method": "method", "member": "method", "procedure": "function",
        "subroutine": "function", "macro": "macro", "class": "class", "struct": "struct", "interface": "interface",
        "trait": "trait", "enum": "enum", "module": "module", "namespace": "namespace", "type": "type",
        "typedef": "type", "protocol": "interface", "object": "object", "union": "struct", "impl": "impl",
        "constant": "const", "constructor": "method"}


def available() -> bool:
    exe = shutil.which("ctags") or shutil.which("universal-ctags")
    if not exe:
        return False
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5).stdout
        return "Universal Ctags" in out
    except (OSError, subprocess.SubprocessError):
        return False


def parse(output: str) -> Dict[str, List[Symbol]]:
    res: Dict[str, List[Symbol]] = {}
    for ln in output.splitlines():
        try:
            t = json.loads(ln)
        except ValueError:
            continue
        if t.get("_type") != "tag" or t.get("kind") not in KIND:
            continue
        kind = KIND[t["kind"]]
        scope = t.get("scope", "")
        parent = scope.split(".")[-1].split("::")[-1] if scope else ""
        if parent and kind == "function":
            kind = "method"
        sig = (t.get("pattern", "") or "").strip("/^$").strip() or t["name"]
        if t.get("signature") and t["name"] in sig:
            sig = f"{t['name']}{t['signature']}"
        res.setdefault(t["path"], []).append(
            Symbol(t["name"], kind, int(t.get("line", 0)), sig[:160], "", parent, int(t.get("end", 0) or 0)))
    return res


def run(root: Path, files: List[SourceFile]) -> Dict[str, List[Symbol]]:
    exe = shutil.which("ctags") or shutil.which("universal-ctags")
    targets = [f.path for f in files if f.lang != "python"]
    if not exe or not targets:
        return {}
    try:
        r = subprocess.run(
            [exe, "--output-format=json", "--fields=+neKS", "--extras=-F", "-f", "-", "-L", "-"],
            input="\n".join(targets), capture_output=True, text=True, cwd=root, timeout=600)
    except (OSError, subprocess.SubprocessError):
        return {}
    return parse(r.stdout) if r.returncode == 0 else {}


def apply(files: List[SourceFile], tags: Dict[str, List[Symbol]]) -> int:
    n = 0
    by = {f.path: f for f in files}
    for path, syms in tags.items():
        f = by.get(path)
        if f and syms:
            f.symbols = sorted(syms, key=lambda s: s.line)[:600]
            for s in f.symbols:                       # keep one-line docs from the nearby comment
                if not s.end:
                    s.end = s.line
            n += 1
    return n
