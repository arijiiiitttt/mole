"""The four list/detail pages: Parts, Hotspots, Architecture, Changes (ported from the old TUI)."""
from __future__ import annotations

import textwrap
from typing import Dict, List, Tuple

from .. import analysis as an
from ..core import file_role, part_file_order
from ..diffmap import Event
from .canvas import Line

PAGES = ["dash", "parts", "hot", "arch", "changes"]
PAGE_LABEL = {"dash": "Dashboard", "parts": "Parts", "hot": "Hotspots", "arch": "Architecture", "changes": "Changes"}
ROLE_GLYPH = {"entry": ("★", "ok"), "hub": ("◆", "acc"), "leaf": ("○", "dim"), "module": ("•", "base"), "isolated": ("·", "dim")}
KIND_SHORT = {"function": "func", "method": "meth", "class": "class", "struct": "struct", "interface": "iface",
              "trait": "trait", "enum": "enum", "module": "mod", "macro": "macro", "const": "const", "impl": "impl", "type": "type"}


def fit(s: str, w: int) -> str:
    return s if len(s) <= w else (s[: max(0, w - 1)] + "…" if w > 0 else "")


def lfit(s: str, w: int) -> str:
    return s if len(s) <= w else ("…" + s[-(w - 1):] if w > 1 else "")


def wrap(text: str, w: int, style: str = "base", indent: str = "") -> List[Line]:
    if not text.strip():
        return []
    return [[(indent + ln, style)] for ln in textwrap.wrap(text, max(10, w - len(indent)))]


