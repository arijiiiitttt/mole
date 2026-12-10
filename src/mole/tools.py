"""Thin wrappers around proven open-source tools. Every one is optional.

git       → who last touched a failing line (blame / log)
ruff      → fast Python linting of the implicated file   (falls back to pyflakes)
ripgrep   → searching build/config files                 (falls back to pure Python)
No network, no AI. If a tool is missing we simply skip it.
"""
from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from .scanner import SKIP_DIRS

CONFIG_NAMES = ["Makefile", "makefile", "*.mk", "CMakeLists.txt", "meson.build", "build.ninja",
                "package.json", "requirements*.txt", "pyproject.toml", "setup.py", "setup.cfg",
                "Pipfile", "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "tsconfig.json"]


def _run(cmd: List[str], cwd: Optional[Path] = None, timeout: int = 15) -> str:
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def have(tool: str) -> bool:
    return shutil.which(tool) is not None


def in_git(root: Path) -> bool:
    return have("git") and _run(["git", "rev-parse", "--is-inside-work-tree"], root, 5).strip() == "true"


def git_blame(root: Path, path: str, line: int) -> Optional[str]:
    out = _run(["git", "blame", "-L", f"{line},{line}", "--porcelain", "--", path], root)
    if not out:
        return None
    info = {}
    for ln in out.splitlines()[1:]:
        if ln.startswith("\t"):
            break
        k, _, v = ln.partition(" ")
        info[k] = v
    sha = out.split()[0][:8]
    if set(sha) == {"0"}:
        return "line has uncommitted changes"
    return f"{sha} by {info.get('author', '?')} — {info.get('summary', '')}"


def git_recent(root: Path, path: str, n: int = 3) -> List[str]:
    out = _run(["git", "log", f"-n{n}", "--format=%h %an, %ar: %s", "--", path], root)
    return [ln for ln in out.splitlines() if ln.strip()]


def lint_python(root: Path, path: str) -> Tuple[str, List[str]]:
    if have("ruff"):
        out = _run(["ruff", "check", "--output-format", "concise", "--no-cache", path], root, 20)
        return "ruff", [ln for ln in out.splitlines() if ln.strip() and "Found" not in ln][:8]
    if have("pyflakes"):
        out = _run(["pyflakes", path], root, 20)
        return "pyflakes", [ln for ln in out.splitlines() if ln.strip()][:8]
    return "", []


def search_config(root: Path, needle: str, limit: int = 6) -> List[str]:
    """Find `needle` in build / dependency files (Makefile, package.json, requirements…)."""
    hits: List[str] = []
    if have("rg"):
        cmd = ["rg", "-n", "-F", "--no-heading", "--color", "never", "-m", "3"]
        for g in CONFIG_NAMES:
            cmd += ["-g", g]
        out = _run(cmd + [needle, "."], root, 15)
        return [ln.lstrip("./")[:200] for ln in out.splitlines()][:limit]
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            if any(fnmatch.fnmatch(fn, g) for g in CONFIG_NAMES):
                fp = Path(dp) / fn
                try:
                    for i, ln in enumerate(fp.read_text(errors="ignore").splitlines(), 1):
                        if needle in ln:
                            hits.append(f"{fp.relative_to(root).as_posix()}:{i}:{ln.strip()[:160]}")
                            break
                except OSError:
                    pass
            if len(hits) >= limit:
                return hits
    return hits


def git_diff_near(root: Path, path: str, line: int, window: int = 8) -> List[str]:
    """Uncommitted/staged hunks touching the failing region: the classic 'what did I just break?' hint."""
    import re
    out = _run(["git", "diff", "-U0", "HEAD", "--", path], root)
    res: List[str] = []
    keep = False
    for ln in out.splitlines():
        m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", ln)
        if m:
            start, cnt = int(m.group(1)), int(m.group(2) or 1)
            keep = start - window <= line <= start + max(cnt, 1) + window
            if keep:
                res.append(ln[:120])
        elif keep and ln[:1] in "+-" and not ln.startswith(("+++", "---")):
            res.append(ln[:140])
    return res[:14]


# ───────────── history-based signals (git) ─────────────

def git_churn(root: Path, since: str = "12 months ago") -> "dict[str, tuple[int, int]]":
    """path → (commits, lines added+deleted) over the period."""
    out = _run(["git", "log", f"--since={since}", "--numstat", "--format=@%H", "--no-renames"], root, 90)
    res: "dict[str, list[int]]" = {}
    for ln in out.splitlines():
        parts = ln.split("\t")
        if len(parts) == 3:
            a, d, p = parts
            e = res.setdefault(p, [0, 0])
            e[0] += 1
            e[1] += (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)
    return {k: (v[0], v[1]) for k, v in res.items()}


def git_cochange(root: Path, max_commits: int = 800, max_files: int = 25):
    """(per-file change counts, per-pair co-change counts) from recent history. Huge commits are ignored."""
    from collections import Counter
    out = _run(["git", "log", f"-n{max_commits}", "--name-only", "--format=@%H", "--no-renames"], root, 90)
    single: Counter = Counter()
    pairs: Counter = Counter()
    cur: List[str] = []

    def flush() -> None:
        if 0 < len(cur) <= max_files:
            for f in cur:
                single[f] += 1
            for i, a in enumerate(cur):
                for b in cur[i + 1:]:
                    pairs[(a, b) if a < b else (b, a)] += 1
    for ln in out.splitlines():
        if ln.startswith("@"):
            flush()
            cur = []
        elif ln.strip():
            cur.append(ln.strip())
    flush()
    return single, pairs


def git_changed(root: Path, ref: str = "HEAD") -> List[str]:
    names = set(_run(["git", "diff", "--name-only", ref], root).splitlines())
    names |= set(_run(["git", "ls-files", "--others", "--exclude-standard"], root).splitlines())
    return sorted(n for n in names if n.strip())


def git_branch(root: Path) -> str:
    b = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], root, 5).strip()
    if b == "HEAD":
        b = _run(["git", "rev-parse", "--short", "HEAD"], root, 5).strip()
    return b


def git_signs(root: Path, path: str, n_lines: int) -> "dict[int, str]":
    """line (1-based) → 'add' | 'mod' | 'del' for the working tree vs HEAD (gitsigns-style)."""
    import re
    status = _run(["git", "status", "--porcelain", "--", path], root, 8)
    if status.startswith("??"):
        return {i: "add" for i in range(1, n_lines + 1)}
    out = _run(["git", "diff", "-U0", "HEAD", "--", path], root, 8)
    signs: "dict[int, str]" = {}
    for ln in out.splitlines():
        m = re.match(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", ln)
        if not m:
            continue
        old_n = int(m.group(1)) if m.group(1) is not None else 1
        start, cnt = int(m.group(2)), int(m.group(3)) if m.group(3) is not None else 1
        if cnt == 0:
            signs[max(1, start)] = "del"
        else:
            for i in range(start, start + cnt):
                signs[i] = "add" if old_n == 0 else "mod"
    return signs
