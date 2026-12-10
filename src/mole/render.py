"""Markdown / text renderers. Everything here returns strings; writing happens in the CLI."""
from __future__ import annotations

import re
from collections import Counter
from typing import Dict, List, Optional, Tuple

from .core import Project, file_role, part_file_order, reading_order
from .model import Part, SourceFile
from .scanner import estimate_tokens


def n(x: int) -> str:
    return f"{x:,}"


def slug(part: Part) -> str:
    return f"{part.id}-{part.name.replace('/', '.').replace('~', '_')}"


def lang_mix(proj: Project) -> str:
    c = Counter()
    for f in proj.files.values():
        c[f.lang] += f.lines
    tot = sum(c.values()) or 1
    return " · ".join(f"{k} {v * 100 // tot}%" for k, v in c.most_common(5) if v * 100 // tot >= 1) or "mixed"


# ───────────── stubs (signatures only) ─────────────

def stub(f: SourceFile, max_syms: int = 80) -> str:
    out = [f"# {f.path}" + (f"  — {f.doc}" if f.doc else "")]
    shown = 0
    for s in f.symbols:
        if s.name.startswith("_") and s.name != "__init__":
            continue
        if shown >= max_syms:
            out.append("    … (more symbols omitted)")
            break
        pad = "    " if s.parent else ""
        out.append(f"{pad}{s.sig}  # L{s.line}" + (f" — {s.doc}" if s.doc else ""))
        shown += 1
    if shown == 0:
        out.append("    (no top-level symbols detected)")
    return "\n".join(out)


# ───────────── part card ─────────────

def render_part(proj: Project, part: Part) -> str:
    L: List[str] = []
    L.append(f"# {part.id} · `{part.name}`\n")
    L.append(f"> {part.purpose}\n")
    if part.keywords:
        L.append(f"**Keywords:** {', '.join(part.keywords)}\n")
    L.append(f"| Files | Lines | ~Tokens | Entry points |\n|---:|---:|---:|---|")
    L.append(f"| {len(part.files)} | {n(part.lines)} | {n(part.tokens)} | "
             f"{', '.join('`%s`' % e for e in part.entries) or '—'} |\n")

    L.append("## Read in this order\n")
    for i, p in enumerate(part_file_order(proj, part), 1):
        f = proj.files[p]
        extra = f" — {f.doc}" if f.doc else ""
        L.append(f"{i}. `{p}` · {file_role(proj, p)} · {f.lines} lines{extra}")
    L.append("")

    big = sorted(((s.end - s.line + 1, p, s) for p in part.files for s in proj.files[p].symbols
                  if s.end and s.end - s.line + 1 >= 150 and s.kind in ("function", "method", "class", "struct", "impl")),
                 key=lambda t: -t[0])[:8]
    if big:
        L.append("## Big definitions (read these one at a time)\n")
        L += [f"- `{s.name}` — {n_} lines, `{p}:{s.line}-{s.end}` → `mole focus {p}:{s.name}`" for n_, p, s in big]
        L.append("")
    L.append("## Key symbols\n")
    for p in part_file_order(proj, part):
        syms = [s for s in proj.files[p].symbols if not s.name.startswith("_") or s.name == "__init__"]
        if not syms:
            continue
        L.append(f"### `{p}`")
        for s in syms[:40]:
            pad = "  " if s.parent else ""
            L.append(f"{pad}- `{s.sig}` (L{s.line})" + (f" — {s.doc}" if s.doc else ""))
        if len(syms) > 40:
            L.append(f"- … {len(syms) - 40} more")
        L.append("")

    def conn(title: str, d: Dict[str, List[Tuple[str, str]]], arrow: str) -> None:
        L.append(f"## {title}\n")
        if not d:
            L.append("_None — this part is self-contained in that direction._\n")
            return
        for pid, links in sorted(d.items(), key=lambda kv: -len(kv[1])):
            other = proj.part_by_id(pid)
            L.append(f"- **{other.id} `{other.name}`** — {len(links)} link(s)")
            for a, b in links[:6]:
                L.append(f"  - `{a}` {arrow} `{b}`")
            if len(links) > 6:
                L.append(f"  - … {len(links) - 6} more")
        L.append("")

    conn("Depends on (what this part needs)", part.depends_on, "→")
    conn("Used by (who relies on this part)", part.used_by, "←")

    L.append("## Public surface (files other parts import)\n")
    surf = sorted({a for links in part.used_by.values() for a, _ in links})
    L.append("\n".join(f"- `{p}`" for p in surf) if surf else "_Nothing outside this part imports it._")
    L.append("")
    if part.external:
        top = sorted(part.external.items(), key=lambda kv: (-kv[1], kv[0]))[:25]
        L.append("## External libraries / headers\n")
        L.append(", ".join(f"`{k}`" for k, _ in top) + "\n")
    L.append(f"_Pack the full context for this part: `mole pack {part.id}`_")
    return "\n".join(L) + "\n"


# ───────────── index ─────────────

def render_mermaid(proj: Project, limit: int = 60) -> str:
    L = ["graph LR"]
    for p in proj.parts:
        label = p.name.replace('"', "'")
        L.append(f'  {p.id}["{p.id} · {label}"]')
    edges = [(p.id, q, len(links)) for p in proj.parts for q, links in p.depends_on.items()]
    for a, b, w in sorted(edges, key=lambda e: -e[2])[:limit]:
        L.append(f"  {a} -->|{w}| {b}")
    return "\n".join(L) + "\n"


def render_index(proj: Project) -> str:
    total_tokens = sum(f.tokens for f in proj.files.values())
    total_lines = sum(f.lines for f in proj.files.values())
    L = [f"# Codebase map — `{proj.root.name}`\n",
         f"Generated by **mole**. Read-only: your source files were not modified.\n",
         f"- **{n(len(proj.files))} files · {n(total_lines)} lines · ~{n(total_tokens)} tokens**",
         f"- Languages: {lang_mix(proj)}",
         f"- **{len(proj.parts)} parts** (target ≤ {n(proj.max_tokens)} tokens each)"]
    if proj.skipped:
        why = Counter(r.split(" (")[0] for _, r in proj.skipped)
        L.append(f"- Skipped {len(proj.skipped)} file(s): " + ", ".join(f"{v} {k}" for k, v in why.most_common(4)))
    L.append(f"- Symbol engine: {proj.engine}")
    L.append("")
    if proj.config and proj.config.manifests:
        L.append("## Subprojects / build files detected\n")
        L += [f"- `{m}` ({k})" for m, k in proj.config.manifests[:12]]
        L.append("")
    entries = proj.entry_files()
    if entries:
        L.append("## Entry points — start here\n")
        L += [f"- `{e}` ({proj.part_of[e]})" for e in entries[:15]]
        L.append("")
    L.append("## Parts\n")
    L.append("| ID | Part | Files | ~Tokens | Keywords | Depends on | What it is |\n|---|---|---:|---:|---|---|---|")
    for p in proj.parts:
        deps = ", ".join(sorted(p.depends_on)) or "—"
        L.append(f"| {p.id} | `{p.name}` | {len(p.files)} | {n(p.tokens)} | {', '.join(p.keywords[:4])} | {deps} | {p.purpose[:90]} |")
    L.append("\n## Suggested reading order (top-down)\n")
    for i, p in enumerate(reading_order(proj), 1):
        L.append(f"{i}. **{p.id}** `{p.name}` — {p.purpose[:80]}")
    L.append("\n## Dependency graph\n\n```mermaid\n" + render_mermaid(proj) + "```\n")
    L.append("## Files\n\n- `parts/` — one card per part\n- `packs/` — paste-ready context packs (source + neighbour signatures)\n"
             "- `explorer.html` — interactive offline graph (open in a browser)\n- `graph.json`, `graph.mmd`, `manifest.json` — machine-readable data\n")
    return "\n".join(L)


# ───────────── context packs ─────────────

def _mini_map(proj: Project, current: str, limit: int = 40) -> str:
    rows = [f"{'→' if p.id == current else ' '} {p.id} {p.name}: {p.purpose[:60]}" for p in proj.parts[:limit]]
    if len(proj.parts) > limit:
        rows.append(f"  … {len(proj.parts) - limit} more parts")
    return "\n".join(rows)


def build_pack(proj: Project, part: Part, budget: Optional[int] = None) -> str:
    """Source for one part + signature stubs of everything it depends on.

    With a token `budget`, files are included in reading order until it is full;
    the rest degrade to signature stubs, so nothing silently disappears.
    """
    order = part_file_order(proj, part)
    neigh: List[str] = []
    for pf in part.files:
        for t in proj.graph.out.get(pf, {}):
            if t not in part.files and t not in neigh:
                neigh.append(t)
    neigh_txt: List[str] = []
    neigh_cap = int(budget * 0.25) if budget else None
    used = 0
    for t in sorted(neigh, key=lambda p: (-len(proj.graph.inn.get(p, {})), p)):
        s = stub(proj.files[t], 40)
        cost = estimate_tokens(s)
        if neigh_cap is not None and used + cost > neigh_cap:
            neigh_txt.append(f"# … {len(neigh) - len(neigh_txt)} more neighbour file(s) omitted for budget")
            break
        neigh_txt.append(f"[{proj.part_of[t]}] " + s)
        used += cost
    users = sorted({s for links in part.used_by.values() for _, s in links})

    head = [
        "=" * 72,
        f"MOLE CONTEXT PACK — {part.id} `{part.name}`  (project: {proj.root.name})",
        "=" * 72,
        "HOW TO READ THIS: section 1 shows where this part sits in the whole codebase,",
        "section 2 gives *signatures only* of code this part depends on (so names and",
        "types are known without noise), section 3 is the real, unmodified source.",
        "",
        f"## 1. WHERE THIS PART FITS",
        f"Purpose: {part.purpose}",
        f"Size: {len(part.files)} files, {n(part.lines)} lines, ~{n(part.tokens)} tokens",
        "Depends on: " + (", ".join(f"{q} ({proj.part_by_id(q).name})" for q in sorted(part.depends_on)) or "nothing internal"),
        "Used by:    " + (", ".join(f"{q} ({proj.part_by_id(q).name})" for q in sorted(part.used_by)) or "nothing internal"),
        "External:   " + (", ".join(sorted(part.external, key=lambda k: -part.external[k])[:15]) or "—"),
        "Callers (files elsewhere that import this part):",
        *(["  " + u for u in users[:20]] or ["  —"]),
        "",
        "Whole-project map:",
        _mini_map(proj, part.id),
        "",
        "## 2. NEIGHBOUR INTERFACES (signatures only)",
        *(neigh_txt or ["(no internal dependencies outside this part)"]),
        "",
        "## 3. SOURCE",
    ]
    head_txt = "\n".join(head)
    remaining = (budget - estimate_tokens(head_txt) - 300) if budget else None
    body: List[str] = []
    manifest: List[str] = []
    for p in order:
        f = proj.files[p]
        full_cost = f.tokens + 20
        if remaining is None or full_cost <= remaining:
            body.append(f">>> FILE: {p}  ({f.lines} lines)\n{f.text.rstrip()}\n<<< END FILE: {p}\n")
            manifest.append(f"FULL  {p}")
            if remaining is not None:
                remaining -= full_cost
        else:
            s = stub(f)
            body.append(f">>> STUB (omitted for budget — signatures only): {p}\n{s}\n<<< END STUB\n")
            manifest.append(f"STUB  {p}")
            if remaining is not None:
                remaining -= estimate_tokens(s)
    foot = ["## 4. WHAT'S IN THIS PACK", *manifest,
            "", "Tip: ask for another part with `mole pack <id>`; use `mole focus <file>` to zoom into one file."]
    return head_txt + "\n" + "\n".join(body) + "\n" + "\n".join(foot) + "\n"


def build_focus(proj: Project, path: str, budget: Optional[int] = None) -> str:
    f = proj.files[path]
    part = proj.part_by_id(proj.part_of[path])
    deps = sorted(proj.graph.out.get(path, {}))
    users = sorted(proj.graph.inn.get(path, {}))
    L = [
        "=" * 72, f"MOLE FOCUS — {path}", "=" * 72,
        f"Part: {part.id} `{part.name}` — {part.purpose}",
        f"Role: {file_role(proj, path)} · {f.lines} lines · {f.lang}",
        f"Imports (project): {', '.join(deps) or '—'}",
        f"Imported by:       {', '.join(users) or '—'}",
        f"External:          {', '.join(sorted(f.external)[:15]) or '—'}",
        "", "## NEIGHBOUR INTERFACES (signatures only)",
    ]
    for d in deps:
        L.append(f"[{proj.part_of[d]}] " + stub(proj.files[d], 40))
    if not deps:
        L.append("(none)")
    L += ["", "## DEPENDENTS (who calls into this file — signatures only)"]
    for u in users[:8]:
        L.append(f"[{proj.part_of[u]}] " + stub(proj.files[u], 15))
    if not users:
        L.append("(none)")
    L += ["", "## SOURCE", f">>> FILE: {path}  ({f.lines} lines)", f.text.rstrip(), f"<<< END FILE: {path}", ""]
    return "\n".join(L)


_ID = re.compile(r"[A-Za-z_]\w{2,}")


def render_outline(proj: Project, path: str) -> str:
    f = proj.files[path]
    L = [f"{path} · {f.lang} · {f.lines} lines · part {proj.part_of[path]}   (rank {f.rank * len(proj.files):.2f}x average)"]
    for s in sorted(f.symbols, key=lambda x: x.line):
        size = (s.end - s.line + 1) if s.end else 0
        pad = "    " if s.parent else ""
        flag = "  ◀ big" if size >= 150 else ""
        L.append(f"{pad}{s.line:>5}-{s.end or '?':<5} {s.kind:<9} {s.name}  ({size} lines){flag}")
    if len(L) == 1:
        L.append("  (no symbols detected)")
    return "\n".join(L)


def build_focus_range(proj: Project, path: str, spec: str, budget: Optional[int] = None) -> str:
    """Zoom into ONE symbol (or a line range) of a big file, plus the definitions it references."""
    f = proj.files[path]
    lines = f.text.splitlines()
    m = re.fullmatch(r"L?(\d+)-(\d+)", spec)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        title = f"lines {a}-{b}"
    else:
        cands = [s for s in f.symbols if s.name == spec] or [s for s in f.symbols if spec.lower() in s.name.lower()]
        if not cands:
            raise KeyError(spec)
        s = cands[0]
        a, b = s.line, max(s.end, s.line)
        title = f"{s.kind} {s.name}" + (f" (of {s.parent})" if s.parent else "")
    body = "\n".join(f"{i:>5} | {lines[i - 1]}" for i in range(max(1, a), min(len(lines), b) + 1))
    names = set(_ID.findall(body))
    near = set(proj.graph.out.get(path, {})) | {path}
    refs: List[str] = []
    idx = _all_names(proj)
    for nm in sorted(names):
        owners = idx.get(nm)
        if not owners:
            continue
        pick = path if path in owners else next((p for p in owners if p in near), owners[0] if len(owners) == 1 else None)
        if pick is None:
            continue
        s2 = next(x for x in proj.files[pick].symbols if x.name == nm and not x.parent)
        if pick == path and a <= s2.line <= b:
            continue
        refs.append(f"  {s2.sig[:110]}   [{pick}:{s2.line}]")
    part = proj.part_by_id(proj.part_of[path])
    head = ["=" * 72, f"MOLE FOCUS — {path} · {title}", "=" * 72,
            f"Part: {part.id} `{part.name}` — {part.purpose}",
            f"Imports: {', '.join(sorted(proj.graph.out.get(path, {}))[:10]) or '—'}",
            f"Imported by: {', '.join(sorted(proj.graph.inn.get(path, {}))[:10]) or '—'}", "",
            "## SOURCE", body, "", "## DEFINITIONS THIS CODE REFERENCES (signatures)"]
    head += refs[:30] or ["  (none resolved)"]
    return "\n".join(head) + "\n"


_NAMES: Dict[int, Dict[str, List[str]]] = {}


def _all_names(proj: Project) -> Dict[str, List[str]]:
    key = id(proj)
    if key not in _NAMES:
        d: Dict[str, List[str]] = {}
        for p, f in proj.files.items():
            for s in f.symbols:
                if not s.parent:
                    d.setdefault(s.name, []).append(p)
        _NAMES.clear()
        _NAMES[key] = d
    return _NAMES[key]
