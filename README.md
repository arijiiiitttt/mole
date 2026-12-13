<p align="center">
  <img src="assets/mole.png" alt="mole logo" width="180">
</p>

<h1 align="center">mole</h1>

<p align="center"><b>Dig through big codebases without getting lost.</b><br>
Splits a huge repo into coherent parts, keeps the context attached to every part,<br>
and never touches a single line of your code.</p>

<p align="center">
  <img alt="python" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="deps" src="https://img.shields.io/badge/dependencies-0-brightgreen">
  <img alt="read-only" src="https://img.shields.io/badge/your%20code-read--only-orange">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-lightgrey">
</p>

---

## Contents

- [Why mole](#why-mole) · [Install](#install) · [60-second tour](#60-second-tour)
- [Commands](#commands) · [What `split` writes](#what-split-writes) · [Promote](#promote-a-verified-map)
- [**Fixing errors with `mole fix`**](#fixing-errors-with-mole-fix) · [Open-source tools it uses](#open-source-tools-it-leans-on)
- [How it works](#how-it-works) · [The safety guarantees](#the-safety-guarantees)
- [Using mole with an LLM](#using-mole-with-an-llm) · [Languages](#language-support)
- [**Install (one click)**](#install--one-click) · [**Terminal UI**](#terminal-ui-mole-tui) · [**Live watching**](#live-watching-mole-watch)
- [**Advanced analysis**](#advanced-analysis-architecture--risk) · [Interactive explorer](#interactive-explorer)
- [Performance](#performance) · [How it stays smart](#how-it-stays-smart) · [Huge files](#huge-files-read-by-symbol)
- [Configuration](#configuration) · [Limitations](#limitations-honest-version) · [FAQ](#faq) · [Contributing](#contributing)

## Why mole

Opening a 500-file project and not knowing where to start is the hardest part of reading code. Cutting it up by hand destroys the context that makes it make sense: who calls this, what does it need, where does it start.

`mole` builds a map of your project, divides it into **parts that fit in your head (or in a context window)**, and attaches to each part the context that would otherwise be lost:

| Problem when reading big code | What mole gives you |
|---|---|
| "Where do I even start?" | Entry points + a **reading order** (top-down or foundations-first) |
| "What is this folder for?" | A **part card**: purpose, key symbols, files in reading order |
| "Who uses this? what does it need?" | Part-to-part **dependency links** down to the exact files |
| "I only want to look at one piece, but I need the surroundings" | **Context packs**: the part's real source + *signatures only* of its neighbours |
| "Will this wreck my repo?" | No. It is **read-only** and ships a `verify` command to prove it |
| "I got this error, where is the bug?" | `mole fix` maps the stack trace onto the codebase and **suggests fixes with rules, not AI** |

Zero dependencies. Pure Python standard library. **No AI, no network**: everything is deterministic static analysis (`ast`, graphs, `difflib`), with optional help from tools you already have (`git`, `ruff`, `ripgrep`).

## Install — one click

Unzip, then do **one** of these. Each installs into its own private environment (no root, nothing global is modified except adding the `mole` command to your PATH), and is safe to run again to update.

| Your system | Do this |
|---|---|
| **macOS** | double-click **`install.command`** in Finder |
| **Windows** | double-click **`install.bat`** (also installs `windows-curses` for the terminal UI) |
| **Linux** | run `./install.sh` (or double-click it in your file manager → *Run*) |

Then open a **new** terminal:

```bash
cd your-project
mole tui          # the LazyVim-style UI
```

Needs Python 3.9+. The installer tells you exactly what to install if something is missing. When it finishes it **checks in a brand-new login shell that `mole` really resolves**, and tells you precisely what to do if not.

> **macOS first-run note:** if Finder says the file "cannot be opened because Apple cannot check it", right-click → **Open** → **Open** (once), or just run `sh install.sh` in Terminal. **Windows:** if SmartScreen warns, choose *More info → Run anyway*. Remove it with `./install.sh --uninstall` (macOS/Linux) or by deleting `%LOCALAPPDATA%\mole` (Windows).

### `mole: command not found`?

Run the tool by its full path and let it diagnose itself:

```bash
~/.local/bin/mole doctor          # Windows: %LOCALAPPDATA%\mole\bin\mole.cmd doctor
```

`mole doctor` checks Python, `curses`, whether `mole` is on your PATH (and which copy wins), UTF-8 and colour support, terminal size, optional tools, and prints the exact fix for anything wrong. The usual causes:

- **You haven't opened a new terminal yet.** PATH changes only apply to new windows. (Or run `export PATH="$HOME/.local/bin:$PATH"` in the current one.)
- **A different shell than the installer assumed.** The installer edits the config of your login shell (`~/.zshrc` for zsh, `~/.bashrc`/`~/.profile` for bash, `conf.d/mole.fish` for fish), and prefers a directory that is *already* on your PATH. If you use another shell, add `~/.local/bin` to its PATH.
- **Python was upgraded or moved** (e.g. `brew upgrade python`): run the installer again to rebuild its private environment.
- **The UI looks garbled**: the terminal must be UTF-8 (`export LANG=en_US.UTF-8`) and ideally 256-colour (`TERM=xterm-256color`). `mole doctor` tells you which.

**No install at all?** `python3 scripts/build_pyz.py` builds **`dist/mole.pyz`**, the entire tool as a single ~100 KB file: copy it anywhere and run `python3 mole.pyz tui`.

Developer install: `pip install -e .`

## 60-second tour

```bash
cd ~/some/huge/project

mole map                 # overview: parts, sizes, entry points
mole order               # where to start reading
mole show p03            # the card for part p03 (also: mole show parser)
mole find Connection     # which part defines this symbol?
mole focus src/db.py     # one file + its imports + its callers
mole pack p03 --budget 8000 -o p03.txt   # a self-contained bundle for p03
mole split               # write everything into ./.mole/ for browsing
mole verify              # is the map still in sync with the code?
mole promote -n          # preview copying the verified map into ./mole-map/
mole promote             # do it (backed up, never clobbers)

mole fix "NameError: name 'helpr' is not defined"   # find + suggest a fix
pytest 2>&1 | mole fix                              # or pipe any failing output in
mole fix --run "python app.py"                      # or let mole run it and diagnose
```

Example `mole map` output:

```
mole · /home/me/express
  142 files · 22,188 lines · ~141,189 tokens · javascript 100%
  59 parts (each ≤ ~6,000 tokens)

  ID   PART                 FILES   TOKENS  DEPENDS ON
  p13  lib~utils                2    4,813    p15
  p14  lib~response             1    6,273    p13
  p15  lib+3dirs                6    5,170 *  p13,p14
  ...
  entry points *: index.js, test/app.js
```

## Commands

| Command | What it does |
|---|---|
| `mole map [PATH]` | Table of parts: size, entry points (`*`), who they depend on |
| `mole order [PATH] [--bottom-up]` | Reading order. Default: entry points first, then what they call. `--bottom-up`: foundations first |
| `mole show PART` | Part card as Markdown (id like `p03` or part of its name) |
| `mole pack PART [--budget N] [-o FILE]` | Context pack for one part (see below) |
| `mole focus FILE[:SYMBOL\|:L10-80]` | Context for one file, **or one symbol / line range of a huge file**, plus signatures of the definitions it references |
| `mole doctor` | Diagnose install / PATH / terminal problems and print the fix |
| `mole tui` | **LazyVim-style terminal UI**: dashboard, which-key, fuzzy finder, explorer, outline, hover/definition, live changes |
| `mole watch` | **Watch the repo**: on every change refresh the map and print what changed (`--write` also rewrites `.mole/`) |
| `mole diagnostics` | **Structural diagnostics**: runtime dependency cycles, broken imports, very long / complex functions, dead code, TODO/FIXME, untested files (`--source`, `--min-severity`) |
| `mole todo` | TODO / FIXME / HACK / XXX / BUG / NOTE comments |
| `mole gaps` | Important files that **no test reaches**, ranked by importance × churn |
| `mole calls SYMBOL` | **Call hierarchy**: who calls it, what it calls (receiver-aware, `--depth`, `--up`, `--down`) |
| `mole impact TARGET` | **Blast radius** of a file or symbol: transitive dependents by hop, parts affected, tests to run, risk |
| `mole review [REF]` | Changed files (git) → parts → blast radius → tests → risk and reasons |
| `mole arch` | Architecture layers + dependency cycles (with the easiest edge to cut) |
| `mole hotspots` | Complexity × git churn × importance: where bugs most likely live |
| `mole coupling` | Files that change together in git history but share no import (hidden coupling) |
| `mole dead` | Definitions nothing else mentions (candidates) |
| `mole callers SYMBOL` | Every use of a symbol, grouped by part |
| `mole explore` | Interactive offline HTML explorer |
| `mole search WORDS…` | Find where something lives by keywords (`mole search session cookie`): BM25 over paths, symbols and docs, ranked parts + files |
| `mole outline FILE` | Every symbol of a file with line ranges and sizes; flags the big ones |
| `mole find TERM` | Search symbols by name, shows file:line and part |
| `mole split [PATH] [-o DIR] [--budget N]` | Write the full map, all cards and all packs to `.mole/` |
| `mole verify [PATH]` | Re-hash sources: confirms nothing changed since `split` and every file is in exactly one part |
| `mole promote [PATH] [--to DIR] [-n]` | Verify, then copy `.mole/` into a visible folder (default `mole-map/`, `--to .` = project root) |
| `mole fix [ERROR] [-f LOG] [--run CMD] [--llm]` | Locate an error and suggest fixes (see below) |

Common options: `-C PATH`, `-j N` (parallel workers), `--engine auto|regex|ctags`, `--include-vendored`, `--include-generated`, `--no-cache`, `--max-tokens N` (target part size, default 6000), `--min-tokens N` (smaller parts are merged, default 900), `--exclude GLOB` (repeatable), `--lang python` (repeatable), `--max-file-kb N`, `--no-color`.

## What `split` writes

```
.mole/
├── INDEX.md          project summary, entry points, parts table, reading order, Mermaid graph
├── parts/            one Markdown card per part
├── packs/            one paste-ready context pack per part
├── explorer.html     interactive offline graph (open in a browser)
├── graph.json        file-level + part-level dependency data
├── graph.mmd         Mermaid diagram (renders on GitHub)
└── manifest.json     SHA-256 of every source file + part membership (used by `verify`)
```

A **part card** contains: purpose, size, entry points, files in suggested reading order with their role (`entry`, `hub`, `module`, `leaf`, `isolated`), key symbols with line numbers and doc lines, *depends on* / *used by* (down to file pairs), the part's **public surface** (files other parts import), and its external libraries.

A **context pack** has four sections:

1. **Where this part fits** — purpose, neighbours, callers, a one-line-per-part map of the whole project.
2. **Neighbour interfaces** — *signatures only* of the code this part depends on, so names and types are known without noise.
3. **Source** — the real, unmodified files of the part.
4. **What's in this pack** — a manifest of which files are `FULL` and which were degraded to `STUB`.

With `--budget N`, files are included in reading order until the budget is used; the rest degrade to signature stubs instead of vanishing. Context is *compressed*, not *lost*.

## Promote a verified map

`split` writes to `.mole/` (a scratch area you can delete). When you've reviewed it and want it as a normal, visible folder:

```bash
mole verify              # optional, promote runs the same check itself
mole promote -n          # dry run: lists every create / replace / remove
mole promote             # → ./mole-map/   (or: mole promote --to .  to land in the project root)
```

Guard rails:

- **Verify-gated.** If any source file changed since `split`, promote refuses and tells you to re-split. (`--force` overrides.)
- **Never clobbers.** It only overwrites files it created earlier (tracked in `.mole-promoted.json`). If a same-named file of yours exists, it stops.
- **Backed up.** Anything replaced or removed is copied to `.mole/backup/<timestamp>/` first.
- **Source code is never part of the operation.** Promote moves *generated documentation and packs*, not edits to your code.

## Fixing errors with `mole fix`

Give it an error, a traceback, a log, or a failing command. It finds the code, adds the context from the map, and suggests fixes. **It never edits your files**; changes are shown as before/after lines.

```bash
mole fix "NameError: name 'helpr' is not defined"
mole fix -f build.log
pytest 2>&1 | mole fix
mole fix --run "python app.py"      # runs the command in the project, then diagnoses it
```

Example:

```
mole fix — NameError: name 'helpr' is not defined

WHERE IT BREAKS
  app/main.py:9  in def go()
      8 | def go():
  >   9 |     return helpr(4)

CONTEXT FROM THE MAP
  part p01 `app` — Entry.
  imported by: —        imports: app/util.py
  git blame L9: f38b6b71 by Dev — init

DIAGNOSIS & SUGGESTED FIXES  (nothing is changed automatically)
  1. [high] Possible typo: `helpr` → `helper` (defined in app/util.py:3)
       edit app/main.py:9
         - return helpr(4)
         + return helper(4)
```

**How it decides (no AI):**

1. **Parse frames** from Python, Node, Java, Rust, Go, C/C++ and compiler output, and map each onto a project file (stack frames from `site-packages` / `node_modules` are ignored).
2. **Attach context**: enclosing function (via `ast` for Python), part, callers/callees, `git blame` for the line, and `ruff`/`pyflakes` results for that file.
3. **Run rules against the symbol index and import graph.** Examples:

| Error | What mole checks |
|---|---|
| `NameError`, `ReferenceError`, Rust/Go/TS "cannot find …" | Is it defined elsewhere in the project? → proposes the **import line**. Otherwise `difflib` "did you mean", including local variables |
| `ModuleNotFoundError` | Local module that isn't importable (missing `__init__.py`, wrong cwd) vs. declared-but-uninstalled vs. needs install |
| `ImportError: cannot import name` | Symbols the target module really has, close names, and **circular import** detection from the graph |
| `AttributeError` | Methods/attributes the class really has (`'Conn' has no 'opne'` → `open`); builtin types; for `NoneType`, **finds the function that never returns a value** |
| `KeyError` | Every place the key is read or written in the project |
| `TypeError … missing/unexpected argument` | The real signature next to every call site |
| `FileNotFoundError` | cwd pitfalls, case mismatches, similarly named files |
| `Cannot find module` (JS) | Close filenames, case-sensitivity, `package.json` vs. not installed |
| `undefined reference` (C/C++) | Where the symbol is defined, whether the build files mention that file, missing `-lm`/`-lpthread`… |
| `No such file` header, `implicit declaration` | Header location → `-I` flag or the correct `#include` |
| Syntax errors | Reproduces with `ast`, flags missing colons and unbalanced brackets |
| Anything else | Finds where the error **message text is raised** and which named symbols appear in it |

Each suggestion is tagged `[high]`, `[medium]` or `[low]` so you know how much to trust it.

**Optional last resort:** `mole fix ... --llm` prints a compact, paste-ready prompt (the error, the failing file, neighbour signatures). It is only text printed to your terminal; mole never contacts a model.

## Open-source tools it leans on

mole reuses proven tools instead of reinventing them, and works without them:

| Tool | Used for | If missing |
|---|---|---|
| Python `ast` | Exact parsing of Python: symbols, signatures, "returns None?" checks | n/a (stdlib) |
| Python `difflib` | "Did you mean…" matching (same algorithm family as `git`/`diff` tooling) | n/a (stdlib) |
| `git` | `blame` for the failing line, recent commits for the file | skipped |
| `ruff` (or `pyflakes`) | Lint of the implicated Python file | skipped, with a tip |
| `ripgrep` | Searching build/dependency files (Makefile, CMake, package.json…) | pure-Python scan |

**Efficiency:** analysis results are cached per file by SHA-256 in `~/.cache/mole/` (outside your project). On a 486-file / 1.5M-token tree (pip), a repeat `mole map` dropped from ~1.5 s to ~0.2 s. Use `--no-cache` to force a full re-analysis.

## Terminal UI: `mole tui`

A LazyVim-style interface for reading a codebase: keyboard-first, `<space>` leader with a **which-key** popup, a **Telescope-style** fuzzy finder with live preview, an **explorer** sidebar, an **outline** sidebar, a **bufferline**, a **statusline**, **notifications** for live changes, and **go to definition / references / hover** powered by mole's own index. Plain `curses`: no dependencies, works over SSH, mouse supported. Tokyo-night colours; add `--nerd-font` (or `MOLE_NERD_FONT=1`) for icons.

```bash
mole tui                         # the whole thing, live-updating
mole tui --since "2 years ago"   # history window for Hotspots
mole tui --no-watch              # static
```

![Dashboard](docs/screenshots/01-dashboard.png)

Press **`<space>`** and the which-key popup shows what's available. Nothing to memorise:

![which-key](docs/screenshots/02-which-key.png)

**Find anything** with the Telescope-style finder (`<space><space>` files, `<space>/` live grep, `<space>ss` symbols, `<space>fp` parts, `<space>fr` recent, `<space>:` command palette). Fuzzy matching is fzf-like: contiguous runs, word boundaries and filename hits score higher, matched letters are highlighted, and the right side previews the file with syntax colours.

![Find files](docs/screenshots/04-telescope-files.png)
![Live grep](docs/screenshots/05-live-grep.png)

**Read code in an editor-like buffer**: syntax highlighting, line numbers, git signs (added/changed/deleted lines vs `HEAD`), indent guides, breadcrumbs, sticky context (the enclosing definition stays pinned at the top), in-file search with highlighting, an explorer (`<space>e`) and a symbol outline (`<space>co`). Vim motions work: `h j k l w b 0 $ gg G Ctrl-d/u {` `}` `[[` `]]` `/ n N *`.

![Editor](docs/screenshots/07-editor.png)

**Code intelligence without an LSP**: `gd` go to definition (receiver-aware: `self.foo()` prefers a method in the same file), `gr` references, `K` hover (signature, doc, location, reference count), `Ctrl-o` jump back, `<space>ci` blast radius, `<space>cp` write a context pack.

![Hover](docs/screenshots/09-hover.png)
![Go to definition](docs/screenshots/10-goto-definition.png)

**Pages** for the big picture: Parts, Hotspots, Architecture and Changes (`<space>gp/gh/ga/gc`). Enter opens the item. Click, scroll and tab-click work with the mouse.

![Hotspots](docs/screenshots/11-hotspots.png)
![Architecture](docs/screenshots/12-architecture.png)

**Command line** (`:`) opens as a floating popup like noice.nvim: `:e name` (fuzzy open), `:42` (go to line), `:grep text`, `:sym name`, `:impact`, `:parts`, `:hot`, `:arch`, `:changes`, `:bd`, `:q`, `:noh`.

![Cmdline](docs/screenshots/08-cmdline.png)
![Command palette](docs/screenshots/15-command-palette.png)

### Diagnostics (Trouble-style)

mole turns its own analysis into editor-style diagnostics (computed in a background thread, so the UI never waits):

| Source | Severity | What it flags |
|---|---|---|
| `cycle` | warn | the file sits in a **runtime** dependency cycle (imports under `TYPE_CHECKING`, TypeScript `import type`, and function-level/lazy imports are *excluded*: they don't run at import time) |
| `import` | warn | an import points at a module that doesn't exist in the project (e.g. `from .missing import x`), reported on the import line |
| `long` / `complexity` | warn / info | functions ≥ 80 lines (warn ≥ 120), or with ≥ 25 branches |
| `dead` | hint | definitions nothing else mentions (candidates; dynamic use is invisible) |
| `todo` | info / warn | `TODO` (info), `FIXME` `BUG` `HACK` `XXX` (warn), `NOTE` (hint) |
| `untested` | info | an important file no test reaches within 3 hops |

In a buffer you get a severity letter in the gutter, **inline virtual text**, counts in the statusline (`W9 I2`), `]d` / `[d` to jump, `<space>cl` for the line's details, and the project-wide lists `<space>xx` (all), `<space>xX` (this file), `<space>xt` (todos), `<space>xc` (cycles), `<space>xd` (dead code), `<space>xg` (test gaps). On the CLI: `mole diagnostics`, `mole todo`, `mole gaps`.

![Diagnostics list](docs/screenshots/17-diagnostics-picker.png)
![Diagnostics in the buffer](docs/screenshots/18-diagnostics-buffer.png)

### Call hierarchy

`<space>cc` on any function or class lists its **callers (←)** and **callees (→)**; Enter jumps there. It is receiver-aware: `self.step()` resolves to the method, a bare `step()` to the function, and `obj.step()` to a method, so same-named definitions don't get mixed up. CLI: `mole calls make_response --depth 2`.

![Call hierarchy](docs/screenshots/19-call-hierarchy.png)

### Colorschemes, sessions, config

`<space>uC` (or `:colorscheme name`) opens a picker that **previews each theme live across the whole UI**; Enter keeps it, Esc reverts. Built in: `tokyonight` (default), `tokyonight-storm`, `tokyonight-day` (light), `catppuccin`, `gruvbox`, `nord`, `dracula`, `rose-pine`. The choice is saved to `~/.config/mole/config.json`; `mole tui --theme nord` overrides it for one run.

![Colorscheme picker](docs/screenshots/20-colorscheme-picker.png)
![Light theme](docs/screenshots/22-theme-light.png)

Open buffers, cursor positions, explorer state and the last page are **restored next time you open the same project** (stored in `~/.cache/mole`, never in the project). `--no-session` disables it. Wide (CJK) characters are measured in terminal cells so columns, cursor and search highlights stay aligned. Git hunks: `]c` / `[c` jump between changed regions (the gutter shows added/changed/deleted lines).

### Keys

| Key | Action |
|---|---|
| `<space><space>` · `<space>ff` | find files |
| `<space>/` · `<space>sg` · `<space>sw` | live grep · grep word under cursor |
| `<space>ss` · `<space>fp` · `<space>fr` · `<space>fb` · `<space>fh` | symbols · parts · recent · buffers · hotspot files |
| `<space>:` · `<space>sk` | command palette (all keymaps and commands) |
| `<space>e` · `<space>co` | explorer · outline |
| `gd` · `gr` · `K` · `Ctrl-o` | definition · references · hover · jump back |
| `<space>cd` `cr` `ci` `cp` `ck` | same, plus impact and context pack |
| `H` `L` · `<space>bd` `bo` `bb` | previous/next buffer · close · close others · switch |
| `]d` `[d` · `]c` `[c` | next/previous diagnostic · next/previous git hunk |
| `<space>xx` `xX` `xt` `xc` `xd` `xg` · `<space>cl` | diagnostics: project · file · todos · cycles · dead code · test gaps · this line |
| `<space>cc` · `<space>uC` | call hierarchy · colorscheme |
| `<space>gp` `gh` `ga` `gc` `gd` | Parts · Hotspots · Architecture · Changes · Dashboard |
| `<space>uw` `ur` `un` `ul` | toggle watching · refresh now · dismiss notifications · line numbers |
| `Tab` | move focus between explorer / editor / outline |
| `/` `n` `N` `*` | search in file · next · previous · word under cursor |
| `zz` `zt` `zb` · `[[` `]]` | scroll cursor line to centre/top/bottom · previous/next definition |
| `q` · `<space>qq` | close buffer (or quit from a page) · quit |

On the dashboard, the single letters shown (`f`, `g`, `s`, `p`, `h`, `a`, `c`, `e`, `r`, `:`, `q`) work too.

## Live watching: `mole watch`

`mole watch` (and the TUI by default) polls a cheap fingerprint of the tree (one `stat` per source file), waits for editors/git to finish writing, then rebuilds. Rebuilds reuse the per-file cache, so only changed files are re-parsed. Each change is turned into a **diff of the map**, not just a list of files:

```bash
mole watch                 # print what changed, live
mole watch --write         # also keep .mole/ (cards, packs, explorer.html) up to date
mole watch --interval 0.5
```

![mole watch](docs/screenshots/16-watch-cli.png)

For every change you get: files added/modified/removed with **symbols added/removed**, **imports added/removed**, line delta, the parts touched, the **blast radius and tests to run**, and a loud warning when you **create a new dependency cycle** (or a note when you fix one).

In the TUI the same events arrive in the background as an nvim-notify-style notification (top right), open buffers refresh in place (a ● marks a tab that changed on disk), the explorer updates, and the **Changes** page (`<space>gc`) keeps the full history.

![Live notification](docs/screenshots/13-live-notification.png)
![Live changes](docs/screenshots/14-live-changes.png)

Notes: watching is polling-based (portable, stdlib-only); on trees with tens of thousands of files raise `--interval`. A failed rebuild is reported and the watcher keeps running. The screenshots in `docs/` are made by `scripts/screenshot.py`, which drives the real program in a pseudo-terminal and renders its screen (dev-only deps: `pyte`, `pillow`).

## Advanced analysis (architecture & risk)

Everything below is deterministic and local. Git-based commands need a git repository.

```bash
mole impact lib/utils.js        # what breaks if I change this? (also works on a symbol name)
mole review                     # I have local changes: what is the risk and which tests matter?
mole review main..HEAD          # same, for a branch
mole arch                       # layers + cycles
mole hotspots --since "6 months ago"
mole coupling
mole dead
mole callers connect
mole split --history            # let git co-change history shape the parts
```

| Command | How it works |
|---|---|
| `impact` | Reverse BFS over the dependency graph (up to `--depth` hops). For a symbol, seeds are its definitions plus every file that mentions it. Tests = dependents matching test patterns + tests named after the files. Risk grows with the number of dependents and the importance (PageRank) of the seeds. |
| `review` | `git diff --name-only <ref>` + untracked files → blast radius (3 hops) → tests. Flags: touches high-importance files, ≥20 dependents, spans ≥3 parts, no related tests, file sits inside a dependency cycle. |
| `arch` | Tarjan strongly-connected components for file and part cycles; parts are layered by longest path in the condensed DAG (L0 = nothing depends on it, last layer = foundations). For each file cycle it names the lowest-weight edge, usually the cheapest to cut. |
| `hotspots` | Per file: branch-keyword count + size (complexity) × commits in the period (git) × importance. Classic "complex code that keeps changing". Falls back to complexity-only outside git. |
| `coupling` | From the last 800 commits (huge commits ignored): pairs changed together ≥ N times with ≥40% confidence and **no import between them**. These are dependencies the code doesn't declare. |
| `dead` | Top-level functions/classes whose name appears nowhere else and only once in their own file. **Candidates only**: reflection, decorators, plugin registries and public library APIs are invisible to static analysis. |
| `callers` | Word-boundary search prefiltered by a per-file identifier set, grouped by part. |

## Interactive explorer

`mole explore` (also written by `mole split` as `.mole/explorer.html`) produces **one self-contained HTML file**, no network, no libraries: a force-directed graph of parts (size = tokens, arrows = "depends on"), zoom/pan, search that dims non-matching parts, and a side card per part (keywords, dependencies, files in reading order with their symbols, the exact `mole pack` command). Works in light and dark mode. Data is embedded as JSON with `</` escaped, so odd file contents can't break out of the page.

## Performance

Measured on one CPU core (more cores are used automatically for large trees):

| Tree | Files | ~Tokens | Cold | Warm (cached) |
|---|---:|---:|---:|---:|
| express (JS) | 142 | 141k | 0.2 s | – |
| hiredis (C) | 54 | 155k | 0.15 s | – |
| ripgrep (Rust) | 110 | 506k | 0.45 s | – |
| CPython stdlib (Python) | 566 | 2.4M | 2.7 s | **0.6 s** |

How:

- **Per-file cache** keyed by SHA-256 in `~/.cache/mole/` (outside your project). Only changed files are re-analysed.
- **Parallel analysis** with a process pool when there are ≥ 200 files and more than one CPU (`-j N` to force). Serial fallback if the environment forbids processes.
- **One combined regex per language** instead of N patterns per line; brace matching and tokenising run in C via `re`.
- **Threaded file loading**, and an **O(E log n)** partition-merge step (group-level adjacency + heap) instead of pairwise scans.
- **Optional `universal-ctags`**: if installed, symbols for all non-Python files come from one batched C-speed call.
- Memoised identifier splitting; deterministic output (same input → same parts).

## How it stays smart

All of this is deterministic, local, and explainable:

- **Runtime-aware cycles**: type-only (`TYPE_CHECKING`, `import type`) and function-level imports are tracked separately, so a "cycle" is one that can actually bite at import time.
- **PageRank** over the dependency graph decides which files are central: reading order inside a part, "hub" roles, and the fallback entry points when none are detected.
- **Cross-reference edges** recover structure that imports can't express (see above).
- **Keywords per part** via TF-IDF over path, symbol and doc terms (camelCase/snake_case aware), shown in `map`, cards and the index.
- **`mole search`** ranks files and parts with BM25 plus symbol-name matches, weighted by importance.
- **Nesting + ranges** for every language, so a "class" knows its methods and the tool can slice a file by symbol.
- **Subproject detection** (`package.json`, `Cargo.toml`, `go.mod`, `pom.xml`, `CMakeLists.txt`, `mix.exs`, …) shown in the index.
- **Generated and vendored code is skipped by default** (`DO NOT EDIT`/`@generated`/`Code generated` headers; `vendor/`, `third_party/`, `Pods/` …). Use `--include-generated` / `--include-vendored` to analyse it.
- `mole fix` additionally flags **uncommitted changes near the failing line** (`git diff`) as the likely culprit.

## Huge files: read by symbol

mole never edits files, so a 4,000-line file can't be split on disk. Instead it lets you read it in slices *with context*:

```bash
mole outline crates/printer/src/standard.rs          # symbols, line ranges, sizes (◀ big)
mole focus  crates/printer/src/standard.rs:StandardBuilder   # just that symbol…
mole focus  big.c:L1200-1350                                  # …or any line range
```

The output is the slice (numbered) plus **signatures of every project definition it references**, so the slice is understandable on its own. Part cards also list "Big definitions" with the exact `focus` command to run.

## How it works

```mermaid
flowchart LR
  A[scan<br/>.gitignore aware<br/>read-only] --> B[analyze<br/>Python: ast<br/>others: regex]
  B --> C[resolve imports<br/>file → file graph]
  C --> D[partition]
  D --> E[annotate<br/>purpose · entries · links]
  E --> F[render<br/>cards · packs · index]
```

**Partitioning ("follow the folders, then follow the wires").**

1. Recursively split along the directory tree until each group fits `--max-tokens`. Directory structure is the best free signal of intent.
2. A directory that is still too large is clustered on the **dependency graph** (deterministic label propagation); oversized clusters are chunked in BFS order from the most central files, so tightly coupled files stay together.
3. Groups under `--min-tokens` are merged into the neighbour they are most connected to (edge weight + shared directory depth), capped at 1.3× the target size.

Output is deterministic: same code in, same parts out.

**Import resolution** is per-language: Python dotted and relative imports (including package roots and `src/` layouts), JS/TS relative paths + extension/`index` probing + `@/` aliases, C/C++ `#include "..."` plus `.c`↔`.h` pairing, Go package directories, Rust `mod`/`use crate::`, Java/Kotlin class paths, Zig `@import`.

**Token counts** are an estimate (characters ÷ 4). Good enough for sizing; not a tokenizer.

## The safety guarantees

- Source files are opened **read-only**. mole has no code path that writes, renames, moves or deletes them.
- Output goes to one folder (default `.mole/`). If you point `-o` at a non-empty folder that is not a mole folder, mole **refuses**.
- Re-running `split` only replaces mole's own cards and packs.
- Packs embed your source **byte-for-byte**; stubs are labelled as stubs.
- `mole verify` re-hashes everything so you can *prove* the repo is unchanged and the map still matches.
- Symlinks, binaries, minified/generated files and files over `--max-file-kb` are skipped and counted.

Add `.mole/` to your `.gitignore`.

## Using mole with an LLM

Pasting a whole repo into a model loses the plot. Instead:

```bash
mole order                              # pick a part
mole pack p07 --budget 12000 -o p07.txt # fits a context window, neighbours as signatures
```

Paste `p07.txt` and ask your question. The pack tells the model what the rest of the system looks like and what it depends on, which is what keeps answers grounded. For a single file, use `mole focus path/to/file`.

## Language support

mole works on **any text source tree**. Three tiers, chosen automatically:

| Tier | Languages | What you get |
|---|---|---|
| **Deep** | Python (real `ast`), JavaScript/TypeScript/Vue/Svelte, C/C++/Objective-C/CUDA, Go, Rust, Java, Kotlin | Exact-as-possible import resolution (see below), symbols, signatures, docstrings, entry points |
| **Tuned** | C#, Scala, Groovy, Ruby, PHP, Swift, Dart, Lua, Zig, Haskell, OCaml, F#, Elixir, Erlang, Clojure, Lisp/Scheme, R, Perl, Julia, Fortran, SQL, Protobuf, Solidity, Terraform, PowerShell, Shell, GraphQL, Elm, Nim, Verilog/VHDL, Assembly | Language-specific symbol + import rules; imports resolved by a generic path/namespace resolver |
| **Universal** | Anything else with a recognised extension, or any language when `universal-ctags` is installed (`--engine auto`, 130+ languages) | Keyword-driven extraction (`fn/func/def/class/struct/module/…`), cross-reference edges |

For every language, mole also computes **where each definition ends** (brace matching that ignores strings/comments, or indentation/`end` for others) and recovers **class → method nesting** without a parser.

**Import resolution details:**

- **Python**: absolute, relative, packages, `src/` layouts, packages-as-root, and `importlib.import_module("pkg.mod")` string literals.
- **JS/TS**: relative paths, `index` files, `.js`→`.ts`, `@/` aliases, and **`tsconfig.json`/`jsconfig.json` `paths` + `baseUrl`** (comments and trailing commas tolerated).
- **C/C++**: `#include "…"` (closest match wins), `.c`↔`.h` pairing.
- **Go**: package directories, with **`go.mod` module paths**.
- **Rust**: `mod x;`, `use crate::…`, and **Cargo workspace crates** (`use my_core::thing::t`).
- **Everything else**: path/namespace matching (`require_relative`, `alias MyApp.Repo`, `import Lib`, `use App\Models\User` …), case-insensitive where the language is.
- **Cross-references** cover what imports can't: a file that *uses* a name defined in exactly one other file depends on it. For languages without a resolver these become real dependencies; for the others they only influence clustering.

## Configuration

Create a `.moleignore` in the project root (same syntax as `.gitignore`). `.gitignore` is honoured automatically. Built-in skips: `.git`, `node_modules`, `venv`, `dist`, `build`, `target`, `vendor`, `third_party`, caches.

```gitignore
# .moleignore
tests/fixtures/
*.generated.ts
```

Tuning part size: smaller `--max-tokens` → more, finer parts; larger → fewer, coarser parts.

## Limitations (honest version)

Addressed since v0.2: huge single files (symbol-level `focus`), vendored/generated code, `tsconfig` aliases, Cargo workspaces, `go.mod`, dynamic Python imports with string literals, unsupported languages (universal extractor + ctags), parallelism.

Still true:

- Analysis is **static**. Truly dynamic behaviour (computed `require(x)`, reflection, DI containers, macros that generate code, build-system include paths) is approximated by cross-references, not understood.
- Without `universal-ctags`, non-Python symbols come from regexes, not parsers. Unusual formatting can be missed; with ctags you get proper parsing for 130+ languages. (The ctags integration is tested against its documented JSON format; I have not benchmarked every ctags version.)
- Cross-references are name-based: a unique, long-ish name is a strong signal; a name that is also a standard-library name can create a false weak edge. They are weighted low and ignored for tiny names/very common words.
- A single file larger than `--max-tokens` is its own part (read it with `outline`/`focus`).
- Part *names* and *purposes* are derived from paths, comments, symbols and TF-IDF keywords. They are strong hints, not truth.
- Python files that don't parse fall back to the regex extractor.
- Languages not in the extension table are ignored (open an issue/PR: it is one line in `scanner.py`).

## FAQ

**Does it use AI / the network?** No. Everything is local and deterministic. `--llm` only *prints* a prompt for you to use elsewhere if you want to.

**Will `mole fix` change my code?** Never. It prints suggested edits; you apply them.

**Where is the cache?** `~/.cache/mole/` (or `$XDG_CACHE_HOME/mole`). Safe to delete anytime.

**Will it change my project?** No. See [the guarantees](#the-safety-guarantees).

**Why parts instead of "one file at a time"?** Files are too small to carry meaning on their own; whole repos are too big. Parts are the middle layer where a human can hold the picture.

**It put two unrelated things together.** Lower `--max-tokens` or `--min-tokens`, or add a `.moleignore`.

## Contributing

```bash
pip install -e . pytest
pytest
```

Good first PRs: more languages (one line in `scanner.py` + optional rules in `analyzer.py`), more `fix` rules (open an issue with the error text), tree-sitter backend (optional extra), `tsconfig` path aliases, Cargo workspace crates, `go.mod` module-path resolution, an HTML/TUI browser for `.mole/`.

## License

MIT. See [LICENSE](LICENSE).
