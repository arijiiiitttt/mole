#!/usr/bin/env python3
"""Make real screenshots of `mole tui` / `mole watch`.

Runs the actual program inside a pseudo-terminal, sends keystrokes, feeds the output to a
terminal emulator (pyte) and renders the emulated screen to PNG with Pillow.
Dev-only dependencies:  pip install pyte pillow

    python scripts/screenshot.py --project /path/to/git/repo --out docs/screenshots
"""
from __future__ import annotations

import argparse
import fcntl
import os
import pty
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time
from pathlib import Path

import pyte
from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
ANSI = {"black": "000000", "red": "cd3131", "green": "0dbc79", "brown": "e5e510", "blue": "2472c8", "magenta": "bc3fbc",
        "cyan": "11a8cd", "white": "e5e5e5", "brightblack": "666666", "brightred": "f14c4c", "brightgreen": "23d18b",
        "brightbrown": "f5f543", "brightblue": "3b8eea", "brightmagenta": "d670d6", "brightcyan": "29b8db", "brightwhite": "ffffff"}
DEF_FG, DEF_BG = "d4d4d4", "1c1c1c"

UP, DOWN, RIGHT, LEFT = b"\x1bOA", b"\x1bOB", b"\x1bOC", b"\x1bOD"


class Screen(pyte.Screen):
    """pyte lacks CSI S / T (scroll up / down within the margins), which ncurses uses."""

    def _region(self):
        m = self.margins
        return (m.top, m.bottom) if m else (0, self.lines - 1)

    def scroll_up(self, count=1):
        top, bottom = self._region()
        for _ in range(count or 1):
            for y in range(top, bottom):
                self.buffer[y] = self.buffer[y + 1]
            self.buffer[bottom] = pyte.screens.StaticDefaultDict(self.default_char)
        self.dirty.update(range(self.lines))

    def scroll_down(self, count=1):
        top, bottom = self._region()
        for _ in range(count or 1):
            for y in range(bottom, top, -1):
                self.buffer[y] = self.buffer[y - 1]
            self.buffer[top] = pyte.screens.StaticDefaultDict(self.default_char)
        self.dirty.update(range(self.lines))


class Stream(pyte.ByteStream):
    csi = {**pyte.ByteStream.csi, "S": "scroll_up", "T": "scroll_down"}


class Term:
    def __init__(self, argv, cwd, cols, rows, env=None):
        self.cols, self.rows = cols, rows
        self.screen = Screen(cols, rows)
        self.stream = Stream(self.screen)
        e = dict(os.environ, TERM="screen-256color", COLUMNS=str(cols), LINES=str(rows), **(env or {}))
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.execvpe(argv[0], argv, e)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def pump(self, secs: float) -> None:
        end = time.time() + secs
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if r:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    return
                if not data:
                    return
                self.stream.feed(data)

    def send(self, data: bytes, wait: float = 0.35) -> None:
        os.write(self.fd, data)
        self.pump(wait)

    def type(self, text: str, wait: float = 0.05) -> None:
        for ch in text:
            self.send(ch.encode(), wait)
        self.pump(0.3)

    def close(self) -> None:
        try:
            os.write(self.fd, b"q")
            time.sleep(0.2)
            os.kill(self.pid, 15)
        except OSError:
            pass
        try:
            os.waitpid(self.pid, 0)
        except OSError:
            pass


def color(c: str, default: str) -> str:
    if c == "default":
        return default
    return ANSI.get(c, c if len(c) == 6 else default)


