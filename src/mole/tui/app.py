"""`mole tui` — a LazyVim-flavoured terminal UI: bufferline, statusline, which-key, telescope, explorer.

Everything is driven through `App.handle(key)` and `App.draw(canvas)`, so the exact same code runs in a
real terminal (CursesCanvas) and headless (GridCanvas) for tests and screenshots.
"""
from __future__ import annotations

import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .. import analysis as an
from .. import diagnostics as dg
from .. import tools
from ..core import Project, file_role, part_file_order
from .. import userconfig
from ..diffmap import Event
from ..render import build_pack
from .buffer import Buffer
from .canvas import Canvas, Line, cells, clip_cells, seg_len
from .fuzzy import fuzzy
from .highlight import highlight
from .pages import PAGE_LABEL, PAGES, KIND_SHORT, Pages, fit, lfit, wrap
from .picker import Item, Picker, grep_live
from . import theme as T
from .theme import C, LOGO_GRADIENT, S

# ───────────────────────── keymap ─────────────────────────
# (sequence, label, action).  ' ' is the <space> leader.  Single keys live in the handlers.
KEYS: List[Tuple[str, str, str]] = [
    ("  ", "Find files", "find_files"), (" /", "Grep text", "grep"), (" :", "Command palette", "commands"),
    (" ff", "Files", "find_files"), (" fs", "Symbols", "symbols"), (" fp", "Parts", "parts_picker"),
    (" fr", "Recent files", "recent"), (" fb", "Buffers", "buffers"), (" fg", "Grep text", "grep"),
    (" fh", "Hotspot files", "hot_picker"),
    (" ss", "Symbols", "symbols"), (" sg", "Grep text", "grep"), (" sw", "Word under cursor", "grep_word"),
    (" sk", "Keymaps & commands", "commands"),
    (" cd", "Go to definition", "goto_def"), (" cr", "References", "goto_refs"), (" ci", "Impact (blast radius)", "impact"),
    (" co", "Toggle outline", "toggle_outline"), (" cp", "Write context pack", "pack"), (" ck", "Hover info", "hover"),
    (" gp", "Parts", "page_parts"), (" gh", "Hotspots", "page_hot"), (" ga", "Architecture", "page_arch"),
    (" gc", "Changes", "page_changes"), (" gd", "Dashboard", "page_dash"),
    (" bd", "Close buffer", "close_buf"), (" bo", "Close other buffers", "close_others"), (" bb", "Switch buffer", "buffers"),
    (" bn", "Next buffer", "next_tab"), (" bp", "Previous buffer", "prev_tab"),
    (" e", "Explorer", "toggle_tree"),
    (" uC", "Colorscheme", "themes"), (" uw", "Toggle live watching", "toggle_watch"), (" ur", "Refresh map now", "refresh"),
    (" un", "Dismiss notifications", "dismiss"), (" ul", "Toggle line numbers", "toggle_nu"),
    (" qq", "Quit", "quit"),
    ("gg", "Go to top", "top"), ("gd", "Go to definition", "goto_def"), ("gr", "References", "goto_refs"),
    ("zz", "Center cursor line", "center"), ("zt", "Cursor line to top", "zt"), ("zb", "Cursor line to bottom", "zb"),
    ("]]", "Next definition", "next_def"), ("[[", "Previous definition", "prev_def"),
    ("]d", "Next diagnostic", "next_diag"), ("[d", "Previous diagnostic", "prev_diag"),
    ("]c", "Next git hunk", "next_hunk"), ("[c", "Previous git hunk", "prev_hunk"),
    (" xx", "Diagnostics (project)", "diagnostics"), (" xX", "Diagnostics (this file)", "diagnostics_file"),
    (" xt", "Todo comments", "todos"), (" xc", "Dependency cycles", "diag_cycles"), (" xd", "Dead-code candidates", "diag_dead"),
    (" xg", "Test gaps", "diag_gaps"), (" cl", "Line diagnostics", "line_diag"), (" cc", "Call hierarchy", "call_hierarchy"),
]
GROUPS = {" f": "+find", " s": "+search", " c": "+code", " g": "+graph", " b": "+buffer", " u": "+ui", " q": "+quit", " x": "+diagnostics",
          "g": "+goto", "z": "+view", "]": "+next", "[": "+prev"}
PREFIXES = {s[:i] for s, _, _ in KEYS for i in range(1, len(s))}
EX_HELP = [(":q", "quit"), (":e <file>", "open best fuzzy match"), (":<n>", "go to line n"), (":grep <text>", "live grep"),
           (":sym <name>", "symbols"), (":bd", "close buffer"), (":b <n>", "go to tab n"), (":impact [file]", "blast radius"),
           (":parts :hot :arch :changes :dash", "pages"), (":watch :nowatch :refresh", "live updates"), (":noh", "clear search highlight")]

MENU = [("f", "Find file", "<space><space>", "find_files"), ("g", "Grep text", "<space>/", "grep"),
        ("s", "Symbols", "<space>ss", "symbols"), ("p", "Parts", "<space>gp", "page_parts"),
        ("h", "Hotspots", "<space>gh", "page_hot"), ("a", "Architecture", "<space>ga", "page_arch"),
        ("c", "Changes", "<space>gc", "page_changes"), ("x", "Diagnostics", "<space>xx", "diagnostics"), ("e", "Explorer", "<space>e", "toggle_tree"),
        ("r", "Recent files", "<space>fr", "recent"), (":", "Command palette", "<space>:", "commands"),
        ("q", "Quit", "<space>qq", "quit")]
MENU_ICON = {"x": "", "f": "󰈞", "g": "󰺮", "s": "", "p": "", "h": "󰈸", "a": "󰙅", "c": "󰑓", "e": "󰙅", "r": "󰋚", ":": "", "q": "󰗼"}
_FONT = {"M": ["#   #", "## ##", "# # #", "#   #", "#   #"], "O": [" ### ", "#   #", "#   #", "#   #", " ### "],
         "L": ["#    ", "#    ", "#    ", "#    ", "#####"], "E": ["#####", "#    ", "#### ", "#    ", "#####"]}
LOGO = []
for _r in range(5):
    _row = "  ".join("".join("██" if c == "#" else "  " for c in _FONT[ch][_r]) for ch in "MOLE")
    LOGO += [_row, _row]                      # 2x2 "pixels"
THEME_SAMPLE = '''"""Colours preview: move with j/k, Enter to keep, Esc to cancel."""
import os
from dataclasses import dataclass

MAX_RETRIES = 3          # TODO: make this configurable


@dataclass
class Session(Base):
    name: str = "mole"

    def fetch(self, key: str, default=None) -> int:
        if key not in self.cache:       # cache miss → compute
            return self.load(key) or 0x2A
        return len(key) + 1.5e3
'''
DIAG_STYLE = {"error": "bad", "warn": "warn", "info": "blue", "hint": "dim"}
PAGE_ICON = {"dash": "◈", "parts": "▦", "hot": "▲", "arch": "≡", "changes": "↻"}
LEVEL_COLOR = {"info": C["blue"], "ok": C["green"], "warn": C["orange"], "error": C["red"]}


def show_seq(seq: str) -> str:
    return seq.replace(" ", "<space>")


@dataclass
class Notif:
    title: str
    msg: str
    level: str
    until: float


