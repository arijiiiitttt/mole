"""`mole` command line interface."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .core import Project, build_project, file_role, part_file_order, reading_order
from . import analysis as an
from . import diagnostics as dg
from .explorer import render_explorer
from .fix import fix_report
from .promote import promote
from .watch import Watcher
from . import tui as tui_mod
from .render import (build_focus, build_focus_range, build_pack, lang_mix, n, render_index, render_mermaid,
                     render_outline, render_part, slug)
from .search import search as run_search

BROWN, DIM, BOLD, CYAN, RESET = "\033[38;5;137m", "\033[2m", "\033[1m", "\033[36m", "\033[0m"
USE_COLOR = True


def c(code: str, s: str) -> str:
    return f"{code}{s}{RESET}" if USE_COLOR else s


def load(args) -> Project:
    root = getattr(args, "path", None) or args.root
    if not Path(root).is_dir():
        sys.exit(f"mole: not a directory: {root}")
    proj = build_project(root, args.max_tokens, args.min_tokens, args.exclude, args.max_file_kb,
                         set(args.lang) if args.lang else None, not args.no_cache,
                         args.jobs, args.engine, args.include_vendored, args.include_generated, args.history)
    if not proj.files:
        sys.exit("mole: no supported source files found here.")
    return proj


# ───────────── commands ─────────────

def cmd_map(args) -> None:
    proj = load(args)
    tot_t = sum(f.tokens for f in proj.files.values())
    tot_l = sum(f.lines for f in proj.files.values())
    print(c(BROWN + BOLD, f"mole · {proj.root}"))
    print(f"  {n(len(proj.files))} files · {n(tot_l)} lines · ~{n(tot_t)} tokens · {lang_mix(proj)}")
    print(f"  {len(proj.parts)} parts (each ≤ ~{n(proj.max_tokens)} tokens) · symbols via {proj.engine}\n")
    w = max(len(p.name) for p in proj.parts)
    print(c(DIM, f"  {'ID':<4} {'PART':<{w}}  {'FILES':>5} {'TOKENS':>8}   KEYWORDS → DEPENDS ON"))
    for p in proj.parts:
        deps = ",".join(sorted(p.depends_on)) or "-"
        mark = c(CYAN, "*") if p.entries else " "
        print(f"  {p.id:<4} {p.name:<{w}}  {len(p.files):>5} {n(p.tokens):>8} {mark} {', '.join(p.keywords[:3]):<28} → {deps}")
    entries = proj.entry_files()
    if entries:
        print("\n  " + c(BOLD, "entry points ") + c(CYAN, "*") + ": " + ", ".join(entries[:6]))
    big = sorted((f for f in proj.files.values() if f.tokens > proj.max_tokens), key=lambda f: -f.tokens)[:3]
    if big:
        print(c(DIM, "  oversized files (read by symbol): " + ", ".join(f"{f.path} ({n(f.tokens)} tok)" for f in big)))
    print(c(DIM, "\n  next: mole order · mole search <words> · mole show <part> · mole pack <part> · mole split"))


def write_outputs(proj: Project, out: Path, budget: Optional[int] = None) -> None:
    """Write the whole `.mole/` folder (only ever touches mole's own files inside `out`)."""
    (out / "parts").mkdir(parents=True, exist_ok=True)
    (out / "packs").mkdir(exist_ok=True)
    for old in list((out / "parts").glob("*.md")) + list((out / "packs").glob("*.txt")):
        old.unlink()
    (out / "INDEX.md").write_text(render_index(proj), encoding="utf-8")
    (out / "graph.mmd").write_text(render_mermaid(proj), encoding="utf-8")
    (out / "explorer.html").write_text(render_explorer(proj), encoding="utf-8")
    for p in proj.parts:
        (out / "parts" / f"{slug(p)}.md").write_text(render_part(proj, p), encoding="utf-8")
        (out / "packs" / f"{slug(p)}.txt").write_text(build_pack(proj, p, budget), encoding="utf-8")
    graph = {
        "files": {p: {"part": proj.part_of[p], "deps": f.deps, "lang": f.lang, "lines": f.lines}
                  for p, f in proj.files.items()},
        "parts": {p.id: {"name": p.name, "depends_on": sorted(p.depends_on), "used_by": sorted(p.used_by)}
                  for p in proj.parts},
    }
    (out / "graph.json").write_text(json.dumps(graph, indent=1), encoding="utf-8")
    manifest = {"version": __version__, "root": str(proj.root), "max_tokens": proj.max_tokens,
                "min_tokens": proj.min_tokens,
                "files": {p: f.sha for p, f in proj.files.items()},
                "parts": {p.id: p.files for p in proj.parts}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")


def guard_output(out: Path) -> None:
    if out.exists() and any(out.iterdir()) and not (out / "manifest.json").exists():
        sys.exit(f"mole: refusing to write into {out} (not empty and not a mole folder).")


def cmd_split(args) -> None:
    proj = load(args)
    out = Path(args.out) if args.out else proj.root / ".mole"
    guard_output(out)
    write_outputs(proj, out, args.budget)
    print(f"mole: {len(proj.files)} files → {len(proj.parts)} parts")
    print(f"      wrote {out}  (source files untouched)")
    print(f"      start with {out / 'INDEX.md'}")


def _need_part(proj: Project, key: str):
    p = proj.part(key)
    if not p:
        sys.exit(f"mole: no part matching '{key}'. Try `mole map`.")
    return p


def cmd_show(args) -> None:
    proj = load(args)
    print(render_part(proj, _need_part(proj, args.part)))


def _emit(text: str, out: Optional[str]) -> None:
    if out:
        Path(out).write_text(text, encoding="utf-8")
        print(f"mole: wrote {out} (~{n(len(text) // 4)} tokens)", file=sys.stderr)
    else:
        sys.stdout.write(text)


def cmd_pack(args) -> None:
    proj = load(args)
    _emit(build_pack(proj, _need_part(proj, args.part), args.budget), args.output)


def _resolve_file(proj: Project, key: str) -> str:
    key = key.strip().lstrip("./")
    hits = [p for p in proj.files if p == key] or [p for p in proj.files if p.endswith("/" + key) or p.endswith(key)]
    if not hits:
        sys.exit(f"mole: no file matching '{key}'.")
    if len(hits) > 1:
        sys.exit("mole: ambiguous, candidates:\n  " + "\n  ".join(hits[:10]))
    return hits[0]


def cmd_focus(args) -> None:
    proj = load(args)
    target, spec = args.file, ""
    if ":" in target and not Path(target).exists():
        target, _, spec = target.rpartition(":")
    path = _resolve_file(proj, target)
    if spec:
        try:
            _emit(build_focus_range(proj, path, spec, args.budget), args.output)
        except KeyError:
            sys.exit(f"mole: no symbol like '{spec}' in {path}. Try: mole outline {path}")
    else:
        _emit(build_focus(proj, path, args.budget), args.output)


def cmd_outline(args) -> None:
    proj = load(args)
    print(render_outline(proj, _resolve_file(proj, args.file)))


def cmd_search(args) -> None:
    proj = load(args)
    hits, parts = run_search(proj, " ".join(args.query), args.limit)
    if not hits:
        sys.exit("mole: nothing relevant. Try other words (identifiers are split on camelCase/snake_case).")
    print(c(BOLD, "best parts: ") + ", ".join(f"{pid} {proj.part_by_id(pid).name}" for _, pid in parts))
    for sc, p, syms in hits:
        print(f"  {p}  {c(DIM, proj.part_of[p] + '  ' + ', '.join(syms))}")
    print(c(DIM, "\n  zoom in: mole focus <file>[:symbol]   ·   mole outline <file>"))


def cmd_find(args) -> None:
    proj = load(args)
    term = args.term.lower()
    rows = []
    for p, f in proj.files.items():
        for s in f.symbols:
            if term in s.name.lower():
                rows.append((s.name, s.kind, f"{p}:{s.line}", proj.part_of[p]))
    if not rows:
        sys.exit(f"mole: nothing named like '{args.term}'.")
    for name, kind, loc, pid in sorted(rows)[:args.limit]:
        print(f"{c(BOLD, name):<30} {kind:<9} {loc}  {c(DIM, pid)}")
    if len(rows) > args.limit:
        print(c(DIM, f"… {len(rows) - args.limit} more (use --limit)"))


def cmd_order(args) -> None:
    proj = load(args)
    kind = "bottom-up (foundations first)" if args.bottom_up else "top-down (entry points first)"
    print(c(BOLD, f"Reading order — {kind}\n"))
    for i, p in enumerate(reading_order(proj, args.bottom_up), 1):
        print(f"{i:>2}. {c(BROWN + BOLD, p.id)} {p.name}  {c(DIM, '~' + n(p.tokens) + ' tokens')}")
        print(f"    {p.purpose[:100]}")
        for fp in part_file_order(proj, p)[:3]:
            print(c(DIM, f"      · {fp} [{file_role(proj, fp)}]"))


def check_manifest(root: Path, out: Path):
    mf = out / "manifest.json"
    if not mf.exists():
        sys.exit("mole: no manifest found. Run `mole split` first.")
    m = json.loads(mf.read_text())
    problems: List[str] = []
    for rel, sha in m["files"].items():
        fp = root / rel
        if not fp.exists():
            problems.append(f"missing  {rel}")
        elif hashlib.sha256(fp.read_bytes()).hexdigest() != sha:
            problems.append(f"changed  {rel}")
    covered = [f for fl in m["parts"].values() for f in fl]
    if len(covered) != len(set(covered)):
        problems.append("a file appears in more than one part")
    if set(covered) != set(m["files"]):
        problems.append("some files are not assigned to a part")
    return m, problems


def cmd_verify(args) -> None:
    root = Path(getattr(args, "path", None) or args.root).resolve()
    out = Path(args.out) if args.out else root / ".mole"
    m, problems = check_manifest(root, out)
    if problems:
        print("mole: map is STALE or inconsistent:")
        for p in problems[:30]:
            print("  " + p)
        print("Run `mole split` again to refresh.")
        sys.exit(1)
    print(f"mole: OK — {len(m['files'])} files match the snapshot, every file is in exactly one part.")


def cmd_promote(args) -> None:
    root = Path(getattr(args, "path", None) or args.root).resolve()
    src = Path(args.out) if args.out else root / ".mole"
    _, problems = check_manifest(root, src)
    if problems and not args.force:
        print("mole: refusing to promote — the map no longer matches the code:")
        for p in problems[:10]:
            print("  " + p)
        sys.exit("Run `mole split` again, review it, then promote.")
    target = (root / args.to).resolve() if args.to else root / "mole-map"
    try:
        log = promote(src, target, args.dry_run, args.force)
    except FileExistsError as e:
        sys.exit(f"mole: {e}")
    for ln in log:
        print("  " + ln)
    print(f"mole: {'(dry run) would promote' if args.dry_run else 'promoted'} {src.name}/ → {target}")
    if not args.dry_run:
        print("      source files untouched; replaced files are backed up under .mole/backup/")


def cmd_fix(args) -> None:
    root = Path(args.root).resolve()
    text = " ".join(args.error)
    if args.file:
        text += "\n" + Path(args.file).read_text(errors="replace")
    if args.run:
        print(c(DIM, f"$ {args.run}   (running in {root})"))
        try:
            r = subprocess.run(args.run, shell=True, capture_output=True, text=True, cwd=root, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            sys.exit(f"mole: command timed out after {args.timeout}s")
        text += "\n" + r.stdout + "\n" + r.stderr
        if r.returncode == 0:
            print("mole: command succeeded (exit 0) — nothing to fix.")
            return
    if not text.strip() and not sys.stdin.isatty():
        text = sys.stdin.read()
    if not text.strip():
        sys.exit("mole fix: give an error as text, -f FILE, --run 'CMD', or pipe it in.")
    proj = load(args)
    report, ctx = fix_report(proj, text, args.context, not args.no_git, not args.no_lint)
    print(report)
    if args.llm:
        from .render import build_focus
        print("\n" + "=" * 72 + "\nPROMPT (paste into any model — built from local analysis, nothing was sent)\n" + "=" * 72)
        print("Find the root cause of this error and propose a minimal patch. Use only the code below.\n")
        print("ERROR:\n" + text.strip()[-3000:] + "\n")
        if ctx.culprit:
            print(build_focus(proj, ctx.culprit[0], args.budget or 4000))


# ───────────── advanced analysis ─────────────

def cmd_impact(args) -> None:
    proj = load(args)
    try:
        r = an.impact(proj, args.target, args.depth)
    except KeyError:
        sys.exit(f"mole: no file or symbol named '{args.target}'.")
    deps = r["dependents"]
    print(c(BOLD, f"impact of {r['kind']} {args.target}") + f"   risk: {c(BROWN + BOLD, r['risk'])}")
    print(f"  defined in: {', '.join(r['seeds'][:5])}")
    print(f"  {len(deps)} dependent file(s) in {len(r['parts'])} part(s)\n")
    by_depth = {}
    for p, d in deps.items():
        by_depth.setdefault(d, []).append(p)
    for d in sorted(by_depth):
        label = "direct" if d == 1 else f"via {d} hops"
        files = sorted(by_depth[d], key=lambda p: -proj.files[p].rank)
        print(f"  {label}: " + ", ".join(files[:8]) + (f"  … +{len(files) - 8}" if len(files) > 8 else ""))
    if r["parts"]:
        print("\n  parts affected: " + ", ".join(f"{k} {proj.part_by_id(k).name} ({v})" for k, v in r["parts"].most_common(6)))
    print("  tests to run:   " + (", ".join(r["tests"][:10]) or c(DIM, "none found — this change is unguarded")))


def cmd_arch(args) -> None:
    proj = load(args)
    lay, pcyc = an.layers(proj)
    print(c(BOLD, "Architecture layers (top = nothing depends on it, bottom = foundations)\n"))
    for i, ids in enumerate(lay):
        print(f"  L{i}: " + ", ".join(f"{k} {proj.part_by_id(k).name}" for k in ids[:8]) + (f" … +{len(ids) - 8}" if len(ids) > 8 else ""))
    fc = an.file_cycles(proj)
    print(c(BOLD, f"\nDependency cycles: {len(fc)} between files, {len(pcyc)} between parts"))
    for comp in fc[:args.limit]:
        w = an.weakest_link(proj, comp)
        print(f"  • {len(comp)} files: " + ", ".join(comp[:5]) + (" …" if len(comp) > 5 else ""))
        if w:
            print(c(DIM, f"      easiest edge to cut: {w[0]} → {w[1]}"))
    for comp in pcyc[:5]:
        print(c(DIM, "  part cycle: " + " ⇄ ".join(comp)))
    if not fc and not pcyc:
        print("  none — the dependency graph is acyclic.")
    elif not fc:
        print(c(DIM, "  files themselves are acyclic; the part-level cycle comes from how files were grouped"))


def cmd_hotspots(args) -> None:
    proj = load(args)
    rows, git = an.hotspots(proj, args.since, args.limit)
    print(c(BOLD, "Hotspots: complex + frequently changed + important") + ("" if git else c(DIM, "   (not a git repo: complexity only)")))
    print(c(DIM, f"  {'SCORE':>6} {'COMMITS':>7} {'CHURN':>7} {'COMPLEXITY':>10}  FILE"))
    for sc, p, commits, lines, cx in rows:
        print(f"  {sc:>6.2f} {commits:>7} {lines:>7} {cx:>10.0f}  {p}  {c(DIM, proj.part_of[p])}")
    print(c(DIM, "\n  read first: mole outline <file>   ·   then mole focus <file>:<symbol>"))


def cmd_coupling(args) -> None:
    proj = load(args)
    res = an.hidden_coupling(proj, args.min_count)
    if res is None:
        sys.exit("mole: not a git repository.")
    if not res:
        print("mole: no hidden coupling found (everything that changes together is also linked by imports).")
        return
    print(c(BOLD, "Files that change together but share no import (hidden coupling)\n"))
    for cnt, conf, a, b, cross in res[:args.limit]:
        print(f"  {cnt:>3}×  {conf:>4.0%}  {a}  ↔  {b}" + (c(DIM, "   (different parts)") if cross else ""))
    print(c(DIM, "\n  tip: re-run split with --history to let this signal shape the parts."))


def cmd_dead(args) -> None:
    proj = load(args)
    rows = an.dead_candidates(proj, args.limit)
    if not rows:
        print("mole: no obviously unused definitions found.")
        return
    print(c(BOLD, "Unused-definition candidates") + c(DIM, "  (dynamic use — reflection, plugins, decorators — is invisible to static analysis)\n"))
    for size, p, s in rows:
        print(f"  {s.kind:<9} {s.name:<28} {size:>4} lines  {p}:{s.line}")


def cmd_callers(args) -> None:
    proj = load(args)
    uses = an.usages(proj, args.symbol)
    defs = [(p, s) for p, f in proj.files.items() for s in f.symbols if s.name == args.symbol]
    if not defs and not uses:
        sys.exit(f"mole: '{args.symbol}' not found.")
    for p, s in defs[:5]:
        print(c(BOLD, f"defined: {p}:{s.line}") + f"  {s.sig[:90]}")
    by_part = {}
    for p, i, ln in uses:
        by_part.setdefault(proj.part_of[p], []).append((p, i, ln))
    print(f"\n  {len(uses)} use(s) in {len(by_part)} part(s)")
    for pid, items in sorted(by_part.items(), key=lambda kv: -len(kv[1])):
        print(c(BROWN, f"\n  {pid} {proj.part_by_id(pid).name}") + f" ({len(items)})")
        for p, i, ln in items[:args.limit]:
            print(f"    {p}:{i}  {c(DIM, ln)}")


def cmd_review(args) -> None:
    proj = load(args)
    try:
        r = an.review(proj, args.ref)
    except RuntimeError as e:
        sys.exit(f"mole: {e}")
    if not r["changed"]:
        print("mole: no changed source files.")
        return
    print(c(BOLD, f"Change review vs {args.ref}") + f"   risk: {c(BROWN + BOLD, r['risk'])}")
    print(f"  changed: {len(r['changed'])} file(s) in {len(r['parts'])} part(s): " + ", ".join(f"{k} {proj.part_by_id(k).name}" for k in r["parts"]))
    for p in r["changed"][:10]:
        print(c(DIM, f"    · {p}"))
    print(f"  blast radius: {len(r['reach'])} file(s) depend on these (3 hops)")
    for reason in r["reasons"]:
        print(f"  ⚠ {reason}")
    print("  run these tests: " + (", ".join(r["tests"][:12]) or c(DIM, "none found")))


def cmd_explore(args) -> None:
    proj = load(args)
    out = Path(args.out) if args.out else proj.root / ".mole" / "explorer.html"
    if out.parent.name == ".mole":
        out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_explorer(proj), encoding="utf-8")
    print(f"mole: wrote {out}  (open it in a browser; fully offline)")


# ───────────── watch ─────────────

def build_kwargs(args) -> dict:
    return dict(max_tokens=args.max_tokens, min_tokens=args.min_tokens, exclude=args.exclude,
                max_file_kb=args.max_file_kb, langs=set(args.lang) if args.lang else None,
                use_cache=not args.no_cache, jobs=args.jobs, engine=args.engine,
                include_vendored=args.include_vendored, include_generated=args.include_generated,
                history=args.history)


def print_event(ev, proj: Optional[Project], wrote: bool = False) -> None:
    if ev.error:
        print(f"{c(DIM, ev.when)}  {c(BROWN + BOLD, 'x')} {ev.headline}")
        return
    print(f"{c(DIM, ev.when)}  {c(CYAN + BOLD, '↻')} {c(BOLD, ev.headline)}   {c(DIM, ', '.join(ev.parts[:4]))}")
    mark = {"added": "A", "removed": "D", "modified": "M"}
    for d in ev.files[:8]:
        bits = [f"+{x}" for x in d.sym_added[:3]] + [f"-{x}" for x in d.sym_removed[:3]]
        bits += [f"+imports {x}" for x in d.deps_added[:2]] + [f"-imports {x}" for x in d.deps_removed[:2]]
        delta = f"{d.lines_delta:+d} lines" if d.lines_delta else ""
        print(f"   {c(BROWN, mark[d.status])} {d.path}  {c(DIM, '  '.join(bits + [delta]).strip())}")
    if len(ev.files) > 8:
        print(c(DIM, f"   … {len(ev.files) - 8} more"))
    if ev.blast:
        print(c(DIM, f"   blast radius: {ev.blast} file(s)   tests to run: {len(ev.tests)}" + (f" (e.g. {ev.tests[0]})" if ev.tests else "")))
    for cyc in ev.new_cycles:
        print(f"   {c(BROWN + BOLD, '!')} new dependency cycle: {' ⇄ '.join(cyc[:4])}")
    for cyc in ev.resolved_cycles:
        print(f"   {c(CYAN, '✓')} cycle resolved: {' ⇄ '.join(cyc[:4])}")
    if ev.part_count[0] != ev.part_count[1]:
        print(c(DIM, f"   map: {ev.part_count[0]} → {ev.part_count[1]} parts"))
    if wrote:
        print(c(DIM, "   refreshed .mole/"))


def cmd_watch(args) -> None:
    import time
    proj = load(args)
    out = proj.root / ".mole"
    write = bool(args.write)
    if write:
        guard_output(out)
        write_outputs(proj, out)
    print(c(BROWN + BOLD, f"mole watch · {proj.root.name}") + c(DIM, f"  {proj.root.parent}"))
    print(f"  {n(len(proj.files))} files · {len(proj.parts)} parts · polling every {args.interval:g}s"
          + ("  · rewriting .mole/ on change" if write else "") + c(DIM, "   (Ctrl-C to stop)"))

    def on_event(ev, new_proj):
        wrote = False
        if write and new_proj is not None:
            try:
                write_outputs(new_proj, out)
                wrote = ev.rewrote = True
            except OSError:
                pass
        print_event(ev, new_proj, wrote)
        sys.stdout.flush()

    w = Watcher(proj.root, build_kwargs(args), on_event, proj, args.interval)
    w.start()
    try:
        while w.is_alive():
            time.sleep(0.25)
    except KeyboardInterrupt:
        w.stop()
        print(c(DIM, "\nmole: stopped."))


def cmd_tui(args) -> None:
    if not sys.stdout.isatty():
        sys.exit("mole: the TUI needs an interactive terminal.")
    try:
        import curses  # noqa: F401
    except ImportError:
        sys.exit("mole: the TUI needs the `curses` module (on Windows: pip install windows-curses).")
    import time
    t0 = time.time()
    print("mole: scanning…", end="\r", flush=True)
    proj = load(args)
    nerd = args.nerd_font or os.environ.get("MOLE_NERD_FONT") == "1"
    tui_mod.run(proj, build_kwargs(args), watch=not args.no_watch, interval=args.interval, start_view=args.view,
                since=args.since, nerd=nerd, loaded_in=time.time() - t0, theme=args.theme, session=not args.no_session)


# ───────────── doctor ─────────────

def cmd_doctor(args) -> None:
    import platform
    import shutil
    rows = []

    def add(level: str, text: str, fix: str = "") -> None:
        rows.append((level, text, fix))

    v = sys.version_info
    add("ok" if v >= (3, 9) else "bad", f"Python {platform.python_version()}  ({sys.executable})",
        "" if v >= (3, 9) else "Install Python 3.9 or newer.")
    add("ok", f"mole {__version__}  ({Path(__file__).resolve().parent})")

    me = shutil.which("mole")
    launched = Path(sys.argv[0]).resolve() if sys.argv and Path(sys.argv[0]).name.startswith("mole") else None
    if me:
        add("ok", f"`mole` is on your PATH: {me}")
        if launched and Path(me).resolve() != launched and launched.suffix != ".pyz":
            add("warn", f"a different `mole` comes first on PATH ({me}) than the one running now ({launched})",
                "Remove the old one, or run ./install.sh again and open a new terminal.")
    else:
        where = launched.parent if launched else Path.home() / ".local" / "bin"
        fix = (f'Open a NEW terminal. If it still fails, run:  export PATH="{where}:$PATH"' if os.name != "nt"
               else "Close this window and open a NEW terminal (PATH changes only apply to new windows).")
        add("warn", "`mole` is not on PATH in THIS terminal", fix)

    try:
        import curses  # noqa: F401
        add("ok", "curses is available (mole tui will work)")
    except ImportError:
        add("bad", "the `curses` module is missing (mole tui cannot start; everything else still works)",
            "Windows: pip install windows-curses     Linux: use a Python built with ncurses (python3-dev / libncursesw)")

    enc = (sys.stdout.encoding or "").lower()
    add("ok" if "utf" in enc else "warn", f"terminal encoding: {enc or 'unknown'}",
        "" if "utf" in enc else "Use a UTF-8 locale, e.g.  export LANG=en_US.UTF-8   (box characters need it)")
    term, colorterm = os.environ.get("TERM", ""), os.environ.get("COLORTERM", "")
    if os.name != "nt":
        if not term or term == "dumb":
            add("warn", f"TERM is '{term or 'unset'}': the UI needs a real terminal", "Run mole inside a normal terminal window.")
        elif "256" in term or colorterm:
            add("ok", f"colours: TERM={term}" + (f" COLORTERM={colorterm}" if colorterm else ""))
        else:
            add("warn", f"limited colours: TERM={term}", "export TERM=xterm-256color   (tokyonight palette needs 256 colours)")
    size = shutil.get_terminal_size((80, 24))
    add("ok" if size.columns >= 60 and size.lines >= 12 else "warn", f"terminal size: {size.columns}x{size.lines}",
        "" if size.columns >= 60 and size.lines >= 12 else "Enlarge the window (minimum 60x12; 120x36 is comfortable).")

    for tool, why in (("git", "blame / hotspots / review / git signs"), ("rg", "faster config search"),
                      ("ruff", "lint hints in `mole fix`"), ("ctags", "symbols for 130+ languages")):
        add("ok" if shutil.which(tool) else "info", f"{tool}: {'found' if shutil.which(tool) else 'not installed (optional)'} — {why}")

    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "mole"
    try:
        cache.mkdir(parents=True, exist_ok=True)
        add("ok", f"cache directory is writable: {cache}")
    except OSError as e:
        add("warn", f"cannot write the cache directory {cache} ({e.__class__.__name__})", "mole still works, just slower on repeat runs.")

    root = Path(getattr(args, "path", None) or args.root).resolve()
    try:
        from .scanner import snapshot
        n = len(snapshot(root))
        add("ok" if n else "warn", f"{n} source file(s) detected in {root}",
            "" if n else "Run mole inside a project folder (or use  mole -C /path/to/project ...).")
    except OSError:
        add("warn", f"cannot read {root}")

    icon = {"ok": c(CYAN, "✓"), "warn": c(BROWN + BOLD, "!"), "bad": c(BROWN + BOLD, "✗"), "info": c(DIM, "·")}
    print(c(BOLD, "mole doctor\n"))
    for level, text, fix in rows:
        print(f"  {icon[level]} {text}")
        if fix:
            print(c(DIM, f"      → {fix}"))
    bad = sum(1 for r in rows if r[0] == "bad")
    warn = sum(1 for r in rows if r[0] == "warn")
    print(f"\n  {'all good' if not bad and not warn else f'{bad} problem(s), {warn} warning(s)'}"
          + c(DIM, "   (if something is still wrong, send this output)"))
    if bad:
        sys.exit(1)


# ───────────── diagnostics / gaps / calls ─────────────

SEV_STYLE = {"error": BROWN + BOLD, "warn": BROWN, "info": CYAN, "hint": DIM}


def cmd_diagnostics(args) -> None:
    proj = load(args)
    srcs = [x for x in (args.source or "").split(",") if x] or None
    diags = dg.compute(proj, srcs)
    floor = dg.SEV_ORDER[args.min_severity]
    diags = [d for d in diags if dg.SEV_ORDER[d.sev] <= floor and (not args.path or args.path in d.path)]
    if not diags:
        print("mole: no diagnostics at this level. The structure looks healthy.")
        return
    cnt = dg.counts(diags)
    print(c(BOLD, "Diagnostics") + c(DIM, "  " + "  ".join(f"{k} {v}" for k, v in cnt.items() if v)))
    shown = 0
    for path, items in sorted(dg.by_path(diags).items(), key=lambda kv: (dg.SEV_ORDER[kv[1][0].sev], kv[0])):
        print("\n" + c(BOLD, path))
        for d in items:
            print(f"  {d.line:>5}  {c(SEV_STYLE[d.sev], dg.SEV_ICON[d.sev])} {c(DIM, d.source + ':'):<12} {d.msg}")
            shown += 1
            if shown >= args.limit:
                print(c(DIM, f"\n  … stopped at {args.limit} (use --limit)"))
                return


def cmd_todo(args) -> None:
    args.source, args.min_severity, args.path = "todo", "hint", None
    cmd_diagnostics(args)


def cmd_gaps(args) -> None:
    proj = load(args)
    rows = [d for d in dg.compute(proj, ["untested"])]
    if not an.runnable(proj.files):
        sys.exit("mole: no test files detected in this project, so every file is untested.")
    if not rows:
        print("mole: every important file is reached by at least one test.")
        return
    churn = {}
    from . import tools
    if tools.in_git(proj.root):
        churn = tools.git_churn(proj.root, args.since)
    n = len(proj.files)
    ranked = sorted(rows, key=lambda d: -(proj.files[d.path].rank * n) * (1 + 0.15 * churn.get(d.path, (0, 0))[0]))
    print(c(BOLD, "Test gaps: important code that no test reaches") + c(DIM, "  (≤3 hops from any test file)\n"))
    print(c(DIM, f"  {'IMPORTANCE':>10} {'LINES':>6} {'COMMITS':>7}  FILE"))
    for d in ranked[:args.limit]:
        f = proj.files[d.path]
        print(f"  {'×%.1f' % (f.rank * n):>10} {f.lines:>6} {churn.get(d.path, (0, 0))[0]:>7}  {d.path}  {c(DIM, proj.part_of[d.path])}")


def cmd_calls(args) -> None:
    proj = load(args)
    defs = an.find_symbol(proj, args.symbol, args.file or "")
    if not defs:
        sys.exit(f"mole: no function/class named '{args.symbol}'. Try: mole find {args.symbol}")
    path, sym = defs[0]
    if len(defs) > 1:
        print(c(DIM, f"  {len(defs)} definitions; showing {path}:{sym.line}  (use --file to choose)"))
    print(c(BOLD, f"{sym.name}") + c(DIM, f"  {sym.kind}  {path}:{sym.line}"))

    def walk_up(name: str, depth: int, seen: set, prefix: str, tsym=None, tpath: str = "") -> None:
        items = an.callers(proj, name, tsym, tpath)[:args.breadth]
        for i, (p, enc, ln) in enumerate(items):
            last = i == len(items) - 1
            label = f"{enc.name}" if enc else "(module level)"
            print(f"{prefix}{'└─' if last else '├─'} {label}  {c(DIM, f'{p}:{ln}')}")
            if enc and depth > 1 and (p, enc.line) not in seen:
                seen.add((p, enc.line))
                walk_up(enc.name, depth - 1, seen, prefix + ("   " if last else "│  "), enc, p)

    def walk_down(p: str, s, depth: int, seen: set, prefix: str) -> None:
        items = an.callees(proj, p, s)[:args.breadth]
        for i, (cp, cs) in enumerate(items):
            last = i == len(items) - 1
            print(f"{prefix}{'└─' if last else '├─'} {cs.name}  {c(DIM, f'{cp}:{cs.line}')}")
            if depth > 1 and (cp, cs.line) not in seen:
                seen.add((cp, cs.line))
                walk_down(cp, cs, depth - 1, seen, prefix + ("   " if last else "│  "))

    if not args.down:
        print(c(CYAN, "\n← called by"))
        walk_up(sym.name, args.depth, {(path, sym.line)}, "  ", sym, path)
    if not args.up:
        print(c(CYAN, "\n→ calls"))
        walk_down(path, sym, args.depth, {(path, sym.line)}, "  ")


# ───────────── argparse ─────────────

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="mole", description="mole — dig through big codebases. Splits them into coherent parts "
        "with context intact. Read-only: never modifies your code.")
    ap.add_argument("--version", action="version", version=f"mole {__version__}")
    sub = ap.add_subparsers(dest="cmd", metavar="<command>")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-C", "--root", default=".", help="project root (default: .)")
    common.add_argument("--max-tokens", type=int, default=6000, help="target size of a part (default 6000)")
    common.add_argument("--min-tokens", type=int, default=900, help="parts smaller than this get merged")
    common.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="extra ignore pattern")
    common.add_argument("--lang", action="append", help="only these languages (repeatable)")
    common.add_argument("--max-file-kb", type=int, default=1024)
    common.add_argument("--no-color", action="store_true")
    common.add_argument("--no-cache", action="store_true", help="re-analyse every file (cache lives in ~/.cache/mole)")
    common.add_argument("-j", "--jobs", type=int, default=0, help="parallel workers for analysis (default: all CPUs)")
    common.add_argument("--engine", choices=["auto", "regex", "ctags"], default="auto",
                        help="symbol engine; auto uses universal-ctags if installed")
    common.add_argument("--history", action="store_true", help="use git co-change history as extra clustering signal")
    common.add_argument("--include-vendored", action="store_true", help="also analyse vendor/, third_party/ …")
    common.add_argument("--include-generated", action="store_true", help="also analyse files marked as generated")

    def add(name, fn, help_, path=False):
        sp = sub.add_parser(name, parents=[common], help=help_, description=help_)
        if path:
            sp.add_argument("path", nargs="?", help="project root (same as -C)")
        sp.set_defaults(fn=fn)
        return sp

    add("map", cmd_map, "overview: parts, sizes, entry points", True)
    sp = add("split", cmd_split, "write the full map, part cards and context packs to .mole/", True)
    sp.add_argument("-o", "--out", help="output folder (default: <root>/.mole)")
    sp.add_argument("--budget", type=int, help="token budget per context pack (default: unlimited)")
    sp = add("show", cmd_show, "print the card for one part")
    sp.add_argument("part")
    sp = add("pack", cmd_pack, "context pack for one part (source + neighbour signatures)")
    sp.add_argument("part")
    sp.add_argument("--budget", type=int, help="max tokens; extra files degrade to signature stubs")
    sp.add_argument("-o", "--output")
    sp = add("focus", cmd_focus, "context for one file — or one symbol/line range: FILE[:symbol|:L10-80]")
    sp.add_argument("file")
    sp.add_argument("--budget", type=int)
    sp.add_argument("-o", "--output")
    sp = add("outline", cmd_outline, "symbols of one file with line ranges and sizes (for huge files)")
    sp.add_argument("file")
    sp = add("search", cmd_search, "find where something lives by keywords, e.g. `mole search session cookie`")
    sp.add_argument("query", nargs="+")
    sp.add_argument("--limit", type=int, default=8)
    sp = add("tui", cmd_tui, "full-screen terminal UI: browse parts/files, search, impact, hotspots, live changes", True)
    sp.add_argument("--no-watch", action="store_true", help="don't watch for file changes")
    sp.add_argument("--interval", type=float, default=1.0)
    sp.add_argument("--view", choices=["dash", "parts", "hot", "arch", "changes"], default="dash")
    sp.add_argument("--nerd-font", action="store_true", help="use Nerd Font icons (or set MOLE_NERD_FONT=1)")
    sp.add_argument("--theme", help="colorscheme for this run: tokyonight, tokyonight-storm, tokyonight-day, catppuccin, gruvbox, nord, dracula, rose-pine")
    sp.add_argument("--no-session", action="store_true", help="don't restore / save open buffers")
    sp.add_argument("--since", default="12 months ago", help="history window for the Hotspots view")
    sp = add("diagnostics", cmd_diagnostics, "structural diagnostics: cycles, broken imports, long/complex functions, dead code, TODOs, untested files", True)
    sp.add_argument("--min-severity", choices=["error", "warn", "info", "hint"], default="info")
    sp.add_argument("--source", help="comma list: " + ",".join(dg.SOURCES))
    sp.add_argument("--path", help="only files containing this text")
    sp.add_argument("--limit", type=int, default=200)
    sp = add("todo", cmd_todo, "list TODO / FIXME / HACK / XXX / BUG / NOTE comments", True)
    sp.add_argument("--limit", type=int, default=200)
    sp = add("gaps", cmd_gaps, "important files that no test reaches, ranked by importance × churn", True)
    sp.add_argument("--since", default="12 months ago")
    sp.add_argument("--limit", type=int, default=25)
    sp = add("calls", cmd_calls, "call hierarchy of a function/class: who calls it and what it calls")
    sp.add_argument("symbol")
    sp.add_argument("--file", help="disambiguate when several definitions share the name")
    sp.add_argument("--depth", type=int, default=2)
    sp.add_argument("--breadth", type=int, default=8)
    sp.add_argument("--up", action="store_true", help="only callers")
    sp.add_argument("--down", action="store_true", help="only callees")
    add("doctor", cmd_doctor, "diagnose installation / terminal problems (PATH, curses, colours, UTF-8…)", True)
    sp = add("watch", cmd_watch, "watch the repo; on every change refresh the map and print what changed", True)
    sp.add_argument("--interval", type=float, default=1.0, help="seconds between checks (default 1)")
    sp.add_argument("--write", action="store_true", help="also rewrite .mole/ (cards, packs, explorer) on every change")
    sp = add("impact", cmd_impact, "blast radius: who is affected if FILE or SYMBOL changes, and which tests to run")
    sp.add_argument("target")
    sp.add_argument("--depth", type=int, default=6)
    sp = add("arch", cmd_arch, "architecture layers and dependency cycles (with the easiest edge to cut)")
    sp.add_argument("--limit", type=int, default=8)
    sp = add("hotspots", cmd_hotspots, "complexity × git churn × importance: where bugs most likely live")
    sp.add_argument("--since", default="12 months ago")
    sp.add_argument("--limit", type=int, default=15)
    sp = add("coupling", cmd_coupling, "files that change together in git history but are not linked by imports")
    sp.add_argument("--min-count", type=int, default=3)
    sp.add_argument("--limit", type=int, default=20)
    sp = add("dead", cmd_dead, "definitions nothing else mentions (candidates)")
    sp.add_argument("--limit", type=int, default=40)
    sp = add("callers", cmd_callers, "every use of a symbol, grouped by part")
    sp.add_argument("symbol")
    sp.add_argument("--limit", type=int, default=6, help="uses shown per part")
    sp = add("review", cmd_review, "changed files → parts → blast radius → tests → risk (default: vs HEAD)")
    sp.add_argument("ref", nargs="?", default="HEAD")
    sp = add("explore", cmd_explore, "write an interactive offline HTML explorer of the map")
    sp.add_argument("-o", "--out")
    sp = add("find", cmd_find, "find symbols by name and see which part they live in")
    sp.add_argument("term")
    sp.add_argument("--limit", type=int, default=40)
    sp = add("order", cmd_order, "suggested reading order", True)
    sp.add_argument("--bottom-up", action="store_true", help="foundations first instead of entry points first")
    sp = add("verify", cmd_verify, "check that the map still matches the code", True)
    sp.add_argument("-o", "--out")
    sp = add("promote", cmd_promote, "after verifying, copy .mole/ into a visible folder (backed up, never clobbers)", True)
    sp.add_argument("-o", "--out", help="mole folder to promote (default: <root>/.mole)")
    sp.add_argument("--to", help="destination, relative to root (default: mole-map; '.' = project root)")
    sp.add_argument("-n", "--dry-run", action="store_true")
    sp.add_argument("--force", action="store_true", help="allow stale map / overwrite (originals still backed up)")
    sp = add("fix", cmd_fix, "locate an error in the codebase and suggest fixes (rules, no AI; never edits)")
    sp.add_argument("error", nargs="*", help="error text or traceback (or use -f / --run / a pipe)")
    sp.add_argument("-f", "--file", help="read the error from a log file")
    sp.add_argument("--run", metavar="CMD", help="run CMD in the project and diagnose its failure")
    sp.add_argument("--timeout", type=int, default=120)
    sp.add_argument("--context", type=int, default=4, help="lines of code around the failing line")
    sp.add_argument("--llm", action="store_true", help="also print a compact, paste-ready prompt (optional AI step)")
    sp.add_argument("--budget", type=int, help="token budget for the --llm prompt")
    sp.add_argument("--no-git", action="store_true")
    sp.add_argument("--no-lint", action="store_true")
    return ap


def main(argv: Optional[List[str]] = None) -> None:
    global USE_COLOR
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        print(c(BROWN + BOLD, "mole") + " — dig through big codebases without getting lost.\n")
        ap.print_help()
        return
    USE_COLOR = sys.stdout.isatty() and not args.no_color
    try:
        args.fn(args)
    except BrokenPipeError:
        pass
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