def render(term: Term, path: Path, title: str, size: int = 15) -> None:
    font, bold = ImageFont.truetype(FONT, size), ImageFont.truetype(FONT_B, size)
    cw = int(round(font.getlength("M")))
    asc, desc = font.getmetrics()
    ch = asc + desc + 2
    pad, bar = 16, 34
    W, H = term.cols * cw + 2 * pad, term.rows * ch + 2 * pad + bar
    margin = 28
    img = Image.new("RGB", (W + 2 * margin, H + 2 * margin), "#d8c9b8")
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([margin + 6, margin + 12, margin + W + 6, margin + H + 12], 14, fill=(0, 0, 0, 90))
    img = Image.alpha_composite(img.convert("RGBA"), sh).convert("RGB")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([margin, margin, margin + W, margin + H], 12, fill="#" + DEF_BG)
    d.rounded_rectangle([margin, margin, margin + W, margin + bar + 6], 12, fill="#2d2d2d")
    d.rectangle([margin, margin + bar - 6, margin + W, margin + bar + 6], fill="#2d2d2d")
    for i, col in enumerate(("#ff5f56", "#ffbd2e", "#27c93f")):
        d.ellipse([margin + 16 + i * 22, margin + 11, margin + 28 + i * 22, margin + 23], fill=col)
    d.text((margin + W / 2, margin + 17), title, font=ImageFont.truetype(FONT, 13), fill="#9a9a9a", anchor="mm")
    ox, oy = margin + pad, margin + bar + pad
    buf = term.screen.buffer
    for y in range(term.rows):
        for x in range(term.cols):
            cell = buf[y][x]
            fg, bg = color(cell.fg, DEF_FG), color(cell.bg, DEF_BG)
            if cell.reverse:
                fg, bg = bg, fg
            px, py = ox + x * cw, oy + y * ch
            if bg != DEF_BG:
                d.rectangle([px, py, px + cw, py + ch], fill="#" + bg)
            if cell.data == "█":                                   # real terminals fill the whole cell
                d.rectangle([px, py, px + cw - 1, py + ch - 1], fill="#" + fg)
            elif cell.data == "▀":
                d.rectangle([px, py, px + cw - 1, py + ch // 2], fill="#" + fg)
            elif cell.data == "▄":
                d.rectangle([px, py + ch // 2, px + cw - 1, py + ch - 1], fill="#" + fg)
            elif cell.data == "▎":
                d.rectangle([px, py, px + cw // 4, py + ch - 1], fill="#" + fg)
            elif cell.data.strip():
                d.text((px, py), cell.data, font=bold if cell.bold else font, fill="#" + fg)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    print("wrote", path)


ESC, ENTER, SPACE = b"\x1b", b"\r", b" "


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--out", default="docs/screenshots")
    ap.add_argument("--cols", type=int, default=132)
    ap.add_argument("--rows", type=int, default=38)
    a = ap.parse_args()
    out = Path(a.out)
    work = Path(tempfile.mkdtemp(prefix="mole-shot-"))
    proj = work / Path(a.project).name
    shutil.copytree(a.project, proj, symlinks=True)           # never touch the original
    env = {"XDG_CACHE_HOME": str(work / "cache"), "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    base = [sys.executable, "-m", "mole"]
    title = f"mole · {proj.name}"

    # uncommitted edits so the gitsigns column has something to show
    sess = proj / "src/flask/sessions.py"
    lines = sess.read_text().splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("class NullSession"):
            lines[i + 1:i + 1] = ["    # NullSession: raised when the secret key is missing", "    # (edited while demoing mole)"]
            break
    for i, ln in enumerate(lines):
        if "def get_cookie_name" in ln:
            lines[i] = ln.replace("get_cookie_name", "get_cookie_name")
            lines.insert(i + 2, "        # cookie name comes from the SESSION_COOKIE_NAME config value")
            break
    sess.write_text("\n".join(lines) + "\n")

    t = Term(base + ["tui", "--interval", "0.5", "--since", "8 years ago"], proj, a.cols, a.rows, env)
    t.pump(4.5)
    render(t, out / "01-dashboard.png", title)

    t.send(SPACE, 0.5)
    render(t, out / "02-which-key.png", title)
    t.send(b"c", 0.5)
    render(t, out / "03-which-key-code.png", title)
    t.send(ESC, 0.4)

    t.send(SPACE, 0.3)
    t.send(SPACE, 0.6)                                        # <space><space> → find files
    t.type("sess")
    render(t, out / "04-telescope-files.png", title)
    t.send(ESC, 0.4)

    t.send(SPACE, 0.3)
    t.send(b"/", 0.5)                                         # <space>/ → live grep
    t.type("cookie")
    render(t, out / "05-live-grep.png", title)
    t.send(ESC, 0.4)

    t.send(SPACE, 0.3)
    t.send(b"f", 0.3)
    t.send(b"s", 0.6)                                         # <space>fs → symbols
    t.type("session")
    render(t, out / "06-symbols.png", title)
    t.send(DOWN, 0.2)
    t.send(ENTER, 0.8)                                        # open the symbol

    t.send(SPACE, 0.3); t.send(b"e", 0.5)                     # explorer
    t.send(SPACE, 0.3); t.send(b"c", 0.3); t.send(b"o", 0.6)  # outline
    t.send(b"\t", 0.4)                                       # focus the editor pane
    t.send(b"/", 0.3)
    t.type("NullSession: raised")
    t.send(ENTER, 0.5)
    t.send(b"z", 0.2); t.send(b"z", 0.5)
    render(t, out / "07-editor.png", title)

    t.send(b":", 0.4)
    t.type("e src/flask/app.py")
    render(t, out / "08-cmdline.png", title)
    t.send(ENTER, 0.8)
    t.send(b"/", 0.3)
    t.type("self.make_response(")
    t.send(ENTER, 0.6)
    t.send(b"w", 0.15); t.send(b"w", 0.15)
    t.send(b"K", 0.7)
    render(t, out / "09-hover.png", title)
    t.send(ESC, 0.3)
    t.send(b"g", 0.2); t.send(b"d", 0.8)                      # go to definition
    t.send(b"z", 0.2); t.send(b"z", 0.5)
    render(t, out / "10-goto-definition.png", title)

    t.send(SPACE, 0.3); t.send(b"g", 0.3); t.send(b"h", 0.9)  # hotspots page
    render(t, out / "11-hotspots.png", title)
    t.send(SPACE, 0.3); t.send(b"g", 0.3); t.send(b"a", 0.9)  # architecture page
    for _ in range(3):
        t.send(DOWN, 0.1)
    render(t, out / "12-architecture.png", title)

    # diagnostics, call hierarchy, colourschemes
    t.send(SPACE, 0.3); t.send(b"x", 0.3); t.send(b"x", 1.5)
    render(t, out / "17-diagnostics-picker.png", title)
    t.send(ESC, 0.4)
    t.send(b":", 0.3)
    t.type("e src/flask/app.py")
    t.send(ENTER, 0.9)
    t.send(b"g", 0.2); t.send(b"g", 0.4)
    t.send(b"]", 0.2); t.send(b"d", 0.8)
    t.send(b"z", 0.2); t.send(b"z", 0.6)
    render(t, out / "18-diagnostics-buffer.png", title)
    t.send(b"/", 0.3)
    t.type("self.make_response(")
    t.send(ENTER, 0.6)
    t.send(b"w", 0.15); t.send(b"w", 0.15)
    t.send(SPACE, 0.3); t.send(b"c", 0.3); t.send(b"c", 1.0)
    render(t, out / "19-call-hierarchy.png", title)
    t.send(ESC, 0.4)
    t.send(SPACE, 0.3); t.send(b"u", 0.3); t.send(b"C", 0.8)
    for _ in range(3):
        t.send(DOWN, 0.5)
    render(t, out / "20-colorscheme-picker.png", title)
    t.send(ENTER, 0.6)
    t.send(b"z", 0.2); t.send(b"z", 0.4)
    render(t, out / "21-theme-catppuccin.png", title)
    t.send(b":", 0.3)
    t.type("colorscheme tokyonight-day")
    t.send(ENTER, 0.8)
    render(t, out / "22-theme-light.png", title)
    t.send(b":", 0.3)
    t.type("colorscheme tokyonight")
    t.send(ENTER, 0.6)
    t.send(b"g", 0.2); t.send(b"d", 0.5); t.send(ESC, 0.3)

    # live: edit the repo while the TUI is open
    (proj / "src/flask/helpers.py").open("a").write("\n\ndef shout(msg):\n    \"\"\"Uppercase a message (added while mole was watching).\"\"\"\n    return msg.upper()\n")
    (proj / "src/flask/zzz_a.py").write_text("from flask import zzz_b\n\ndef a():\n    return zzz_b.b()\n")
    (proj / "src/flask/zzz_b.py").write_text("from flask import zzz_a\n\ndef b():\n    return zzz_a.a()\n")
    t.pump(5.0)
    render(t, out / "13-live-notification.png", title)
    t.send(SPACE, 0.3); t.send(b"g", 0.3); t.send(b"c", 0.8)
    render(t, out / "14-live-changes.png", title)
    t.send(SPACE, 0.3); t.send(b":", 0.7)
    render(t, out / "15-command-palette.png", title)
    t.close()

    # plain `mole watch` on a fresh copy
    proj2 = work / "w" / proj.name
    shutil.copytree(a.project, proj2, symlinks=True)
    w = Term(base + ["watch", "--interval", "0.5"], proj2, 110, 24, env)
    w.pump(3.5)
    (proj2 / "src/flask/helpers.py").open("a").write("\n\ndef whisper(msg):\n    return msg.lower()\n")
    w.pump(3.0)
    (proj2 / "src/flask/zzz_a.py").write_text("from flask import zzz_b\n\ndef a():\n    return zzz_b.b()\n")
    (proj2 / "src/flask/zzz_b.py").write_text("from flask import zzz_a\n\ndef b():\n    return zzz_a.a()\n")
    w.pump(3.0)
    (proj2 / "src/flask/zzz_a.py").unlink()
    w.pump(3.0)
    render(w, out / "16-watch-cli.png", f"mole watch · {proj.name}")
    w.close()
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