class Pages:
    """Mixin: needs self.proj, self.page, self.cur, self.events, self.detail_mode, hot(), arch()."""

    def section(self, title: str, w: int) -> Line:
        return [(f"── {title} ", "sec"), ("─" * max(0, w - len(title) - 4), "border")]

    # ── rows ──
    def page_rows(self) -> List[Tuple[str, Line, bool]]:
        pr, v = self.proj, self.page
        out: List[Tuple[str, Line, bool]] = []
        if v == "parts":
            mx = max(p.tokens for p in pr.parts) or 1
            nw = min(26, max(len(p.name) for p in pr.parts))
            for p in pr.parts:
                filled = max(1, round(7 * p.tokens / mx)) if p.tokens else 0
                out.append((p.id, [(f"{p.id} ", "acc"), (fit(p.name, nw).ljust(nw) + " ", "title"), ("█" * filled, "barf"),
                                   ("░" * (7 - filled), "bare"), (f" {p.tokens / 1000:>5.1f}k", "dim"), (" ★" if p.entries else "  ", "ok")], True))
        elif v == "hot":
            rows, git = self.hot()
            mx = rows[0][0] if rows and rows[0][0] else 1
            for sc, p, commits, lines, cx in rows:
                filled = max(0, round(8 * sc / mx))
                out.append((p, [("█" * filled, "barf"), ("░" * (8 - filled), "bare"), (f" {commits:>3}c ", "dim"), (p, "base")], True))
        elif v == "arch":
            (lay, pcyc), fcyc = self.arch()
            for i, ids in enumerate(lay):
                out.append((f"L{i}", [(f"L{i} ", "sec"), (f"{len(ids)} part{'s' if len(ids) != 1 else ''}", "dim")], False))
                for pid in ids:
                    out.append((pid, [("  ", "base"), (f"{pid} ", "acc"), (pr.part_by_id(pid).name, "base")], True))
            out.append(("cyc", [(f"Cycles ({len(fcyc)} between files)", "sec")], False))
            for i, comp in enumerate(fcyc[:30]):
                out.append((f"cyc{i}", [("  ↺ ", "bad"), (" ⇄ ".join(comp[:3]) + (" …" if len(comp) > 3 else ""), "base")], True))
            if not fcyc:
                out.append(("none", [("  none — file graph is acyclic", "ok")], False))
        elif v == "changes":
            for i, ev in enumerate(self.events):
                out.append((f"ev{i}", [(f"{ev.when} ", "bad" if ev.error or ev.new_cycles else "ok"), (ev.headline, "base")], True))
        return out

    # ── detail cards ──
    def card(self, part, w: int) -> List[Line]:
        pr = self.proj
        L: List[Line] = [[(f"{part.id} ", "acc"), (part.name, "title")]]
        L += wrap(part.purpose, w)
        L.append([])
        L.append([(f"{len(part.files)} files · {part.lines:,} lines · ~{part.tokens:,} tokens", "dim")])
        if part.keywords:
            L.append([("keywords ", "dim")] + sum([[(f" {k} ", "chip"), (" ", "base")] for k in part.keywords[:5]], []))
        if part.entries:
            L.append([("entry     ", "dim"), (", ".join(part.entries[:3]), "ok")])
        for title, d in (("Depends on", part.depends_on), ("Used by", part.used_by)):
            L.append([])
            L.append(self.section(f"{title} ({len(d)})", w))
            if not d:
                L.append([("  none", "dim")])
            for pid, links in sorted(d.items(), key=lambda kv: -len(kv[1]))[:6]:
                L.append([("  ", "base"), (f"{pid} ", "acc"), (fit(pr.part_by_id(pid).name, w - 14), "base"), (f"  ×{len(links)}", "dim")])
        L.append([])
        L.append(self.section("Files · reading order", w))
        for fp in part_file_order(pr, part)[:12]:
            g, gs = ROLE_GLYPH[file_role(pr, fp)]
            L.append([("  ", "base"), (f"{g} ", gs), (lfit(fp, w - 12), "base"), (f"  {pr.files[fp].lines}", "dim")])
        if len(part.files) > 12:
            L.append([(f"  … +{len(part.files) - 12} more  (Enter to browse)", "dim")])
        if part.external:
            L.append([])
            L.append(self.section("External", w))
            L += wrap(", ".join(sorted(part.external, key=lambda k: -part.external[k])[:12]), w, "dim", "  ")
        return L

    def impact_card(self, path: str, w: int) -> List[Line]:
        try:
            r = an.impact(self.proj, path)
        except KeyError:
            return [[("no impact data", "dim")]]
        risk_style = {"HIGH": "bad", "MEDIUM": "warn"}.get(r["risk"], "ok")
        L: List[Line] = [[("Impact of ", "dim"), (lfit(path, w - 10), "title")],
                         [("risk ", "dim"), (r["risk"], risk_style), (f"   {len(r['dependents'])} dependents in {len(r['parts'])} parts", "dim")], []]
        by: Dict[int, List[str]] = {}
        for p, d in r["dependents"].items():
            by.setdefault(d, []).append(p)
        for d in sorted(by)[:4]:
            L.append(self.section("direct" if d == 1 else f"{d} hops", w))
            for p in sorted(by[d], key=lambda x: -self.proj.files[x].rank)[:6]:
                L.append([("  ", "base"), (lfit(p, w - 4), "base")])
            if len(by[d]) > 6:
                L.append([(f"  … +{len(by[d]) - 6}", "dim")])
        L.append([])
        L.append(self.section("Tests to run", w))
        for t in r["tests"][:8]:
            L.append([("  ", "base"), (lfit(t, w - 4), "ok")])
        if not r["tests"]:
            L.append([("  none found — this change is unguarded", "warn")])
        return L

    def hot_card(self, path: str, w: int) -> List[Line]:
        rows, git = self.hot()
        row = next((r for r in rows if r[1] == path), None)
        if row is None:
            return []
        sc, p, commits, lines, cx = row
        f = self.proj.files[p]
        L: List[Line] = [[(lfit(p, w), "title")], [(f"{self.proj.part_of[p]} ", "acc"), (self.proj.part_by_id(self.proj.part_of[p]).name, "dim")], [],
                         [("score       ", "dim"), (f"{sc:.2f}", "warn")],
                         [("commits     ", "dim"), (str(commits) if git else "n/a (not a git repo)", "base")],
                         [("churn       ", "dim"), (f"{lines} lines touched" if git else "n/a", "base")],
                         [("complexity  ", "dim"), (f"{cx:.0f}", "base")],
                         [("importance  ", "dim"), (f"×{f.rank * len(self.proj.files):.1f}", "ok")], []]
        big = sorted(((s.end - s.line + 1, s) for s in f.symbols if s.end and s.end - s.line + 1 >= 60), key=lambda t: -t[0])[:6]
        L.append(self.section("Biggest definitions", w))
        for n_, s in big:
            L.append([("  ", "base"), (fit(s.name, w - 16), "base"), (f"  {n_} lines", "dim")])
        if not big:
            L.append([("  none ≥ 60 lines", "dim")])
        L.append([])
        L += wrap("Complex code that keeps changing is where bugs live. Enter opens it; <space>ck hovers a symbol.", w, "dim")
        return L

    def event_card(self, ev: Event, w: int) -> List[Line]:
        L: List[Line] = [[(ev.when + "  ", "acc"), (ev.headline, "title")], []]
        if ev.error:
            return L + wrap(ev.error, w, "bad")
        mark = {"added": ("A", "ok"), "removed": ("D", "bad"), "modified": ("M", "warn")}
        for d in ev.files[:10]:
            m, ms = mark[d.status]
            L.append([(f"{m} ", ms), (lfit(d.path, w - 4), "base")])
            for s in d.sym_added[:3]:
                L.append([("    + ", "ok"), (fit(s, w - 8), "base")])
            for s in d.sym_removed[:3]:
                L.append([("    - ", "bad"), (fit(s, w - 8), "base")])
            for x in d.deps_added[:2]:
                L.append([("    + imports ", "ok"), (lfit(x, w - 16), "dim")])
            for x in d.deps_removed[:2]:
                L.append([("    - imports ", "bad"), (lfit(x, w - 16), "dim")])
        L.append([])
        L.append(self.section("Effect", w))
        L.append([("parts touched  ", "dim"), (", ".join(ev.parts[:3]) or "—", "base")])
        L.append([("blast radius   ", "dim"), (f"{ev.blast} files", "base")])
        L.append([("tests to run   ", "dim"), (f"{len(ev.tests)} file(s)" if ev.tests else "none found", "base")])
        for t in ev.tests[:3]:
            L.append([("               ", "base"), (lfit(t, w - 16), "dim")])
        for c in ev.new_cycles:
            L.append([("! new cycle    ", "bad"), (" ⇄ ".join(c[:3]), "base")])
        for c in ev.resolved_cycles:
            L.append([("✓ cycle fixed  ", "ok"), (" ⇄ ".join(c[:3]), "base")])
        if ev.part_count[0] != ev.part_count[1]:
            L.append([("map            ", "dim"), (f"{ev.part_count[0]} → {ev.part_count[1]} parts", "base")])
        return L

    def page_detail(self, w: int) -> List[Line]:
        rows = self.page_rows()
        i = self.cur[self.page]
        sel = rows[i] if 0 <= i < len(rows) and rows[i][2] else None
        v = self.page
        if v == "changes":
            if not sel:
                return [[("Watching for changes…", "title")], [],
                        *wrap("Edit, add or delete a source file. mole refreshes the map and shows exactly what changed: symbols, imports, blast radius, tests to run and new dependency cycles.", w, "dim")]
            return self.event_card(self.events[int(sel[0][2:])], w)
        if not sel:
            return []
        key = sel[0]
        if v == "parts":
            return self.card(self.proj.part_by_id(key), w)
        if v == "arch":
            if key.startswith("cyc"):
                comp = self.arch()[1][int(key[3:])]
                wl = an.weakest_link(self.proj, comp)
                L: List[Line] = [[(f"Dependency cycle · {len(comp)} files", "title")], []]
                L += [[("  ", "base"), (lfit(x, w - 4), "base")] for x in comp[:12]]
                if wl:
                    L += [[], [("easiest edge to cut", "dim")], [("  ", "base"), (lfit(f"{wl[0]} → {wl[1]}", w - 4), "warn")]]
                return L
            return self.card(self.proj.part_by_id(key), w)
        if v == "hot":
            return self.impact_card(key, w) if self.detail_mode == "impact" else self.hot_card(key, w)
        return []