class App(Pages):
    def __init__(self, proj: Project, watcher=None, since: str = "12 months ago", nerd: bool = False, loaded_in: float = 0.0):
        self.proj, self.watcher, self.since, self.nerd, self.loaded_in = proj, watcher, since, nerd, loaded_in
        self.page = "dash"
        self.tab = 0                                  # 0 = page tab, i >= 1 → bufs[i-1]
        self.bufs: List[Buffer] = []
        self.cur: Dict[str, int] = {p: 0 for p in PAGES}
        self.top: Dict[str, int] = {p: 0 for p in PAGES}
        self.dscroll = 0
        self.detail_mode = "card"
        self.focus = "main"                           # main | tree | outline
        self.tree_open = self.outline_open = False
        self.tree_cur = self.tree_top = 0
        self.expanded: set = set()
        self.tree_ver = 0
        self._tree_cache: Tuple = ()
        self.show_nu = True
        self.pending = ""
        self.mode_cmd: Optional[str] = None           # ':' or '/'
        self.cmd_text = ""
        self.picker: Optional[Picker] = None
        self.float: Optional[Tuple[str, List[Line], str]] = None   # (title, lines, anchor)
        self.notifs: List[Notif] = []
        self.msg = ""
        self.events: List[Event] = []
        self.jumps: List[Tuple[str, int, int]] = []
        self.recent: List[str] = []
        self.hits: List[Tuple[int, int, int, int, str, object]] = []
        self.watching = True
        self.updated = time.strftime("%H:%M:%S")
        self.git_ok = tools.in_git(proj.root)
        self.branch = tools.git_branch(proj.root) if self.git_ok else ""
        self.quit = False
        self.dirty = True
        self.H = self.W = 0
        self.lock = threading.Lock()
        self.inbox: List[Tuple[Event, Optional[Project]]] = []
        self._cache: Dict[str, object] = {}
        self._hlc: Dict[str, Tuple[str, List[Line]]] = {}
        self._cursor_xy = (0, 0)
        self.theme_dirty = False
        saved = userconfig.load().get("theme")
        if saved and saved != T.CURRENT:
            T.apply(saved)
        self._diag: Optional[Tuple[List, Dict]] = None
        self._diag_busy = False
        self.list_h = 20
        self.detail_h = 20

    # ───────────────────────── data ─────────────────────────
    @property
    def cb(self) -> Optional[Buffer]:
        return self.bufs[self.tab - 1] if 1 <= self.tab <= len(self.bufs) else None

    def hot(self):
        if "hot" not in self._cache:
            self._cache["hot"] = an.hotspots(self.proj, self.since, limit=80)
        return self._cache["hot"]

    def arch(self):
        if "arch" not in self._cache:
            self._cache["arch"] = (an.layers(self.proj), an.file_cycles(self.proj))
        return self._cache["arch"]

    def hl_for(self, path: str) -> List[Line]:
        f = self.proj.files[path]
        hit = self._hlc.get(path)
        if hit and hit[0] == f.sha:
            return hit[1]
        lines = [ln.expandtabs(4) for ln in f.text.splitlines()] or [""]
        segs = highlight(lines, f.lang, f.symbols) if len(lines) <= 12000 else [[(ln, "base")] for ln in lines]
        if len(self._hlc) > 40:
            self._hlc.pop(next(iter(self._hlc)))
        self._hlc[path] = (f.sha, segs)
        return segs

    def notify(self, msg: str, level: str = "info", title: str = "mole", ttl: float = 5.0) -> None:
        self.notifs.append(Notif(title, msg, level, time.time() + ttl))
        self.notifs = self.notifs[-5:]
        self.dirty = True

    def say(self, msg: str) -> None:
        self.msg = msg
        self.dirty = True

    # ───────────────────────── buffers / navigation ─────────────────────────
    def push_jump(self) -> None:
        b = self.cb
        if b:
            self.jumps.append((b.path, b.line, b.col))
            self.jumps = self.jumps[-50:]

    def open_buffer(self, path: str, line: int = 1, col: int = 0, jump: bool = True) -> Buffer:
        if jump:
            self.push_jump()
        buf = next((b for b in self.bufs if b.path == path), None)
        if buf is None:
            buf = Buffer(self.proj.files[path])
            if self.git_ok:
                buf.signs = tools.git_signs(self.proj.root, path, len(buf.lines))
            self.bufs.append(buf)
        self.tab = self.bufs.index(buf) + 1
        buf.changed = False
        buf.goto(line - 1, col)
        self.focus = "main"
        self.reveal(path)
        if path in self.recent:
            self.recent.remove(path)
        self.recent.insert(0, path)
        return buf

    def close_buf(self, idx: Optional[int] = None) -> None:
        i = (self.tab - 1) if idx is None else idx
        if not 0 <= i < len(self.bufs):
            return
        self.bufs.pop(i)
        self.tab = min(self.tab if self.tab <= i else self.tab - 1, len(self.bufs)) if self.bufs else 0
        self.tab = max(0, self.tab)

    def reveal(self, path: str) -> None:
        parts = path.split("/")
        for i in range(1, len(parts)):
            self.expanded.add("/".join(parts[:i]))
        self.tree_ver += 1
        rows = self.tree_rows()
        for i, r in enumerate(rows):
            if r[2] == path:
                self.tree_cur = i
                break

    def sym_defs(self, name: str) -> List[Tuple[str, "object"]]:
        defs = [(p, s) for p, f in self.proj.files.items() for s in f.symbols if s.name == name]
        here = self.cb.path if self.cb else ""
        near = set(self.proj.graph.out.get(here, {})) | {here}
        defs.sort(key=lambda d: (d[0] not in near, bool(d[1].parent), d[0], d[1].line))
        return defs

    # ───────────────────────── tree ─────────────────────────
    def tree_rows(self) -> List[Tuple[int, str, str, bool]]:
        key = (id(self.proj), self.tree_ver)
        if self._tree_cache and self._tree_cache[0] == key:
            return self._tree_cache[1]
        root: Dict = {"d": {}, "f": []}
        for p in sorted(self.proj.files):
            node = root
            parts = p.split("/")
            for name in parts[:-1]:
                node = node["d"].setdefault(name, {"d": {}, "f": []})
            node["f"].append((parts[-1], p))
        out: List[Tuple[int, str, str, bool]] = []

        def walk(node: Dict, depth: int, prefix: str) -> None:
            for name in sorted(node["d"]):
                sub, label = node["d"][name], name
                while not sub["f"] and len(sub["d"]) == 1:        # compact a/b/c chains like neo-tree
                    (n2, s2), = sub["d"].items()
                    label, sub = label + "/" + n2, s2
                full = f"{prefix}/{label}" if prefix else label
                out.append((depth, label, full, True))
                if full in self.expanded:
                    walk(sub, depth + 1, full)
            for fname, fp in sorted(node["f"]):
                out.append((depth, fname, fp, False))
        walk(root, 0, "")
        self._tree_cache = (key, out)
        return out

    # ───────────────────────── pickers ─────────────────────────
    def file_items(self, part_id: Optional[str] = None) -> List[Item]:
        paths = self.proj.part_by_id(part_id).files if part_id else list(self.proj.files)
        paths = sorted(paths, key=lambda p: (-self.proj.files[p].rank, p))
        return [Item(p, p, p, 0, "file", self.proj.files[p].doc) for p in paths]

    def open_picker(self, kind: str, query: str = "", part_id: Optional[str] = None, items: Optional[List[Item]] = None,
                    title: Optional[str] = None) -> None:
        pr = self.proj
        if kind == "files":
            pk = Picker("files", title or (f"Files · {part_id}" if part_id else "Find Files"), self.file_items(part_id), query=query)
        elif kind == "grep":
            pk = Picker("grep", "Live Grep", live=grep_live(pr), query=query)
        elif kind == "symbols":
            its = [Item(f"{s.name}  {KIND_SHORT.get(s.kind, s.kind)}  {p}:{s.line}", f"{s.name}  {KIND_SHORT.get(s.kind, s.kind)}  {p}:{s.line}", p, s.line, "sym", s.sig, s)
                   for p, f in pr.files.items() for s in f.symbols][:30000]
            pk = Picker("symbols", "Symbols", its, query=query)
        elif kind == "parts":
            its = [Item(f"{p.id} {p.name}", f"{p.id} {p.name} {' '.join(p.keywords)}", "", 0, "part", p.purpose, p.id) for p in pr.parts]
            pk = Picker("parts", "Parts", its, query=query)
        elif kind == "recent":
            pk = Picker("files", "Recent Files", [Item(p, p, p, 0, "file") for p in self.recent if p in pr.files] or self.file_items()[:50], query=query)
        elif kind == "buffers":
            pk = Picker("buffers", "Buffers", [Item(b.path, b.path, b.path, b.line + 1, "file") for b in self.bufs], query=query)
        elif kind == "hot":
            rows, _ = self.hot()
            pk = Picker("files", "Hotspot Files", [Item(r[1], r[1], r[1], 0, "file") for r in rows], query=query)
        elif kind == "themes":
            names = list(T.PALETTES)
            pk = Picker("themes", "Colorscheme", [Item(n + ("  (current)" if n == T.CURRENT else ""), n, "", 0, "theme", "", n) for n in names])
            pk.original = T.CURRENT
            pk.sel = max(0, names.index(T.CURRENT)) if T.CURRENT in names else 0
        elif kind == "commands":
            its = [Item(f"{lbl}", f"{lbl} {show_seq(seq)}", "", 0, "cmd", show_seq(seq), ("act", act)) for seq, lbl, act in KEYS]
            its += [Item(f"{cmd}", f"{cmd} {txt}", "", 0, "cmd", txt, ("ex", cmd.split()[0])) for cmd, txt in EX_HELP]
            pk = Picker("commands", "Commands", its, query=query)
        else:
            pk = Picker(kind, title or kind.title(), items or [], query=query)
        self.picker = pk
        self.pending = ""

    def picker_accept(self) -> None:
        pk = self.picker
        it = pk.current() if pk else None
        self.picker = None
        if not it:
            return
        if it.kind == "part":
            self.page, self.tab = "parts", 0
            self.cur["parts"] = next((i for i, p in enumerate(self.proj.parts) if p.id == it.payload), 0)
            self.open_picker("files", part_id=it.payload)
        elif it.kind == "theme":
            self.set_theme(it.payload)
            self.notify(f"Colorscheme: {it.payload}", "ok", "theme")
        elif it.kind == "cmd":
            kind, arg = it.payload
            self.run_action(arg) if kind == "act" else self.run_ex(arg.lstrip(":"))
        elif it.path in self.proj.files:
            self.open_buffer(it.path, it.line or 1)

    def preview(self, it: Item, w: int, h: int) -> List[Tuple[Line, bool]]:
        if it.kind == "part":
            return [(ln, False) for ln in self.card(self.proj.part_by_id(it.payload), w)][:h]
        if it.kind == "theme":
            sample = highlight(THEME_SAMPLE.splitlines(), "python", [])
            return [([(f"{i + 1:>3} ", "lnr")] + sg, False) for i, sg in enumerate(sample)]
        if it.kind == "cmd":
            return [([(it.detail, "fdim")], False)]
        if it.path not in self.proj.files:
            return []
        segs = self.hl_for(it.path)
        center = (it.line - 1) if it.line else None
        start = max(0, center - h // 3) if center is not None else 0
        out = []
        for i in range(start, min(len(segs), start + h)):
            out.append(([(f"{i + 1:>4} ", "lnr")] + segs[i], center == i))
        return out

    # ───────────────────────── actions ─────────────────────────
    def run_action(self, name: str) -> None:
        fn = getattr(self, "act_" + name, None)
        if fn:
            fn()

    def act_find_files(self): self.open_picker("files")
    def act_grep(self): self.open_picker("grep")
    def act_symbols(self): self.open_picker("symbols")
    def act_parts_picker(self): self.open_picker("parts")
    def act_recent(self): self.open_picker("recent")
    def act_buffers(self): self.open_picker("buffers")
    def act_hot_picker(self): self.open_picker("hot")
    def act_commands(self): self.open_picker("commands")

    def act_grep_word(self):
        b = self.cb
        self.open_picker("grep", query=b.word_at() if b else "")

    def rank_defs(self) -> Tuple[str, List[Tuple[str, "object"]]]:
        """Definitions for the word under the cursor, filtered by how it is being used (receiver-aware)."""
        b = self.cb
        w, recv = b.word_context()
        defs = [d for d in self.sym_defs(w) if not (d[0] == b.path and d[1].line == b.line + 1)] if w else []
        if recv in ("self", "this", "cls"):
            pref = [d for d in defs if d[0] == b.path and d[1].parent] or [d for d in defs if d[1].parent]
        elif recv:
            pref = [d for d in defs if d[1].parent]
        else:
            pref = [d for d in defs if not d[1].parent]
        return w, (pref or defs)

    def act_goto_def(self):
        b = self.cb
        if not b:
            return self.notify("Open a file first (gd works inside a buffer)", "warn")
        w, defs = self.rank_defs()
        if not w or not defs:
            return self.notify(f"No definition found for '{w}'", "warn", "goto definition")
        if len(defs) == 1:
            p, s = defs[0]
            return self.open_buffer(p, s.line)
        self.open_picker("defs", items=[Item(f"{s.name}  {KIND_SHORT.get(s.kind, s.kind)}  {p}:{s.line}", f"{s.name}  {p}", p, s.line, "sym", s.sig) for p, s in defs],
                         title=f"Definitions · {w}")

    def act_goto_refs(self):
        b = self.cb
        w = b.word_at() if b else ""
        if not w:
            return self.notify("Put the cursor on a symbol first", "warn")
        uses = an.usages(self.proj, w)
        if not uses:
            return self.notify(f"No references found for '{w}'", "warn", "references")
        self.open_picker("refs", items=[Item(f"{p}:{i}", f"{p} {t}", p, i, "grep", t) for p, i, t in uses[:300]], title=f"References · {w} ({len(uses)})")

    def act_hover(self):
        b = self.cb
        if not b:
            return self.notify("Open a file first", "warn", "hover")
        w, defs = self.rank_defs()
        if not defs:
            defs = self.sym_defs(w) if w else []
        if not defs:
            return self.notify(f"No information for '{w}'", "warn", "hover")
        p, s = defs[0]
        uses = an.usages(self.proj, w, 200)
        L: List[Line] = [[(f"{s.kind} ", "fdim"), (s.name, "fblue")], [(s.sig[:70], "float")]]
        if s.doc:
            L += [[(ln[0][0], "fdim")] for ln in wrap(s.doc, 56)[:3]]
        L.append([(f"{p}:{s.line}" + (f"-{s.end}" if s.end else ""), "fgreen")])
        L.append([(f"{len(uses)} reference(s) in {len({u[0] for u in uses})} file(s)", "fdim")])
        self.float = ("Hover", L, "cursor")

    def act_impact(self):
        path = self.cb.path if self.cb else self.selected_file()
        if not path:
            return self.notify("Select a file first", "warn")
        self.float = (f"Impact · {posixpath.basename(path)}", self.impact_card(path, 64), "center")

    def act_toggle_outline(self):
        self.outline_open = not self.outline_open
        if not self.outline_open and self.focus == "outline":
            self.focus = "main"

    def act_pack(self):
        path = self.cb.path if self.cb else self.selected_file()
        part = self.proj.part_by_id(self.proj.part_of[path]) if path else self.proj.part_by_id(self.proj.parts[self.cur["parts"]].id)
        text = build_pack(self.proj, part, 12000)
        out = Path(tempfile.gettempdir()) / f"mole-{part.id}.txt"
        out.write_text(text, encoding="utf-8")
        copied = ""
        for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]):
            if shutil.which(cmd[0]):
                try:
                    subprocess.run(cmd, input=text, text=True, timeout=5, check=True)
                    copied = " · copied to clipboard"
                    break
                except (OSError, subprocess.SubprocessError):
                    continue
        self.notify(f"{part.id} {part.name}\n{out}{copied}\n~{len(text) // 4:,} tokens", "ok", "context pack")

    def _page(self, name: str):
        self.page, self.tab, self.focus = name, 0, "main"
        self.detail_mode = "card"
        self.dscroll = 0
        if name == "changes":
            self.events_seen = len(self.events)

    def act_page_parts(self): self._page("parts")
    def act_page_hot(self): self._page("hot")
    def act_page_arch(self): self._page("arch")
    def act_page_changes(self): self._page("changes")
    def act_page_dash(self): self._page("dash")
    def act_close_buf(self): self.close_buf()
    def act_close_others(self):
        b = self.cb
        self.bufs = [b] if b else []
        self.tab = 1 if b else 0

    def act_next_tab(self): self.tab = (self.tab + 1) % (len(self.bufs) + 1)
    def act_prev_tab(self): self.tab = (self.tab - 1) % (len(self.bufs) + 1)

    def act_toggle_tree(self):
        self.tree_open = not self.tree_open
        self.focus = "tree" if self.tree_open else "main"
        if self.tree_open and self.cb:
            self.reveal(self.cb.path)

    def act_toggle_watch(self):
        self.watching = not self.watching
        if self.watcher:
            self.watcher.paused = not self.watching
        self.notify("Live watching " + ("resumed" if self.watching else "paused"), "info", "watch")

    def act_refresh(self):
        if self.watcher:
            self.watcher.refresh_now()
            self.notify("Refreshing the map…", "info", "watch", 2)
        else:
            self.notify("Watching is disabled (--no-watch)", "warn")

    def act_dismiss(self): self.notifs.clear()
    def act_toggle_nu(self): self.show_nu = not self.show_nu
    def act_quit(self): self.quit = True

    def act_top(self):
        if self.focus == "tree":
            self.tree_cur = 0
        elif self.cb:
            self.push_jump()
            self.cb.goto(0)
        else:
            self.move_page(-10 ** 6)

    def act_center(self):
        b = self.cb
        if b:
            b.top = max(0, b.line - (self.H - 5) // 2)

    def act_zt(self):
        if self.cb:
            self.cb.top = self.cb.line

    def act_zb(self):
        if self.cb:
            self.cb.top = max(0, self.cb.line - (self.H - 6))

    def act_next_def(self):
        if self.cb:
            self.cb.next_def(1)

    def act_prev_def(self):
        if self.cb:
            self.cb.next_def(-1)

    def selected_file(self) -> str:
        rows = self.page_rows()
        i = self.cur[self.page]
        if self.tab == 0 and self.page == "hot" and 0 <= i < len(rows):
            return rows[i][0]
        if self.focus == "tree":
            rows = self.tree_rows()
            if 0 <= self.tree_cur < len(rows) and not rows[self.tree_cur][3]:
                return rows[self.tree_cur][2]
        return ""

    def jump_back(self) -> None:
        while self.jumps:
            p, ln, col = self.jumps.pop()
            if p in self.proj.files:
                self.open_buffer(p, ln + 1, col, jump=False)
                return

    # ───────────────────────── themes / sessions ─────────────────────────
    def set_theme(self, name: str, persist: bool = True) -> bool:
        if not T.apply(name):
            return False
        self.theme_dirty = True
        self.dirty = True
        if persist:
            cfg = userconfig.load()
            cfg["theme"] = name
            userconfig.save(cfg)
        return True

    def act_themes(self):
        self.open_picker("themes")

    def save_session(self) -> None:
        data = {"buffers": [{"path": b.path, "line": b.line, "col": b.col} for b in self.bufs], "tab": self.tab,
                "tree_open": self.tree_open, "outline_open": self.outline_open, "expanded": sorted(self.expanded)[:200],
                "page": self.page, "recent": self.recent[:20]}
        userconfig.save_session(self.proj.root, data)

    def restore_session(self) -> int:
        data = userconfig.load_session(self.proj.root)
        n = 0
        for b in data.get("buffers", []):
            if b.get("path") in self.proj.files:
                self.open_buffer(b["path"], b.get("line", 0) + 1, b.get("col", 0), jump=False)
                n += 1
        if n:
            self.tab = max(0, min(int(data.get("tab", n)), len(self.bufs)))
        self.tree_open = bool(data.get("tree_open")) and bool(n)
        self.outline_open = bool(data.get("outline_open")) and bool(n)
        self.expanded |= {p for p in data.get("expanded", []) if isinstance(p, str)}
        self.tree_ver += 1
        self.recent = [p for p in data.get("recent", []) if p in self.proj.files] or self.recent
        if data.get("page") in PAGES:
            self.page = data["page"]
        self.focus = "main"
        return n

    # ───────────────────────── diagnostics ─────────────────────────
    def diags(self) -> Tuple[List, Dict]:
        """(all diagnostics, by path). Computed in a background thread; empty until ready."""
        if self._diag is None and not self._diag_busy:
            self._diag_busy = True
            proj = self.proj

            def work() -> None:
                try:
                    d = dg.compute(proj)
                except Exception:
                    d = []
                with self.lock:
                    if proj is self.proj:
                        self._diag = (d, dg.by_path(d))
                    self._diag_busy = False
                    self.dirty = True
            threading.Thread(target=work, daemon=True).start()
        return self._diag or ([], {})

    def diags_now(self) -> Tuple[List, Dict]:
        if self._diag is None:
            d = dg.compute(self.proj)
            self._diag = (d, dg.by_path(d))
        return self._diag

    def diag_items(self, source: Optional[str] = None, path: Optional[str] = None) -> List[Item]:
        d, _ = self.diags_now()
        return [Item(f"{dg.SEV_ICON[x.sev]} {x.path}:{x.line}  {x.msg}", f"{x.path} {x.msg} {x.source}", x.path, x.line, "diag", x.msg, x.sev)
                for x in d if (not source or x.source == source) and (not path or x.path == path)]

    def _diag_picker(self, title: str, **kw) -> None:
        items = self.diag_items(**kw)
        if not items:
            return self.notify("Nothing to report. The structure looks healthy here.", "ok", title)
        self.open_picker("diag", items=items, title=f"{title} ({len(items)})")

    def act_diagnostics(self): self._diag_picker("Diagnostics")
    def act_diagnostics_file(self):
        if not self.cb:
            return self.notify("Open a file first", "warn")
        self._diag_picker("File diagnostics", path=self.cb.path)
    def act_todos(self): self._diag_picker("Todo comments", source="todo")
    def act_diag_cycles(self): self._diag_picker("Dependency cycles", source="cycle")
    def act_diag_dead(self): self._diag_picker("Dead-code candidates", source="dead")
    def act_diag_gaps(self): self._diag_picker("Test gaps", source="untested")

    def _jump_diag(self, d: int) -> None:
        b = self.cb
        if not b:
            return
        items = self.diags()[1].get(b.path, [])
        lines = sorted({x.line for x in items})
        if not lines:
            return self.notify("No diagnostics in this file", "info", "diagnostics")
        cur = b.line + 1
        tgt = next((x for x in lines if x > cur), lines[0]) if d > 0 else next((x for x in reversed(lines) if x < cur), lines[-1])
        self.push_jump()
        b.goto(tgt - 1)
        top = min(items, key=lambda x: (dg.SEV_ORDER[x.sev], x.line)) if False else next(x for x in items if x.line == tgt)
        self.say(f"{dg.SEV_ICON[top.sev]} {top.source}: {top.msg}")

    def act_next_diag(self): self._jump_diag(1)
    def act_prev_diag(self): self._jump_diag(-1)

    def act_line_diag(self):
        b = self.cb
        if not b:
            return
        here = [x for x in self.diags()[1].get(b.path, []) if x.line == b.line + 1]
        if not here:
            return self.notify("No diagnostics on this line", "info", "diagnostics")
        sty = {"error": "fred", "warn": "forange", "info": "fblue", "hint": "fdim"}
        L = [[(f"{dg.SEV_ICON[x.sev]} ", sty[x.sev]), (f"{x.source}: ", "fdim"), (x.msg, "float")] for x in here]
        self.float = (f"Line {b.line + 1}", L, "cursor")

    def _jump_hunk(self, d: int) -> None:
        b = self.cb
        if not b or not b.signs:
            return self.notify("No git changes in this file", "info", "git")
        starts = sorted(l for l in b.signs if (l - 1) not in b.signs)
        cur = b.line + 1
        tgt = next((x for x in starts if x > cur), starts[0]) if d > 0 else next((x for x in reversed(starts) if x < cur), starts[-1])
        self.push_jump()
        b.goto(tgt - 1)

    def act_next_hunk(self): self._jump_hunk(1)
    def act_prev_hunk(self): self._jump_hunk(-1)

    def act_call_hierarchy(self):
        b = self.cb
        if not b:
            return self.notify("Open a file first", "warn", "call hierarchy")
        w, defs = self.rank_defs()
        target = next(((p, s) for p, s in defs if s.kind in ("function", "method", "class", "struct", "macro")), None)
        if target is None:
            s = an.symbol_at(self.proj, b.path, b.line + 1)
            target = (b.path, s) if s else None
        if target is None:
            return self.notify("Put the cursor on a function or class", "warn", "call hierarchy")
        path, sym = target
        items: List[Item] = []
        for p, enc, ln in an.callers(self.proj, sym.name, sym, path):
            items.append(Item(f"← {enc.name if enc else '(module)'}  {p}:{ln}", f"{p} {enc.name if enc else ''}", p, ln, "grep",
                              "calls " + sym.name))
        for cp, cs in an.callees(self.proj, path, sym):
            items.append(Item(f"→ {cs.name}  {cp}:{cs.line}", f"{cp} {cs.name}", cp, cs.line, "sym", cs.sig))
        if not items:
            return self.notify(f"No callers or callees found for {sym.name}", "info", "call hierarchy")
        self.open_picker("calls", items=items, title=f"Call hierarchy · {sym.name}  (← callers · → calls)")

    # ───────────────────────── ex commands ─────────────────────────
    def run_ex(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        cmd, _, arg = text.partition(" ")
        arg = arg.strip()
        if text.isdigit() and self.cb:
            self.push_jump()
            return self.cb.goto(int(text) - 1)
        if cmd in ("q", "quit", "qa", "qall", "q!", "x", "wq"):
            self.quit = True
        elif cmd in ("bd", "bdelete"):
            self.close_buf()
        elif cmd in ("e", "edit", "find"):
            hits = sorted(((fuzzy(arg, p) or (-1, []))[0], p) for p in self.proj.files if fuzzy(arg, p))
            if hits and arg:
                self.open_buffer(hits[-1][1])
            else:
                self.open_picker("files", query=arg)
        elif cmd == "b" and arg.isdigit():
            self.tab = max(0, min(len(self.bufs), int(arg)))
        elif cmd == "grep":
            self.open_picker("grep", query=arg)
        elif cmd in ("sym", "symbols"):
            self.open_picker("symbols", query=arg)
        elif cmd == "files":
            self.open_picker("files", query=arg)
        elif cmd == "impact":
            path = arg or (self.cb.path if self.cb else "")
            if path:
                try:
                    self.float = (f"Impact · {path}", self.impact_card(path, 64), "center")
                except Exception:
                    self.notify(f"No file or symbol '{path}'", "error")
        elif cmd in ("parts", "hot", "arch", "changes", "dash"):
            self._page(cmd)
        elif cmd in ("colorscheme", "colo", "theme"):
            if arg and self.set_theme(arg):
                self.notify(f"Colorscheme: {arg}", "ok", "theme")
            elif arg:
                self.notify(f"Unknown colorscheme '{arg}'. Options: " + ", ".join(T.PALETTES), "error", "colorscheme")
            else:
                self.open_picker("themes")
        elif cmd == "watch":
            self.watching = True
            if self.watcher:
                self.watcher.paused = False
        elif cmd == "nowatch":
            self.watching = False
            if self.watcher:
                self.watcher.paused = True
        elif cmd == "refresh":
            self.act_refresh()
        elif cmd == "noh" and self.cb:
            self.cb.set_pattern("")
        elif cmd in ("help", "h"):
            self.open_picker("commands")
        else:
            self.notify(f"Not an editor command: {text}", "error", "E492")

    # ───────────────────────── input ─────────────────────────
    def move_page(self, d: int) -> None:
        rows = self.page_rows()
        sel = [i for i, r in enumerate(rows) if r[2]]
        if not sel:
            return
        cur = self.cur[self.page]
        pos = sel.index(cur) if cur in sel else 0
        self.cur[self.page] = sel[max(0, min(len(sel) - 1, pos + d))]
        self.detail_mode = "card"

    def move_vertical(self, d: int) -> None:
        if self.focus == "tree":
            self.tree_cur = max(0, min(len(self.tree_rows()) - 1, self.tree_cur + d))
        elif self.focus == "outline" and self.cb:
            self.outline_cur = max(0, min(len(self.cb.symbols) - 1, getattr(self, "outline_cur", 0) + d))
        elif self.cb:
            self.cb.move(dy=d)
        else:
            self.move_page(d)

    def handle(self, k: int) -> None:
        import curses
        self.dirty = True
        if self.float is not None:
            self.float = None
            return
        if self.picker is not None:
            return self.picker_key(k)
        if self.mode_cmd is not None:
            return self.cmdline_key(k)
        if self.pending:
            return self.pending_key(k)
        if k == ord(" "):
            self.pending = " "
            return
        if k in (ord("g"), ord("z"), ord("]"), ord("[")):
            self.pending = chr(k)
            return
        if k in (ord(":"),):
            self.mode_cmd, self.cmd_text = ":", ""
            return
        if k == ord("/") and (self.cb and self.focus == "main"):
            self.mode_cmd, self.cmd_text = "/", ""
            return
        if k == ord("/"):
            return self.act_grep()
        if k == 16:                                    # Ctrl-p
            return self.act_find_files()
        if k == 15:                                    # Ctrl-o
            return self.jump_back()
        if k == ord("H") and self.focus == "main":
            return self.act_prev_tab()
        if k == ord("L") and self.focus == "main":
            return self.act_next_tab()
        if k == 9:                                     # Tab cycles focus between visible panes
            panes = ["tree"] * self.tree_open + ["main"] + ["outline"] * (self.outline_open and bool(self.cb))
            self.focus = panes[(panes.index(self.focus) + 1) % len(panes)] if self.focus in panes else "main"
            return
        if self.focus == "tree":
            return self.tree_key(k)
        if self.focus == "outline":
            return self.outline_key(k)
        if self.tab == 0 and self.page == "dash":
            ch = chr(k) if 32 <= k < 127 else ""
            for key, _, _, act in MENU:
                if ch == key:
                    return self.run_action(act)
            if k == 27:
                return
            if k == ord("q"):
                self.quit = True
            return
        if self.cb:
            return self.buffer_key(k)
        return self.page_key(k)

    def pending_key(self, k: int) -> None:
        if k == 27 or k == 3:
            self.pending = ""
            return
        ch = chr(k) if 32 <= k < 127 else ""
        seq = self.pending + ch
        hit = next((a for s, _, a in KEYS if s == seq), None)
        if hit:
            self.pending = ""
            self.run_action(hit)
        elif seq in PREFIXES:
            self.pending = seq
        else:
            self.pending = ""
            self.say(f"No mapping for {show_seq(seq)}")

    def cmdline_key(self, k: int) -> None:
        import curses
        if k in (27, 3):
            self.mode_cmd = None
        elif k in (10, 13, curses.KEY_ENTER):
            kind, text = self.mode_cmd, self.cmd_text
            self.mode_cmd = None
            if kind == ":":
                self.run_ex(text)
            elif self.cb and self.cb.set_pattern(text):
                self.push_jump()
                if not self.cb.find(1):
                    self.notify(f"Pattern not found: {text}", "warn", "search")
        elif k in (127, 8, curses.KEY_BACKSPACE):
            if self.cmd_text:
                self.cmd_text = self.cmd_text[:-1]
            else:
                self.mode_cmd = None
        elif k == 21:
            self.cmd_text = ""
        elif 32 <= k < 127:
            self.cmd_text += chr(k)

    def picker_key(self, k: int) -> None:
        import curses
        pk = self.picker
        if k in (27, 3):
            if pk.kind == "themes" and getattr(pk, "original", None):
                self.set_theme(pk.original, persist=False)
            self.picker = None
        elif k in (10, 13, curses.KEY_ENTER):
            self.picker_accept()
        elif k in (curses.KEY_DOWN, 14):
            pk.move(1)
        elif k in (curses.KEY_UP, 16):
            pk.move(-1)
        elif k == curses.KEY_NPAGE:
            pk.move(10)
        elif k == curses.KEY_PPAGE:
            pk.move(-10)
        elif k in (127, 8, curses.KEY_BACKSPACE):
            pk.query = pk.query[:-1]
            pk.refresh()
        elif k == 21:
            pk.query = ""
            pk.refresh()
        elif k == 23:
            pk.query = pk.query.rstrip().rsplit(" ", 1)[0] if " " in pk.query.rstrip() else ""
            pk.refresh()
        elif 32 <= k < 127:
            pk.query += chr(k)
            pk.refresh()
        if self.picker is pk and pk.kind == "themes":
            cur = pk.current()
            if cur and cur.payload != T.CURRENT:
                self.set_theme(cur.payload, persist=False)

    def page_key(self, k: int) -> None:
        import curses
        if k in (curses.KEY_DOWN, ord("j")):
            self.move_page(1)
        elif k in (curses.KEY_UP, ord("k")):
            self.move_page(-1)
        elif k == 4 or k == curses.KEY_NPAGE:
            self.move_page(self.list_h // 2)
        elif k == 21 or k == curses.KEY_PPAGE:
            self.move_page(-(self.list_h // 2))
        elif k in (ord("G"), curses.KEY_END):
            self.move_page(10 ** 6)
        elif k == curses.KEY_HOME:
            self.move_page(-10 ** 6)
        elif k in (10, 13, curses.KEY_ENTER, ord("l"), curses.KEY_RIGHT):
            self.open_page_item()
        elif k == ord("i") and self.page == "hot":
            self.detail_mode = "card" if self.detail_mode == "impact" else "impact"
        elif k == ord("J"):
            self.dscroll += max(1, self.detail_h // 2)
        elif k == ord("K"):
            self.dscroll = max(0, self.dscroll - max(1, self.detail_h // 2))
        elif k == ord("q"):
            self.quit = True
        elif k == 27:
            self._page("dash")

    def open_page_item(self) -> None:
        rows = self.page_rows()
        i = self.cur[self.page]
        if not (0 <= i < len(rows)) or not rows[i][2]:
            return
        key = rows[i][0]
        if self.page == "parts" or (self.page == "arch" and not key.startswith("cyc")):
            self.open_picker("files", part_id=key)
        elif self.page == "hot":
            self.open_buffer(key)
        elif self.page == "arch":
            comp = self.arch()[1][int(key[3:])]
            self.open_buffer(comp[0])
        elif self.page == "changes":
            ev = self.events[int(key[2:])]
            tgt = next((d.path for d in ev.files if d.path in self.proj.files), None)
            if tgt:
                self.open_buffer(tgt)

    def tree_key(self, k: int) -> None:
        import curses
        rows = self.tree_rows()
        if not rows:
            return
        self.tree_cur = max(0, min(len(rows) - 1, self.tree_cur))
        depth, name, full, is_dir = rows[self.tree_cur]
        if k in (curses.KEY_DOWN, ord("j")):
            self.tree_cur = min(len(rows) - 1, self.tree_cur + 1)
        elif k in (curses.KEY_UP, ord("k")):
            self.tree_cur = max(0, self.tree_cur - 1)
        elif k in (ord("G"), curses.KEY_END):
            self.tree_cur = len(rows) - 1
        elif k in (10, 13, curses.KEY_ENTER, ord("l"), curses.KEY_RIGHT, ord(" ")) and k != ord(" "):
            if is_dir:
                self.expanded.symmetric_difference_update({full})
                self.tree_ver += 1
            else:
                self.open_buffer(full)
        elif k in (ord("h"), curses.KEY_LEFT):
            if is_dir and full in self.expanded:
                self.expanded.discard(full)
                self.tree_ver += 1
            else:
                for i in range(self.tree_cur - 1, -1, -1):
                    if rows[i][0] < depth:
                        self.tree_cur = i
                        break
        elif k in (27, ord("q")):
            self.focus = "main"

    def outline_key(self, k: int) -> None:
        import curses
        b = self.cb
        if not b:
            self.focus = "main"
            return
        oc = getattr(self, "outline_cur", 0)
        if k in (curses.KEY_DOWN, ord("j")):
            self.outline_cur = min(len(b.symbols) - 1, oc + 1)
        elif k in (curses.KEY_UP, ord("k")):
            self.outline_cur = max(0, oc - 1)
        elif k in (10, 13, curses.KEY_ENTER, ord("l")) and b.symbols:
            self.push_jump()
            b.goto(b.symbols[min(oc, len(b.symbols) - 1)].line - 1)
            self.focus = "main"
        elif k in (27, ord("q")):
            self.focus = "main"

    def buffer_key(self, k: int) -> None:
        import curses
        b = self.cb
        page = max(1, self.H - 6)
        if k in (curses.KEY_DOWN, ord("j")):
            b.move(dy=1)
        elif k in (curses.KEY_UP, ord("k")):
            b.move(dy=-1)
        elif k in (curses.KEY_LEFT, ord("h")):
            b.move(dx=-1)
        elif k in (curses.KEY_RIGHT, ord("l")):
            b.move(dx=1)
        elif k == ord("w"):
            b.next_word()
        elif k == ord("b"):
            b.prev_word()
        elif k == ord("0") or k == curses.KEY_HOME:
            b.col = 0
        elif k == ord("$") or k == curses.KEY_END:
            b.col = max(0, len(b.lines[b.line]) - 1)
        elif k == ord("G"):
            self.push_jump()
            b.goto(len(b.lines) - 1)
        elif k == 4:
            b.move(dy=page // 2)
            b.top += page // 2
        elif k == 21:
            b.move(dy=-(page // 2))
            b.top = max(0, b.top - page // 2)
        elif k in (6, curses.KEY_NPAGE):
            b.move(dy=page)
            b.top += page
        elif k in (2, curses.KEY_PPAGE):
            b.move(dy=-page)
            b.top = max(0, b.top - page)
        elif k == ord("}"):
            b.paragraph(1)
        elif k == ord("{"):
            b.paragraph(-1)
        elif k == ord("n"):
            if not b.find(1):
                self.say("Pattern not found")
        elif k == ord("N"):
            if not b.find(-1):
                self.say("Pattern not found")
        elif k == ord("*"):
            w = b.word_at()
            if w:
                b.set_pattern(r"\b" + re.escape(w) + r"\b")
                b.find(1)
        elif k == ord("K"):
            self.act_hover()
        elif k == ord("q"):
            self.close_buf()
        elif k == 27:
            b.set_pattern("")

    # ───────────────────────── mouse ─────────────────────────
    def mouse(self, y: int, x: int, bstate: int) -> None:
        import curses
        self.dirty = True
        up = getattr(curses, "BUTTON4_PRESSED", 0x10000)
        down = getattr(curses, "BUTTON5_PRESSED", 0x200000)
        click = getattr(curses, "BUTTON1_CLICKED", 4) | getattr(curses, "BUTTON1_PRESSED", 2)
        if bstate & (up | down):
            d = -3 if bstate & up else 3
            if self.picker:
                self.picker.move(d)
            elif self.cb and self.focus == "main":
                self.cb.top = max(0, min(max(0, len(self.cb.lines) - 3), self.cb.top + d))
                self.cb.line = max(self.cb.top, min(self.cb.line, self.cb.top + self.H - 6))
            elif self.focus == "tree":
                self.tree_cur = max(0, min(len(self.tree_rows()) - 1, self.tree_cur + d))
            elif self.tab == 0:
                self.move_page(d)
            return
        if not bstate & click:
            return
        for y0, y1, x0, x1, act, arg in reversed(self.hits):
            if y0 <= y < y1 and x0 <= x < x1:
                if self.picker and not act.startswith("pick"):
                    continue
                self.on_hit(act, arg, y, x)
                return

    def on_hit(self, act: str, arg, y: int, x: int) -> None:
        if act == "tab":
            self.tab, self.focus = arg, "main"
        elif act == "page_row":
            self.cur[self.page] = arg
            self.focus = "main"
        elif act == "tree_row":
            self.tree_cur, self.focus = arg, "tree"
            depth, name, full, is_dir = self.tree_rows()[arg]
            if is_dir:
                self.expanded.symmetric_difference_update({full})
                self.tree_ver += 1
            else:
                self.open_buffer(full)
        elif act == "pick" and self.picker:
            self.picker.sel = arg
            self.picker_accept()
        elif act == "menu":
            self.run_action(arg)
        elif act == "outline_row" and self.cb:
            self.outline_cur = arg
            self.cb.goto(self.cb.symbols[arg].line - 1)
        elif act == "buf_line" and self.cb:
            ln, col = arg
            self.cb.goto(ln, max(0, x - col))
            self.focus = "main"

    # ───────────────────────── watcher integration ─────────────────────────
    def on_event(self, ev: Event, proj: Optional[Project]) -> None:
        with self.lock:
            self.inbox.append((ev, proj))

    def tick(self) -> bool:
        now = time.time()
        n = len(self.notifs)
        self.notifs = [x for x in self.notifs if x.until > now]
        changed = n != len(self.notifs)
        with self.lock:
            items, self.inbox = self.inbox, []
        for ev, proj in items:
            self.apply_event(ev, proj)
        return changed or bool(items)

    def apply_event(self, ev: Event, proj: Optional[Project]) -> None:
        if proj is not None:
            part_name = next((p.name for p in self.proj.parts if p.id == self.proj.parts[min(self.cur["parts"], len(self.proj.parts) - 1)].id), "")
            self.proj = proj
            self._diag = None
            self._cache.clear()
            self._tree_cache = ()
            self.cur["parts"] = next((i for i, p in enumerate(proj.parts) if p.name == part_name), 0)
            for b in self.bufs:
                if b.path not in proj.files:
                    b.deleted = True
                    continue
                f = proj.files[b.path]
                if f.sha != b.sha:
                    b.set_file(f)
                    b.changed = b is not self.cb
                    if self.git_ok:
                        b.signs = tools.git_signs(proj.root, b.path, len(b.lines))
            if self.git_ok:
                self.branch = tools.git_branch(proj.root)
        if ev.files or ev.error:
            self.events.insert(0, ev)
            bad = bool(ev.error or ev.new_cycles)
            body = [ev.headline]
            mark = {"added": "A", "removed": "D", "modified": "M"}
            for d in ev.files[:3]:
                extra = ", ".join([f"+{s.split(' ', 1)[-1]}" for s in d.sym_added[:2]] + [f"-{s.split(' ', 1)[-1]}" for s in d.sym_removed[:1]])
                body.append(f"{mark[d.status]} {posixpath.basename(d.path)}  {extra}".rstrip())
            if ev.new_cycles:
                body.append("! new dependency cycle: " + " ⇄ ".join(posixpath.basename(x) for x in ev.new_cycles[0][:3]))
            self.notify("\n".join(body), "error" if ev.error else "warn" if bad else "ok", "mole watch", 8)
        self.updated = ev.when
        self.dirty = True

    # ═════════════════════════ drawing ═════════════════════════
    def draw(self, cv: Canvas) -> None:
        self.H, self.W = cv.h, cv.w
        self.hits = []
        if cv.h < 12 or cv.w < 60:
            cv.put(0, 0, "mole: please enlarge the terminal (min 60x12)", "bad")
            return
        cv.fill(0, 0, cv.w, "base", cv.h)
        self.draw_tabline(cv)
        body_y, body_h = 1, cv.h - 3
        x = 0
        tw = 0
        if self.tree_open:
            tw = 32
            self.draw_tree(cv, body_y, body_h, 0, tw)
            x = tw
        ow = 30 if (self.outline_open and self.cb) else 0
        main_w = cv.w - x - ow
        if self.cb:
            self.draw_buffer(cv, body_y, body_h, x, main_w)
        elif self.page == "dash":
            self.draw_dashboard(cv, body_y, body_h, x, main_w)
        else:
            self.draw_page(cv, body_y, body_h, x, main_w)
        if ow:
            self.draw_outline(cv, body_y, body_h, cv.w - ow, ow)
        self.draw_status(cv)
        self.draw_cmdline(cv)
        if self.mode_cmd is not None:
            self.draw_cmdpopup(cv)
        if self.float is not None:
            self.draw_float(cv)
        if self.picker is not None:
            self.draw_picker(cv)
        if self.pending:
            self.draw_whichkey(cv)
        self.draw_notifs(cv)

    # ── bufferline ──
    def tab_label(self, i: int) -> Tuple[str, str]:
        if i == 0:
            return f" {PAGE_ICON[self.page]} {PAGE_LABEL[self.page]} ", ""
        b = self.bufs[i - 1]
        name = posixpath.basename(b.path)
        dup = [o for o in self.bufs if posixpath.basename(o.path) == name]
        if len(dup) > 1:
            name = "/".join(b.path.split("/")[-2:])
        mark = " ✗" if b.deleted else " ●" if b.changed else ""
        return f" {fit(name, 26)}{mark} ", "tab_changed" if (b.changed or b.deleted) else ""

    def draw_tabline(self, cv: Canvas) -> None:
        cv.fill(0, 0, cv.w, "tab_bar")
        n = len(self.bufs) + 1
        labels = [self.tab_label(i) for i in range(n)]
        order = list(range(n))
        total = lambda ids: sum(len(labels[i][0]) + 1 for i in ids)
        while total(order) > cv.w - 2 and len(order) > 1:
            drop = next((i for i in order if i != self.tab and i != 0), None)
            if drop is None:
                break
            order.remove(drop)
        x = 0
        for i in order:
            text, extra = labels[i]
            on = i == self.tab
            cv.put(0, x, "▎", "tab_mark" if on else "tab")
            style = "tab_on" if on else "tab"
            cv.put(0, x + 1, text, style)
            if extra and not on:
                cv.put(0, x + 1 + len(text) - 3, text[-3:-1], extra)
            self.hits.append((0, 1, x, x + len(text) + 1, "tab", i))
            x += len(text) + 2
        right = f" {len(self.proj.files):,} files · {len(self.proj.parts)} parts "
        cv.put(0, cv.w - len(right), right, "tab")

    # ── statusline ──
    def draw_status(self, cv: Canvas) -> None:
        y = cv.h - 2
        cv.fill(y, 0, cv.w, "line_bar")
        if self.picker:
            mode, st = " FIND ", "pill_find"
        elif self.mode_cmd == ":":
            mode, st = " COMMAND ", "pill_cmd"
        elif self.mode_cmd == "/":
            mode, st = " SEARCH ", "pill_search"
        else:
            mode, st = " NORMAL ", "pill_normal"
        cv.put(y, 0, mode, st)
        x = len(mode) + 1
        segs: List[Tuple[str, str]] = []
        if self.branch:
            segs.append((f"{'' if self.nerd else 'git:'}{' ' if self.nerd else ''}{self.branch}", "line_green"))
        b = self.cb
        path = b.path if b else ""
        if path:
            part = self.proj.part_by_id(self.proj.part_of[path])
            segs.append((f"{part.id} {fit(part.name, 24)}", "line_blue"))
            segs.append((lfit(path, max(10, cv.w // 3)) + (" [✗ deleted]" if b.deleted else ""), "line_bar"))
        else:
            segs.append((PAGE_LABEL[self.page], "line_bar"))
        for t, s in segs:
            cv.put(y, x, t, s)
            x += len(t) + 2
        right: List[Tuple[str, str]] = []
        if self._diag is not None:
            cn = dg.counts(self._diag[0])
            if cn["error"]:
                right.append((f"E{cn['error']}", "line_red"))
            if cn["warn"]:
                right.append((f"W{cn['warn']}", "line_orange"))
            if cn["info"]:
                right.append((f"I{cn['info']}", "line_blue"))
        elif not self._diag_busy:
            self.diags()                                    # start the background analysis
        if self.events:
            right.append((f"↻ {len(self.events)}", "line_orange"))
        cyc = len(self.arch()[1]) if "arch" in self._cache else 0
        if cyc:
            right.append((f"↺ {cyc}", "line_red"))
        right.append(("● watching" if self.watching else "○ paused", "line_green" if self.watching else "line_orange"))
        right.append((f"updated {self.updated}", "line_dim"))
        if b:
            right.append((f"{b.line + 1}:{b.col + 1}", "line_bar"))
            right.append((b.percent(), "line_dim"))
        rx = cv.w - 1
        for t, s in reversed(right):
            rx -= len(t)
            cv.put(y, rx, t, s)
            rx -= 2

    def draw_cmdpopup(self, cv: Canvas) -> None:
        w = min(cv.w - 8, 64)
        x0, y0 = (cv.w - w) // 2, max(2, cv.h // 3)
        cv.box(y0, x0, 3, w, title="Cmdline" if self.mode_cmd == ":" else "Search Down")
        icon = " " if self.nerd else ""
        cv.put(y0 + 1, x0 + 2, (icon or "") + self.mode_cmd, "fmag")
        cv.put(y0 + 1, x0 + 4 + len(icon), (self.cmd_text[-(w - 10):]) + "▌", "float")

    def draw_cmdline(self, cv: Canvas) -> None:
        y = cv.h - 1
        cv.fill(y, 0, cv.w, "cmd")
        if self.mode_cmd:
            pass
        elif self.msg:
            cv.put(y, 1, fit(self.msg, cv.w - 20), "cmd_dim")
        elif self.cb is None and self.tab == 0 and self.page != "dash":
            cv.put(y, 1, "j/k move · Enter open · i impact · <space> menu · : command · q quit", "cmd_dim")
        if self.pending:
            t = show_seq(self.pending)
            cv.put(y, cv.w - len(t) - 2, t, "warn")

    # ── tree / outline ──
    def draw_tree(self, cv: Canvas, y: int, h: int, x: int, w: int) -> None:
        rows = self.tree_rows()
        cv.put(y, x, (" EXPLORER " + self.proj.root.name).ljust(w - 1)[: w - 1], "sec")
        self.tree_cur = max(0, min(self.tree_cur, len(rows) - 1))
        view_h = h - 1
        if self.tree_cur < self.tree_top:
            self.tree_top = self.tree_cur
        if self.tree_cur >= self.tree_top + view_h:
            self.tree_top = self.tree_cur - view_h + 1
        cur_path = self.cb.path if self.cb else ""
        for i in range(view_h):
            idx = self.tree_top + i
            if idx >= len(rows):
                break
            depth, name, full, is_dir = rows[idx]
            sel = idx == self.tree_cur and self.focus == "tree"
            bg = T.BG_SEL if sel else None
            ind = "  " * depth
            if is_dir:
                icon = ("" if full in self.expanded else "") if self.nerd else ("▾" if full in self.expanded else "▸")
                segs = [(f" {ind}{icon} ", "tree_dir"), (name, "tree_dir")]
            else:
                active = full == cur_path
                segs = [(f" {ind}  ", "tree_file"), (name, S("fn", bold=True) if active else "tree_file")]
            cv.fill(y + 1 + i, x, w - 1, S("base", bg=bg) if bg else "base")
            cv.segs(y + 1 + i, x, w - 1, segs, bg=bg)
            self.hits.append((y + 1 + i, y + 2 + i, x, x + w - 1, "tree_row", idx))
        for i in range(h):
            cv.put(y + i, x + w - 1, "│", "border")

    def current_symbol_index(self) -> int:
        b = self.cb
        enc = b.enclosing()
        if not enc:
            return -1
        inner = enc[-1]
        return b.symbols.index(inner) if inner in b.symbols else -1

    def draw_outline(self, cv: Canvas, y: int, h: int, x: int, w: int) -> None:
        b = self.cb
        cv.put(y, x + 1, " OUTLINE", "sec")
        cur = self.current_symbol_index()
        oc = getattr(self, "outline_cur", 0)
        view_h = h - 1
        top = max(0, min(oc if self.focus == "outline" else cur, len(b.symbols) - view_h)) if len(b.symbols) > view_h else 0
        for i in range(view_h):
            idx = top + i
            if idx >= len(b.symbols):
                break
            s = b.symbols[idx]
            sel = self.focus == "outline" and idx == oc
            here = idx == cur
            bg = T.BG_SEL if sel else None
            icon = {"class": "◆", "struct": "◆", "interface": "◇", "trait": "◇", "enum": "▣", "module": "▤"}.get(s.kind, "ƒ" if "func" in s.kind or s.kind == "method" else "·")
            ind = "  " if s.parent else ""
            st = "fn" if icon == "ƒ" else "type"
            cv.fill(y + 1 + i, x + 1, w - 1, S("base", bg=bg) if bg else "base")
            cv.segs(y + 1 + i, x + 1, w - 1, [(f" {ind}{icon} ", S(st, bold=here)), (fit(s.name, w - 8), S("title" if here else "base"))], bg=bg)
            self.hits.append((y + 1 + i, y + 2 + i, x, x + w, "outline_row", idx))
        for i in range(h):
            cv.put(y + i, x, "│", "border")

    # ── pages ──
    def draw_page(self, cv: Canvas, y: int, h: int, x: int, w: int) -> None:
        rows = self.page_rows()
        lw = max(34, min(int(w * 0.44), 62))
        self.list_h = h
        sel_ok = [i for i, r in enumerate(rows) if r[2]]
        cur = self.cur[self.page]
        if sel_ok and cur not in sel_ok:
            cur = self.cur[self.page] = min(sel_ok, key=lambda i: abs(i - cur))
        top = self.top[self.page]
        top = cur if cur < top else cur - h + 1 if cur >= top + h else top
        self.top[self.page] = top = max(0, top)
        for i in range(h):
            idx = top + i
            if idx >= len(rows):
                break
            sel = idx == cur and rows[idx][2]
            cv.fill(y + i, x, lw, S("base", bg=T.BG_SEL) if sel else "base")
            cv.segs(y + i, x, lw, [(" ", "base")] + rows[idx][1], bg=T.BG_SEL if sel else None)
            if rows[idx][2]:
                self.hits.append((y + i, y + i + 1, x, x + lw, "page_row", idx))
        if len(rows) > h:
            thumb = int(top / max(1, len(rows) - h) * (h - 1))
            for i in range(h):
                cv.put(y + i, x + lw, "█" if i == thumb else "│", "acc" if i == thumb else "border")
        else:
            for i in range(h):
                cv.put(y + i, x + lw, "│", "border")
        dw = w - lw - 3
        self.detail_h = h
        lines = self.page_detail(dw)
        key = f"{self.page}:{cur}:{self.detail_mode}"
        if key != getattr(self, "_dkey", ""):
            self._dkey, self.dscroll = key, 0
        self.dscroll = max(0, min(self.dscroll, max(0, len(lines) - h)))
        for i in range(h):
            j = self.dscroll + i
            if j < len(lines):
                cv.segs(y + i, x + lw + 2, dw, lines[j])
        if len(lines) > h:
            cv.put(y + h - 1, x + w - 9, "J/K more", "dim")

    # ── dashboard ──
    def draw_dashboard(self, cv: Canvas, y: int, h: int, x: int, w: int) -> None:
        logo_h = len(LOGO)
        block = logo_h + 2 + 1 + len(MENU) + 3
        y0 = y + max(0, (h - block) // 2)
        for i, ln in enumerate(LOGO):
            cx = x + (w - len(ln)) // 2
            cv.put(y0 + i, cx, ln, S("blue", fg=LOGO_GRADIENT[i % len(LOGO_GRADIENT)], bold=True))
        tag = "dig through big codebases · without getting lost"
        cv.put(y0 + logo_h + 1, x + (w - len(tag)) // 2, tag, "dash_dim")
        my = y0 + logo_h + 3
        mw = 46
        mx = x + (w - mw) // 2
        for i, (key, label, hint, act) in enumerate(MENU):
            icon = MENU_ICON[key] if self.nerd else "›"
            cv.put(my + i, mx, f" {icon} ", "blue")
            cv.put(my + i, mx + 4, label, "base")
            cv.put(my + i, mx + 28, hint, "dash_dim")
            cv.put(my + i, mx + mw - 3, key, "dash_key")
            self.hits.append((my + i, my + i + 1, mx, mx + mw, "menu", act))
        foot = f"⚡ mole loaded {len(self.proj.files):,} files into {len(self.proj.parts)} parts" + (f" in {self.loaded_in:.2f}s" if self.loaded_in else "")
        cv.put(my + len(MENU) + 1, x + (w - len(foot)) // 2, foot, "dash_dim")
        eps = self.proj.entry_files()[:1]
        if eps:
            t = f"start reading at {eps[0]}"
            cv.put(my + len(MENU) + 2, x + (w - len(t)) // 2, t, "dash_dim")

    # ── buffer ──
    def draw_buffer(self, cv: Canvas, y: int, h: int, x: int, w: int) -> None:
        b = self.cb
        # winbar (breadcrumbs)
        crumbs = b.path.split("/") + [s.name for s in b.enclosing()]
        bar: List[Tuple[str, str]] = []
        for i, c in enumerate(crumbs):
            last = i == len(crumbs) - 1
            bar.append((c, "fn" if last else "dim"))
            if not last:
                bar.append((" › ", "comment"))
        cv.fill(y, x, w, "base")
        cv.segs(y, x + 1, w - 2, bar)
        text_y, text_h = y + 1, h - 1
        b.ensure_visible(text_h)
        nw = len(str(len(b.lines))) + 1 if self.show_nu else 0
        gut = 2 + nw
        segs = b.segs()
        bdiags: Dict[int, List] = {}
        for dx in self.diags()[1].get(b.path, []):
            bdiags.setdefault(dx.line, []).append(dx)
        sticky = None
        if b.top > 0:
            cands = [s for s in b.symbols if s.line - 1 < b.top < (s.end or s.line)]
            if cands:
                sticky = max(cands, key=lambda s: s.line)
        for i in range(text_h):
            ln = b.top + i
            if ln >= len(b.lines):
                cv.put(text_y + i, x, "~", "comment")
                continue
            cur = ln == b.line and self.focus == "main"
            bg = T.BG_HL if ln == b.line else None
            ry = text_y + i
            if bg:
                cv.fill(ry, x, w, S("base", bg=bg))
            sign = b.signs.get(ln + 1)
            if sign:
                cv.put(ry, x, "▎" if sign != "del" else "▁", {"add": "sign_add", "mod": "sign_mod", "del": "sign_del"}[sign])
            dlist = bdiags.get(ln + 1)
            if dlist:
                top_d = min(dlist, key=lambda q: dg.SEV_ORDER[q.sev])
                cv.put(ry, x + 1, dg.SEV_ICON[top_d.sev], S(DIAG_STYLE[top_d.sev], bg=bg) if bg else DIAG_STYLE[top_d.sev])
            if self.show_nu:
                cv.put(ry, x + 2, f"{ln + 1:>{nw - 1}} ", S("lnr_cur" if ln == b.line else "lnr", bg=bg))
            cv.segs(ry, x + gut, w - gut - 1, segs[ln], bg=bg)
            if dlist:                                            # virtual text (like LSP inline diagnostics)
                vx = x + gut + cells(b.lines[ln]) + 2
                room = x + w - 2 - vx
                if room > 12:
                    cv.put(ry, vx, ("■ " + top_d.msg)[:room], S(DIAG_STYLE[top_d.sev], bg=bg, italic=True) if bg else S(DIAG_STYLE[top_d.sev], italic=True))
            lead = len(b.lines[ln]) - len(b.lines[ln].lstrip(" "))
            for gcol in range(4, lead, 4):                       # indent guides (indent-blankline)
                if gcol - 4 < w - gut - 1:
                    cv.put(ry, x + gut + gcol - 4, "│", S("border", bg=bg) if bg else "border")
            for s0, e0 in b.matches_in(ln):
                off = cells(b.lines[ln][:s0])
                if off < w - gut - 1:
                    cv.put(ry, x + gut + off, clip_cells(b.lines[ln][s0:e0], w - gut - 1 - off), "search_hit")
            self.hits.append((ry, ry + 1, x, x + w, "buf_line", (ln, x + gut)))
            if ln == b.line:
                cx = x + gut + min(cells(b.lines[ln][:b.col]), max(0, w - gut - 2))
                ch = b.lines[ln][b.col] if b.col < len(b.lines[ln]) else " "
                cv.put(ry, cx, ch, S("base", fg=C["pill"], bg=C["blue"], bold=True) if cur else S("base", bg=T.BG_SEL))
                self._cursor_xy = (ry, cx)
        if sticky:
            cv.fill(text_y, x, w, "sticky")
            cv.put(text_y, x + 2, fit(sticky.sig, w - 6) + "  ", "sticky")
        if len(b.lines) > text_h:                            # scrollbar
            thumb = int(b.top / max(1, len(b.lines) - text_h) * (text_h - 1))
            cv.put(text_y + thumb, x + w - 1, "▐", "dim")

    # ── floats ──
    def draw_float(self, cv: Canvas) -> None:
        title, lines, anchor = self.float
        w = min(cv.w - 4, max(30, max((seg_len(l) for l in lines), default=20) + 4))
        h = min(cv.h - 4, len(lines) + 2)
        if anchor == "cursor":
            ry, cx = self._cursor_xy
            y0 = ry + 1 if ry + h + 3 < cv.h else max(1, ry - h)
            x0 = max(1, min(cv.w - w - 1, cx))
        else:
            y0, x0 = max(1, (cv.h - h) // 2), max(1, (cv.w - w) // 2)
        cv.box(y0, x0, h, w, title=title)
        for i, ln in enumerate(lines[: h - 2]):
            cv.segs(y0 + 1 + i, x0 + 2, w - 4, [(t, self.fstyle(s)) for t, s in ln], bg=T.BG_FLOAT)

    @staticmethod
    def fstyle(s):
        return s if not isinstance(s, str) else {"base": "float", "dim": "fdim", "title": S("title", bg=T.BG_FLOAT), "sec": S("sec", bg=T.BG_FLOAT),
                                                  "acc": S("acc", bg=T.BG_FLOAT), "ok": S("ok", bg=T.BG_FLOAT), "bad": S("bad", bg=T.BG_FLOAT),
                                                  "warn": S("warn", bg=T.BG_FLOAT), "border": "fdim"}.get(s, s)

    # ── telescope ──
    def draw_picker(self, cv: Canvas) -> None:
        pk = self.picker
        w = min(cv.w - 4, max(76, int(cv.w * 0.88)))
        h = cv.h - 5
        x0, y0 = (cv.w - w) // 2, 1
        preview = pk.kind != "commands" or True
        lw = int(w * 0.46) if preview else w
        # prompt
        cv.box(y0, x0, 3, lw, title=pk.title)
        cv.put(y0 + 1, x0 + 2, "❯ ", "fmag")
        shown = pk.query[-(lw - 8):]
        cv.put(y0 + 1, x0 + 4, shown + "▌", "float")
        # results
        ry, rh = y0 + 3, h - 3
        cv.box(ry, x0, rh, lw, title="Results")
        view_h = rh - 2
        if pk.sel < pk.top:
            pk.top = pk.sel
        if pk.sel >= pk.top + view_h:
            pk.top = pk.sel - view_h + 1
        for i in range(view_h):
            idx = pk.top + i
            if idx >= len(pk.results):
                break
            sc, it, pos = pk.results[idx]
            sel = idx == pk.sel
            bg = T.BG_SEL if sel else T.BG_FLOAT
            cv.fill(ry + 1 + i, x0 + 1, lw - 2, S("float", bg=bg))
            cv.put(ry + 1 + i, x0 + 1, "▌" if sel else " ", S("fblue", bg=bg))
            avail = lw - 5
            cx = x0 + 3
            base = S("fsel" if sel else "float", bg=bg)
            if it.kind == "cmd":
                cv.put(ry + 1 + i, cx, fit(it.label, avail - 16), base)
                cv.put(ry + 1 + i, x0 + lw - 2 - min(16, len(it.detail)) - 1, fit(it.detail, 16), S("fdim", bg=bg))
            elif it.kind == "diag":
                sev = it.payload or "info"
                col = {"error": C["red"], "warn": C["orange"], "info": C["blue"], "hint": C["dim"]}[sev]
                cv.put(ry + 1 + i, cx, dg.SEV_ICON[sev], S("fgreen", fg=col, bg=bg, bold=True))
                head = fit(f"{it.path}:{it.line}", 30)
                cv.put(ry + 1 + i, cx + 2, head, S("fgreen", bg=bg))
                cv.put(ry + 1 + i, cx + 3 + len(head), fit(it.detail, max(0, avail - len(head) - 3)), S("fdim", bg=bg))
            elif it.kind == "grep":
                head = fit(f"{it.path}:{it.line}", 34)
                cv.put(ry + 1 + i, cx, head, S("fgreen", bg=bg))
                cv.put(ry + 1 + i, cx + len(head) + 1, fit(it.detail, max(0, avail - len(head) - 1)), S("fdim", bg=bg))
            else:
                label = it.label if len(it.label) <= avail else "…" + it.label[-(avail - 1):]
                hit = set()
                for tok in pk.query.split():
                    m = fuzzy(tok, label)
                    if m:
                        hit.update(m[1])
                run, style = "", None
                col = cx
                for j, ch in enumerate(label):
                    st = S("fmatch", bg=bg) if j in hit else base
                    if st != style and run:
                        cv.put(ry + 1 + i, col, run, style)
                        col += len(run)
                        run = ""
                    style = st
                    run += ch
                if run:
                    cv.put(ry + 1 + i, col, run, style)
            self.hits.append((ry + 1 + i, ry + 2 + i, x0, x0 + lw, "pick", idx))
        cnt = f" {pk.sel + 1 if pk.results else 0} / {len(pk.results)} "
        cv.put(ry + rh - 1, x0 + lw - len(cnt) - 2, cnt, "fdim")
        # preview
        px, pw = x0 + lw, w - lw
        cur = pk.current()
        cv.box(y0, px, h, pw, title="Preview" + (f" · {cur.path}" if cur and cur.path else ""))
        if cur:
            for i, (ln, hl) in enumerate(self.preview(cur, pw - 4, h - 2)[: h - 2]):
                bg = T.BG_HL if hl else T.BG_FLOAT
                if hl:
                    cv.fill(y0 + 1 + i, px + 1, pw - 2, S("float", bg=bg))
                cv.segs(y0 + 1 + i, px + 2, pw - 4, [(t, s) for t, s in ln], bg=bg)

    # ── which-key ──
    def draw_whichkey(self, cv: Canvas) -> None:
        p = self.pending
        entries: Dict[str, Tuple[str, bool]] = {}
        for seq, label, _ in KEYS:
            if seq.startswith(p) and len(seq) > len(p):
                k = seq[len(p)]
                if len(seq) == len(p) + 1:
                    entries[k] = (label, False)
                else:
                    entries.setdefault(k, (GROUPS.get(p + k, "+more"), True))
        items = sorted(entries.items(), key=lambda kv: (kv[0].isalpha(), kv[0]))
        colw = max(len(lbl) for _, (lbl, _) in items) + 8 if items else 20
        cols = max(1, min(4, (cv.w - 6) // colw))
        rows = -(-len(items) // cols)
        w, h = cols * colw + 2, rows + 2
        x0, y0 = cv.w - w - 2, cv.h - 2 - h
        title = show_seq(p) + (f" {GROUPS.get(p, '')}" if p in GROUPS else "")
        cv.box(y0, x0, h, w, title=title)
        for n, (k, (label, grp)) in enumerate(items):
            r, c = n % rows, n // rows
            cx = x0 + 2 + c * colw
            kk = "<space>" if k == " " else k
            cv.put(y0 + 1 + r, cx, kk, "fblue")
            cv.put(y0 + 1 + r, cx + len(kk) + 1, "➜ ", "fdim")
            cv.put(y0 + 1 + r, cx + len(kk) + 3, label, "fmag" if grp else "float")

    # ── notifications ──
    def draw_notifs(self, cv: Canvas) -> None:
        y = 2
        for n in reversed(self.notifs):
            lines = []
            for part in n.msg.split("\n"):
                lines += [x[0][0] for x in wrap(part, 44)] or [""]
            lines = lines[:5]
            w = min(cv.w - 4, max(len(n.title) + 6, max(len(x) for x in lines) + 4, 24))
            h = len(lines) + 2
            x0 = cv.w - w - 1
            col = LEVEL_COLOR.get(n.level, C["blue"])
            cv.box(y, x0, h, w, style=S("fborder", fg=col), title=n.title, title_style=S("ftitle", fg=col))
            for i, ln in enumerate(lines):
                st = "fred" if ln.startswith("!") else "fgreen" if ln.startswith(("A ", "✓")) else "forange" if ln.startswith("M ") else "float"
                cv.put(y + 1 + i, x0 + 2, ln, st)
            y += h
            if y > cv.h - 6:
                break
