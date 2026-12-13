import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from mole.cli import main
from mole.core import build_project


def make_project(root: Path):
    (root / "app").mkdir()
    (root / "app/__init__.py").write_text("")
    (root / "app/main.py").write_text(
        '"""Entry."""\nfrom app import db, util\n\ndef run():\n    return db.connect()\n\nif __name__ == "__main__":\n    run()\n')
    (root / "app/db.py").write_text('"""Database."""\nfrom . import util\n\nclass Conn:\n    def open(self, url: str) -> None: ...\n\ndef connect():\n    return Conn()\n')
    (root / "app/util.py").write_text("def helper(x):\n    return x\n")
    (root / "web").mkdir()
    (root / "web/index.js").write_text("import { a } from './a.js';\nexport function start() { return a(); }\n")
    (root / "web/a.js").write_text("export const a = () => 1;\n")
    (root / "core.c").write_text('#include "core.h"\nint add(int a, int b) { return a + b; }\n')
    (root / "core.h").write_text("int add(int a, int b);\n")
    (root / "node_modules").mkdir()
    (root / "node_modules/skip.js").write_text("x")


def snapshot(root: Path):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def proj_dir(tmp_path):
    make_project(tmp_path)
    return tmp_path


def test_resolves_imports(proj_dir):
    proj = build_project(str(proj_dir), max_tokens=50, min_tokens=1)
    assert "app/db.py" in proj.files["app/main.py"].deps
    assert "app/util.py" in proj.files["app/db.py"].deps          # relative import
    assert "web/a.js" in proj.files["web/index.js"].deps
    assert "core.h" in proj.files["core.c"].deps
    assert "node_modules/skip.js" not in proj.files


def test_every_file_in_exactly_one_part(proj_dir):
    proj = build_project(str(proj_dir), max_tokens=30, min_tokens=1)
    covered = [f for p in proj.parts for f in p.files]
    assert sorted(covered) == sorted(proj.files)
    assert len(covered) == len(set(covered))


def test_entry_and_symbols(proj_dir):
    proj = build_project(str(proj_dir))
    assert proj.files["app/main.py"].entry
    names = {s.name for s in proj.files["app/db.py"].symbols}
    assert {"Conn", "open", "connect"} <= names


def test_split_is_read_only_and_verifiable(proj_dir, tmp_path_factory, capsys):
    before = snapshot(proj_dir)
    out = tmp_path_factory.mktemp("out")
    main(["split", str(proj_dir), "-o", str(out), "--no-color"])
    assert snapshot(proj_dir) == before                      # source untouched
    assert (out / "INDEX.md").exists() and (out / "manifest.json").exists()
    main(["verify", str(proj_dir), "-o", str(out)])
    (proj_dir / "app/util.py").write_text("changed")
    with pytest.raises(SystemExit):
        main(["verify", str(proj_dir), "-o", str(out)])


def test_refuses_foreign_folder(proj_dir, tmp_path_factory):
    foreign = tmp_path_factory.mktemp("foreign")
    (foreign / "precious.txt").write_text("keep me")
    with pytest.raises(SystemExit):
        main(["split", str(proj_dir), "-o", str(foreign)])
    assert (foreign / "precious.txt").read_text() == "keep me"


def test_pack_budget_degrades_to_stubs(proj_dir, capsys):
    proj = build_project(str(proj_dir), max_tokens=100000)
    pid = proj.part_of["app/main.py"]
    main(["pack", pid, "-C", str(proj_dir), "--budget", "120", "--max-tokens", "100000"])
    out = capsys.readouterr().out
    assert "STUB" in out or "FULL" in out
    assert "WHERE THIS PART FITS" in out


def test_cli_entrypoint_runs(proj_dir):
    r = subprocess.run([sys.executable, "-m", "mole", "map", str(proj_dir), "--no-color"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "parts" in r.stdout


# ───────────── fix / promote / cache ─────────────

@pytest.fixture
def buggy(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/__init__.py").write_text("")
    (tmp_path / "app/util.py").write_text(
        "def helper(x):\n    return x\n\ndef no_return(x):\n    y = x\n\nclass Conn:\n    def open(self):\n        return 1\n")
    (tmp_path / "app/main.py").write_text(
        "from app.util import no_return\n\ndef go():\n    return helpr(4)\n\ndef run():\n    r = no_return(1)\n    return r.bit_length()\n")
    (tmp_path / "native").mkdir()
    (tmp_path / "native/a.c").write_text("int add(int a, int b) { return a + b; }\n")
    return tmp_path


def fix(root, text, **kw):
    from mole.fix import fix_report
    proj = build_project(str(root), use_cache=False)
    return fix_report(proj, text, use_git=False, use_lint=False)[0]


def test_fix_parses_frames_and_suggests_typo(buggy):
    rep = fix(buggy, 'Traceback (most recent call last):\n  File "%s/app/main.py", line 4, in go\n'
                     "    return helpr(4)\nNameError: name 'helpr' is not defined" % buggy)
    assert "app/main.py:4" in rep and "`helpr` → `helper`" in rep and "+ return helper(4)" in rep


def test_fix_none_return_detected(buggy):
    rep = fix(buggy, 'File "app/main.py", line 8, in run\nAttributeError: \'NoneType\' object has no attribute \'bit_length\'')
    assert "never returns a value" in rep


def test_fix_attr_typo_and_links(buggy):
    assert "did you mean `open`" in fix(buggy, "AttributeError: 'Conn' object has no attribute 'opne'")
    assert "native/a.c" in fix(buggy, "undefined reference to `add'")


def test_fix_import_hint_for_missing_import(buggy):
    rep = fix(buggy, 'File "app/main.py", line 4, in go\nNameError: name \'helper\' is not defined')
    assert "from app.util import helper" in rep


def test_fix_never_modifies_source(buggy):
    before = snapshot(buggy)
    fix(buggy, "NameError: name 'helpr' is not defined")
    assert snapshot(buggy) == before


def test_cache_roundtrip(buggy, monkeypatch, tmp_path_factory):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("cache")))
    a = build_project(str(buggy))
    b = build_project(str(buggy))
    assert {p: [s.name for s in f.symbols] for p, f in a.files.items()} == \
           {p: [s.name for s in f.symbols] for p, f in b.files.items()}
    assert not any((buggy / ".mole").glob("*"))                # cache never touches the project


def test_promote_flow(buggy, tmp_path_factory, capsys):
    out = tmp_path_factory.mktemp("m")
    main(["split", str(buggy), "-o", str(out), "--no-cache"])
    with pytest.raises(SystemExit):                              # stale map is refused
        (buggy / "app/util.py").write_text("def helper(x):\n    return x + 1\n")
        main(["promote", str(buggy), "-o", str(out)])
    main(["split", str(buggy), "-o", str(out), "--no-cache"])
    before = snapshot(buggy)
    main(["promote", str(buggy), "-o", str(out), "-n"])          # dry run writes nothing
    assert snapshot(buggy) == before
    main(["promote", str(buggy), "-o", str(out)])
    assert (buggy / "mole-map/INDEX.md").exists()
    main(["promote", str(buggy), "-o", str(out)])                # re-promote replaces, with backup
    assert (out / "backup").exists()


def test_promote_refuses_to_clobber_foreign_files(buggy, tmp_path_factory):
    out = tmp_path_factory.mktemp("m")
    main(["split", str(buggy), "-o", str(out), "--no-cache"])
    (buggy / "mole-map").mkdir()
    (buggy / "mole-map/INDEX.md").write_text("mine")
    with pytest.raises(SystemExit):
        main(["promote", str(buggy), "-o", str(out)])
    assert (buggy / "mole-map/INDEX.md").read_text() == "mine"


# ───────────── universality / intelligence / performance ─────────────

def write(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def test_many_languages_symbols_and_ranges(tmp_path):
    write(tmp_path, {
        "a.hs": "module Main where\nimport Lib\nmain :: IO ()\nmain = print 1\n",
        "b.ex": "defmodule A.B do\n  def go(x), do: x\nend\n",
        "c.rb": "class Foo\n  def bar\n    1\n  end\nend\n",
        "d.php": "<?php\nnamespace App;\nclass Ctl {\n  public function show() {\n    return 1;\n  }\n}\n",
        "e.java": 'public class Main {\n  public static void main(String[] a) {\n    String s = "}";\n  }\n  public int x() {\n    return 1;\n  }\n}\n',
        "f.rs": "struct S;\nimpl S {\n    pub fn go(&self) {\n        let c = '}';\n    }\n}\nfn main() {}\n",
        "g.zz": "nothing here\n",
    })
    proj = build_project(str(tmp_path), use_cache=False)
    sym = lambda p: {(s.name, s.parent): (s.line, s.end) for s in proj.files[p].symbols}
    assert ("main", "") in sym("a.hs") and ("go", "A.B") in sym("b.ex")
    assert sym("c.rb")[("bar", "Foo")] == (2, 4)
    assert sym("d.php")[("show", "Ctl")] == (4, 6)
    assert sym("e.java")[("x", "Main")] == (5, 7)               # the "}" inside the string did not confuse it
    assert sym("f.rs")[("go", "S")] == (3, 5)                    # the '}' char literal neither
    assert proj.files["a.hs"].entry and proj.files["e.java"].entry and proj.files["f.rs"].entry
    assert "g.zz" not in proj.files                              # unknown extensions are ignored, not crashed on


def test_generic_resolver_and_cross_references(tmp_path):
    write(tmp_path, {
        "ruby/store.rb": "class SessionStore\n  def fetch(id)\n  end\nend\n",
        "ruby/web.rb": "require_relative 'store'\nclass Web\nend\n",
        "ex/repo.ex": "defmodule MyApp.Repo do\n  def insert_row(r), do: r\nend\n",
        "ex/svc.ex": "defmodule MyApp.Svc do\n  alias MyApp.Repo\n  def save(x), do: Repo.insert_row(x)\nend\n",
        "lua/util.lua": "function normalize_user(u) return u end\n",
        "lua/app.lua": "function start_server(p)\n  return normalize_user(p)\nend\n",   # no import at all
    })
    proj = build_project(str(tmp_path), use_cache=False)
    assert "ruby/store.rb" in proj.files["ruby/web.rb"].deps
    assert "ex/repo.ex" in proj.files["ex/svc.ex"].deps          # case-insensitive dotted module → path
    assert "lua/util.lua" in proj.files["lua/app.lua"].deps      # found purely by cross-reference


def test_config_aware_resolution(tmp_path):
    write(tmp_path, {
        "tsconfig.json": '{ /* c */ "compilerOptions": { "baseUrl": ".", "paths": { "@lib/*": ["src/lib/*"] } } }',
        "src/lib/a.ts": "export const a = 1;\n",
        "src/main.ts": "import { a } from '@lib/a';\n",
        "go.mod": "module example.com/m\n\ngo 1.21\n",
        "internal/store/s.go": "package store\nfunc Open() {}\n",
        "cmd/main.go": 'package main\nimport "example.com/m/internal/store"\nfunc main() { store.Open() }\n',
        "crates/core/Cargo.toml": '[package]\nname = "my-core"\n',
        "crates/core/src/lib.rs": "pub mod thing;\n",
        "crates/core/src/thing.rs": "pub fn t() {}\n",
        "crates/app/Cargo.toml": '[package]\nname = "app"\n',
        "crates/app/src/main.rs": "use my_core::thing::t;\nfn main() { t(); }\n",
    })
    proj = build_project(str(tmp_path), use_cache=False)
    assert "src/lib/a.ts" in proj.files["src/main.ts"].deps                  # tsconfig alias
    assert "internal/store/s.go" in proj.files["cmd/main.go"].deps           # go.mod module path
    assert "crates/core/src/thing.rs" in proj.files["crates/app/src/main.rs"].deps   # cargo workspace


def test_generated_and_vendored_are_skipped_by_default(tmp_path):
    write(tmp_path, {
        "real.py": "def a():\n    pass\n",
        "gen.py": "# Code generated by protoc. DO NOT EDIT.\ndef b():\n    pass\n",
        "vendor/lib.py": "def c():\n    pass\n",
    })
    assert set(build_project(str(tmp_path), use_cache=False).files) == {"real.py"}
    both = build_project(str(tmp_path), use_cache=False, include_vendored=True, include_generated=True)
    assert set(both.files) == {"real.py", "gen.py", "vendor/lib.py"}


def test_parallel_matches_serial(tmp_path):
    write(tmp_path, {f"m{i}.py": f"import m{(i + 1) % 250}\n\ndef f{i}(x):\n    return x\n" for i in range(250)})
    a = build_project(str(tmp_path), use_cache=False, jobs=1)
    b = build_project(str(tmp_path), use_cache=False, jobs=2)
    key = lambda p: {k: ([s.name for s in f.symbols], sorted(f.deps)) for k, f in p.files.items()}
    assert key(a) == key(b)


def test_search_outline_and_symbol_focus(tmp_path, capsys):
    body = "".join(f"    x{i} = {i}\n" for i in range(5))
    write(tmp_path, {
        "auth/session.py": f"def create_session(user):\n{body}    return helper(user)\n\ndef destroy_session(s):\n    return s\n",
        "auth/util.py": "def helper(u):\n    return u\n",
        "billing/invoice.py": "def make_invoice(order):\n    return order\n",
    })
    from mole.search import search
    proj = build_project(str(tmp_path), use_cache=False)
    hits, _ = search(proj, "session")
    assert hits[0][1] == "auth/session.py"
    main(["outline", "auth/session.py", "-C", str(tmp_path), "--no-cache"])
    assert "create_session" in capsys.readouterr().out
    main(["focus", "auth/session.py:create_session", "-C", str(tmp_path), "--no-cache"])
    out = capsys.readouterr().out
    assert "return helper(user)" in out and "def helper(u)" in out    # body + referenced definition
    assert "def destroy_session" not in out                          # only that symbol's lines


def test_ctags_json_parsing():
    from mole.ctags import parse
    out = ('{"_type":"tag","name":"add","path":"a.c","pattern":"/^int add(int a)$/","line":3,"kind":"function","end":5}\n'
           '{"_type":"tag","name":"open","path":"a.cpp","line":9,"kind":"function","scope":"Conn","scopeKind":"class","signature":"(int)","end":12}\n'
           'garbage\n{"_type":"ptag","name":"x"}\n')
    r = parse(out)
    assert r["a.c"][0].name == "add" and r["a.c"][0].end == 5
    assert r["a.cpp"][0].kind == "method" and r["a.cpp"][0].parent == "Conn"


def test_merge_scales(tmp_path):
    write(tmp_path, {f"pkg{i % 40}/f{i}.py": f"def fn{i}():\n    return {i}\n" for i in range(1500)})
    import time
    t = time.time()
    proj = build_project(str(tmp_path), use_cache=False, max_tokens=300, min_tokens=100)
    assert time.time() - t < 20
    assert sorted(f for p in proj.parts for f in p.files) == sorted(proj.files)


# ───────────── advanced analysis ─────────────

def git(root, *args):
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "PATH": __import__("os").environ["PATH"], "HOME": str(root)}
    subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    write(tmp_path, {
        "core/db.py": "def connect():\n    return 1\n\ndef unused_helper_function():\n    return 2\n",
        "core/models.py": "from core.db import connect\n\nclass User:\n    pass\n\ndef load():\n    return connect()\n",
        "api/views.py": "from core.models import load\n\ndef index():\n    return load()\n",
        "tests/test_views.py": "from api.views import index\n\ndef test_index():\n    assert index() == 1\n",
        "a.py": "import b\n\ndef fa():\n    return b.fb()\n",
        "b.py": "import a\n\ndef fb():\n    return 1\n",
        "docs.py": "def doc_a():\n    return 1\n",
        "docs_b.py": "def doc_b():\n    return 1\n",
    })
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "init")
    for i in range(4):                                   # docs.py and docs_b.py always change together
        (tmp_path / "docs.py").write_text(f"def doc_a():\n    return {i}\n")
        (tmp_path / "docs_b.py").write_text(f"def doc_b():\n    return {i}\n")
        git(tmp_path, "commit", "-qam", f"c{i}")
    return tmp_path


def test_sccs_and_cycles(repo):
    from mole import analysis as an
    assert sorted(sorted(c) for c in an.sccs("abcd", {"a": "b", "b": "ca", "c": "d"}) if len(c) > 1) == [["a", "b"]]
    proj = build_project(str(repo), use_cache=False)
    assert [["a.py", "b.py"]] == an.file_cycles(proj)
    assert an.weakest_link(proj, ["a.py", "b.py"]) is not None


def test_impact_blast_radius_and_tests(repo):
    from mole import analysis as an
    proj = build_project(str(repo), use_cache=False)
    r = an.impact(proj, "core/db.py")
    assert {"core/models.py", "api/views.py", "tests/test_views.py"} <= set(r["dependents"])
    assert r["dependents"]["api/views.py"] == 2 and "tests/test_views.py" in r["tests"]
    s = an.impact(proj, "load")                           # by symbol
    assert s["kind"] == "symbol" and "api/views.py" in s["dependents"]


def test_dead_and_callers(repo):
    from mole import analysis as an
    proj = build_project(str(repo), use_cache=False)
    assert "unused_helper_function" in {s.name for _, _, s in an.dead_candidates(proj)}
    assert "connect" not in {s.name for _, _, s in an.dead_candidates(proj)}
    assert {p for p, _, _ in an.usages(proj, "connect")} == {"core/models.py"}


def test_hotspots_coupling_and_review(repo):
    from mole import analysis as an
    proj = build_project(str(repo), use_cache=False)
    rows, git_ok = an.hotspots(proj)
    assert git_ok and rows[0][1] in ("docs.py", "docs_b.py") or rows[0][2] >= 1
    coup = an.hidden_coupling(proj)
    assert any({a, b} == {"docs.py", "docs_b.py"} for _, _, a, b, _ in coup)
    (repo / "core/db.py").write_text("def connect():\n    return 42\n\ndef unused_helper_function():\n    return 2\n")
    r = an.review(proj, "HEAD")
    assert r["changed"] == ["core/db.py"] and "api/views.py" in r["reach"] and "tests/test_views.py" in r["tests"]


def test_history_flag_groups_cochanging_files(repo):
    proj = build_project(str(repo), use_cache=False, history=True, max_tokens=40, min_tokens=5)
    assert proj.part_of["docs.py"] == proj.part_of["docs_b.py"]


def test_layers_order(repo):
    from mole import analysis as an
    proj = build_project(str(repo), use_cache=False, max_tokens=30, min_tokens=1)
    lay, _ = an.layers(proj)
    flat = [p for layer in lay for p in layer]
    assert sorted(flat) == sorted(p.id for p in proj.parts)


def test_explorer_html_is_valid_and_safe(repo):
    import json, re
    from mole.explorer import render_explorer
    (repo / "evil.py").write_text('"""</script><img src=x onerror=alert(1)>"""\ndef evil():\n    return 1\n')
    html = render_explorer(build_project(str(repo), use_cache=False))
    blob = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S).group(1)
    data = json.loads(blob.replace("<\\/", "</"))
    assert data["parts"] and "</script>" not in blob


# ───────────── watch / diff / TUI ─────────────

def test_snapshot_diff_and_event(tmp_path):
    from mole.diffmap import diff_projects, diff_snapshots
    from mole.scanner import snapshot
    write(tmp_path, {"a.py": "import b\n\ndef fa():\n    return b.fb()\n", "b.py": "def fb():\n    return 1\n",
                     "tests/test_a.py": "import a\n\ndef test_a():\n    assert a.fa() == 1\n"})
    s1 = snapshot(tmp_path)
    old = build_project(str(tmp_path), use_cache=False)
    (tmp_path / "b.py").write_text("import a\n\ndef fb():\n    return 1\n\ndef extra():\n    return 2\n")   # adds import → cycle
    (tmp_path / "c.py").write_text("def fc():\n    pass\n")
    s2 = snapshot(tmp_path)
    ch = diff_snapshots(s1, s2)
    assert ch.modified == ["b.py"] and ch.added == ["c.py"] and not ch.removed
    ev = diff_projects(old, build_project(str(tmp_path), use_cache=False), ch)
    byp = {d.path: d for d in ev.files}
    assert "function extra" in byp["b.py"].sym_added and "a.py" in byp["b.py"].deps_added
    assert byp["c.py"].status == "added"
    assert ev.new_cycles == [["a.py", "b.py"]]
    assert "tests/test_a.py" in ev.tests and ev.blast >= 2


def test_watcher_detects_edits_and_deletions(tmp_path):
    import time
    from mole.watch import Watcher
    write(tmp_path, {"a.py": "def fa():\n    return 1\n", "b.py": "def fb():\n    return 2\n"})
    proj = build_project(str(tmp_path), use_cache=False)
    events = []
    w = Watcher(tmp_path, dict(use_cache=False), lambda ev, p: events.append((ev, p)), proj, interval=0.1, settle=0.05)
    w.start()
    try:
        time.sleep(0.3)
        (tmp_path / "a.py").write_text("def fa():\n    return 1\n\ndef fa2():\n    return 3\n")
        deadline = time.time() + 8
        while not events and time.time() < deadline:
            time.sleep(0.1)
        assert events and "function fa2" in events[0][0].files[0].sym_added
        (tmp_path / "b.py").unlink()
        deadline = time.time() + 8
        while len(events) < 2 and time.time() < deadline:
            time.sleep(0.1)
        assert len(events) >= 2 and events[1][0].files[0].status == "removed"
        assert "b.py" not in events[1][1].files
    finally:
        w.stop()
        w.join(3)
    assert not w.is_alive()


def tui_app(tmp_path):
    from mole.tui import App
    write(tmp_path, {
        "core/db.py": "def connect():\n    return 1\n\nclass Pool:\n    def get(self):\n        return connect()\n",
        "api/views.py": "from core.db import connect, Pool\n\ndef index():\n    return connect()\n\ndef other():\n    p = Pool()\n    return p.get()\n",
        "tests/test_views.py": "from api.views import index\n\ndef test_index():\n    assert index() == 1\n",
    })
    return App(build_project(str(tmp_path), use_cache=False))


def screen(app, h=34, w=120):
    from mole.tui import GridCanvas
    cv = GridCanvas(h, w)
    app.draw(cv)
    return cv.text()


def keys(app, text):
    for ch in text:
        app.handle(ord(ch))


def test_tui_dashboard_and_menu(tmp_path):
    app = tui_app(tmp_path)
    out = screen(app)
    assert "████" in out and "Find file" in out and "<space><space>" in out and "NORMAL" in out
    assert "mole loaded 3 files" in out
    app.handle(ord("p"))                                   # dashboard key → Parts page
    assert app.page == "parts" and "Files · reading order" in screen(app)


def test_tui_which_key_and_leader_sequences(tmp_path):
    app = tui_app(tmp_path)
    app.handle(ord(" "))
    out = screen(app)
    assert "<space>" in out and "+find" in out and "+code" in out and "+buffer" in out
    app.handle(ord("f"))
    out = screen(app)
    assert "+find" not in out.split("NORMAL")[0] or "Symbols" in out
    assert "Symbols" in out and "Recent files" in out and "Hotspot files" in out
    app.handle(ord("s"))                                   # <space>fs → symbols picker
    assert app.picker and app.picker.kind == "symbols"
    app.handle(27)
    keys(app, " gh")
    assert app.page == "hot"
    keys(app, " zy")                                       # unknown mapping is reported, not fatal
    assert "No mapping" in screen(app) and not app.pending


def test_tui_telescope_fuzzy_and_preview(tmp_path):
    app = tui_app(tmp_path)
    keys(app, " ")
    app.handle(ord(" "))                                   # <space><space> → find files
    assert app.picker.title == "Find Files"
    keys(app, "vws")
    out = screen(app)
    assert "api/views.py" in out and "Preview" in out and "def index" in out
    assert app.picker.current().path == "api/views.py"
    app.handle(10)
    assert app.cb and app.cb.path == "api/views.py" and "views.py" in screen(app)
    keys(app, " /")                                        # live grep
    keys(app, "connect")
    assert any(r[1].line for r in app.picker.results) and "api/views.py:4" in screen(app)
    app.handle(27)


def test_tui_buffer_syntax_motions_and_lsp_like_actions(tmp_path):
    from mole.tui import GridCanvas
    app = tui_app(tmp_path)
    app.open_buffer("api/views.py", 4)
    cv = GridCanvas(34, 120)
    app.draw(cv)
    row = next(y for y in range(34) if "def index" in cv.row(y))
    col = cv.row(row).index("def")
    assert cv.style_at(row, col).fg == 141                 # keyword = tokyonight magenta
    b = app.cb
    b.goto(3, b.lines[3].index("connect") + 1)             # on `connect(` in index()
    keys(app, "gd")                                        # go to definition (unique)
    assert app.cb.path == "core/db.py" and app.cb.line == 0
    app.handle(15)                                         # Ctrl-o back
    assert app.cb.path == "api/views.py" and app.cb.line == 3
    app.handle(ord("K"))
    assert "Hover" in screen(app) and "def connect" in screen(app)
    app.handle(27)
    keys(app, "gr")                                        # references picker
    assert app.picker and app.picker.title.startswith("References")
    app.handle(27)
    keys(app, ":2\n")
    assert app.cb.line == 1
    app.handle(ord("/")); keys(app, "Pool\n".replace("\n", ""))
    app.handle(10)
    assert app.cb.line == 6 and app.cb.pattern is not None
    keys(app, "[[")
    assert app.cb.line == 5                                # previous definition: def other()
    app.handle(ord("q"))                                   # q closes the buffer
    assert app.cb is None


def test_tui_tree_outline_tabs_and_mouse(tmp_path):
    app = tui_app(tmp_path)
    keys(app, " e")
    assert app.tree_open and app.focus == "tree" and "EXPLORER" in screen(app)
    rows = app.tree_rows()
    assert any(r[1] == "core" and r[3] for r in rows)
    app.open_buffer("core/db.py")
    assert "db.py" in screen(app) and any(r[2] == "core/db.py" for r in app.tree_rows())
    keys(app, " co")
    out = screen(app)
    assert "OUTLINE" in out and "Pool" in out and "connect" in out
    app.open_buffer("api/views.py")
    assert len(app.bufs) == 2
    app.handle(ord("H"))
    assert app.tab == 1
    app.draw(__import__("mole.tui", fromlist=["GridCanvas"]).GridCanvas(34, 120))
    tab_hit = next(h for h in app.hits if h[4] == "tab" and h[5] == 2)
    app.mouse(tab_hit[0], tab_hit[2] + 2, 4)               # click on the 2nd buffer tab
    assert app.tab == 2
    keys(app, " bd")
    assert len(app.bufs) == 1


def test_tui_cmdline_popup_notifications_and_live_update(tmp_path):
    from mole.diffmap import Change, diff_projects
    app = tui_app(tmp_path)
    app.handle(ord(":"))
    keys(app, "grep conn")
    assert "Cmdline" in screen(app)
    app.handle(10)
    assert app.picker.kind == "grep" and app.picker.query == "conn"
    app.handle(27)
    keys(app, ":nonsense\n".replace("\n", ""))
    app.handle(10)
    assert "Not an editor command" in screen(app)
    old = app.proj
    (tmp_path / "core/db.py").write_text("def connect():\n    return 1\n\ndef brand_new():\n    return 2\n")
    new = build_project(str(tmp_path), use_cache=False)
    ev = diff_projects(old, new, Change(modified=["core/db.py"]))
    app.on_event(ev, new)
    assert app.tick() and app.proj is new
    out = screen(app)
    assert "mole watch" in out and "1 file changed" in out and "brand_new" in out
    app.handle(ord(" ")); keys(app, "gc")
    assert app.page == "changes" and "function brand_new" in screen(app)
    keys(app, " un")
    assert not app.notifs


def test_tui_small_terminal(tmp_path):
    app = tui_app(tmp_path)
    assert "enlarge the terminal" in screen(app, h=8, w=40)


# ───────────── doctor / installer ─────────────

def test_doctor_reports_environment(capsys):
    try:
        main(["doctor", "--no-color"])
    except SystemExit as e:
        assert e.code in (0, 1)
    out = capsys.readouterr().out
    assert "mole doctor" in out and "Python" in out and "curses" in out and "terminal encoding" in out


@pytest.mark.skipif(not __import__("os").environ.get("MOLE_TEST_INSTALL"), reason="opt-in: needs network (pip) — set MOLE_TEST_INSTALL=1")
def test_installer_handles_zsh_without_rc_and_uninstalls(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = {"HOME": str(tmp_path), "SHELL": "/bin/zsh", "PATH": "/usr/bin:/bin"}
    r = subprocess.run(["sh", str(root / "install.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "mole >>>" in (tmp_path / ".zshrc").read_text()                 # zsh got its own rc file
    assert subprocess.run([str(tmp_path / ".local/bin/mole"), "--version"], capture_output=True, text=True).returncode == 0
    subprocess.run(["sh", str(root / "install.sh"), "--uninstall"], env=env, check=True, capture_output=True)
    assert not (tmp_path / ".local/bin/mole").exists() and "mole >>>" not in (tmp_path / ".zshrc").read_text()


# ───────────── diagnostics / call hierarchy / themes / sessions / wide chars ─────────────

def diag_project(tmp_path):
    long_body = "".join(f"    x{i} = {i}\n" for i in range(130))
    write(tmp_path, {
        "pkg/__init__.py": "",
        "pkg/a.py": "from pkg import b\n\ndef fa():\n    return b.fb()\n",
        "pkg/b.py": "from pkg import a\n\ndef fb():\n    return 1\n",                                   # real runtime cycle a ⇄ b
        "pkg/c.py": "from pkg import d\n\ndef fc():\n    return d.fd()\n",
        "pkg/d.py": "import typing as t\nif t.TYPE_CHECKING:\n    from pkg import c\n\ndef fd():\n    return 1\n",   # type-only: NOT a cycle
        "pkg/e.py": "from pkg import f\n\ndef fe():\n    return f.ff()\n",
        "pkg/f.py": "def ff():\n    from pkg import e\n    return 1\n",                              # function-level (lazy): NOT a cycle
        "pkg/g.py": "from .missing import thing\n\ndef fg():\n    return thing\n",                       # broken relative import
        "pkg/big.py": "def very_long_function():\n" + long_body + "    return 0\n\n# TODO: split this up\n# FIXME(bob): wrong\n",
        "pkg/dead.py": "def never_called_anywhere_function():\n    return 42\n",
        "tests/test_a.py": "from pkg import a\n\ndef test_a():\n    assert a.fa() == 1\n",
    })
    return build_project(str(tmp_path), use_cache=False)


def test_runtime_aware_cycles(tmp_path):
    from mole import analysis as an
    proj = diag_project(tmp_path)
    assert an.file_cycles(proj) == [["pkg/a.py", "pkg/b.py"]]                  # d⇄c (TYPE_CHECKING) and e⇄f (lazy) are excluded
    assert "pkg/c.py" in proj.files["pkg/d.py"].type_deps and "pkg/e.py" in proj.files["pkg/f.py"].type_deps


def test_diagnostics_sources(tmp_path):
    from mole import diagnostics as dg
    d = dg.compute(diag_project(tmp_path))
    by = {(x.source, x.path) for x in d}
    assert ("cycle", "pkg/a.py") in by and ("cycle", "pkg/b.py") in by and ("cycle", "pkg/c.py") not in by
    assert ("import", "pkg/g.py") in by
    assert any(x.source == "long" and x.sev == "warn" and "very_long_function" in x.msg for x in d)
    assert any(x.source == "dead" and "never_called_anywhere_function" in x.msg for x in d)
    todos = [x for x in d if x.source == "todo"]
    assert {x.msg.split(":")[0] for x in todos} == {"TODO", "FIXME"} and any(x.sev == "warn" for x in todos)
    cnt = dg.counts(d)
    assert cnt["warn"] >= 4 and dg.by_path(d)["pkg/big.py"][0].line >= 1


def test_call_hierarchy_is_receiver_aware(tmp_path):
    from mole import analysis as an
    write(tmp_path, {
        "m.py": "class Svc:\n    def run(self):\n        return self.step()\n\n    def step(self):\n        return helper()\n\n"
                "def helper():\n    return 1\n\ndef step():\n    return 2\n\ndef main():\n    return Svc().run() + step()\n",
    })
    proj = build_project(str(tmp_path), use_cache=False)
    (path, step_method), = [d for d in an.find_symbol(proj, "step") if d[1].parent]
    (_, step_fn), = [d for d in an.find_symbol(proj, "step") if not d[1].parent]
    assert [e.name for _, e, _ in an.callers(proj, "step", step_method, path)] == ["run"]      # self.step() → the method only
    assert [e.name for _, e, _ in an.callers(proj, "step", step_fn, path)] == ["main"]         # bare step() → the function only
    assert [s.name for _, s in an.callees(proj, path, step_method)] == ["helper"]


def test_cli_diagnostics_todo_gaps_calls(tmp_path, capsys):
    diag_project(tmp_path)
    for argv in (["diagnostics", "--no-color", "--min-severity", "warn"], ["todo", "--no-color"], ["gaps", "--no-color"],
                 ["calls", "fa", "--no-color"]):
        main(argv + ["-C", str(tmp_path), "--no-cache"])
    out = capsys.readouterr().out
    assert "runtime dependency cycle" in out and "FIXME" in out and "fb" in out


def test_tui_diagnostics_ui(tmp_path):
    from mole.tui import GridCanvas
    app = tui_app_for(tmp_path)
    app.diags_now()
    app.open_buffer("pkg/big.py", 1)
    out = screen(app)
    assert "W" in out and "very_long_function" in out or "long function" in out      # inline virtual text + statusline counts
    keys(app, "]d")
    assert app.cb.line + 1 in {x.line for x in app.diags()[1]["pkg/big.py"]}
    keys(app, " xx")
    assert app.picker.kind == "diag" and "Diagnostics" in screen(app) and "pkg/b.py" in screen(app)
    app.handle(27)
    keys(app, " xt")
    assert "TODO" in screen(app) and "FIXME" in screen(app)
    app.handle(27)
    app.cb.goto(0)
    keys(app, " cl")
    assert "Line 1" in screen(app)


def tui_app_for(tmp_path):
    from mole.tui import App
    return App(diag_project(tmp_path))


def test_tui_call_hierarchy_and_hunks(tmp_path):
    from mole.tui import App
    write(tmp_path, {"m.py": "def helper():\n    return 1\n\ndef main():\n    return helper()\n\ndef other():\n    return helper()\n"})
    app = App(build_project(str(tmp_path), use_cache=False))
    b = app.open_buffer("m.py", 1)
    b.goto(0, 5)                                                                      # on `helper` in its def
    keys(app, " cc")
    assert app.picker.title.startswith("Call hierarchy · helper")
    labels = [r[1].label for r in app.picker.results]
    assert any(l.startswith("← main") for l in labels) and any(l.startswith("← other") for l in labels)
    app.handle(27)
    b.signs = {2: "mod", 3: "add", 7: "add"}                                          # fake gitsigns
    b.goto(0)
    keys(app, "]c")
    assert b.line == 1
    keys(app, "]c")
    assert b.line == 6
    keys(app, "[c")
    assert b.line == 1


def test_tui_themes_live_preview_revert_and_persist(tmp_path):
    from mole import userconfig
    from mole.tui import theme as T
    app = tui_app(tmp_path)
    keys(app, " uC")
    assert app.picker.kind == "themes" and "Colours preview" in screen(app)
    app.handle(__import__("curses").KEY_DOWN)
    assert T.CURRENT != "tokyonight"                                                   # live preview
    app.handle(27)
    assert T.CURRENT == "tokyonight"                                                   # Esc reverts
    keys(app, ":colorscheme gruvbox\n".replace("\n", ""))
    app.handle(10)
    assert T.CURRENT == "gruvbox" and userconfig.load()["theme"] == "gruvbox"          # persisted
    keys(app, ":colorscheme nope")
    app.handle(10)
    assert "Unknown colorscheme" in screen(app)
    assert T.to256("#1a1b26") == 234 and T.apply("tokyonight-day") and T.IS_LIGHT


def test_tui_session_restore(tmp_path):
    from mole.tui import App
    app = tui_app(tmp_path)
    app.open_buffer("core/db.py", 5)
    app.open_buffer("api/views.py", 4)
    app.tree_open = True
    app.save_session()
    app2 = App(app.proj)
    assert app2.restore_session() == 2
    assert [b.path for b in app2.bufs] == ["core/db.py", "api/views.py"] and app2.tab == 2 and app2.tree_open
    assert app2.bufs[0].line == 4


def test_tui_wide_characters_keep_alignment(tmp_path):
    from mole.tui import App, GridCanvas
    write(tmp_path, {"cjk.py": 'x = "日本語"  # after\n'})
    app = App(build_project(str(tmp_path), use_cache=False))
    b = app.open_buffer("cjk.py", 1)
    b.goto(0, 0)
    keys(app, "$")                                                                     # cursor on the last character
    cv = GridCanvas(34, 120)
    app.draw(cv)
    row = next(y for y in range(34) if "after" in cv.row(y))
    cols = {ch: i for i, (ch, _) in enumerate(cv.cells[row]) if ch in ("x", "#")}
    assert cols["#"] - cols["x"] == len('x = "') + 6 + len('"  ')                      # 3 CJK chars occupy 6 terminal cells
    from mole.tui.canvas import cells
    assert cells("日本語") == 6 and cells("abc") == 3


def test_python_package_named_build_is_source(tmp_path):
    write(tmp_path, {"app/__init__.py": "", "app/build/__init__.py": "", "app/build/tracker.py": "def t():\n    pass\n",
                     "app/main.py": "from app.build.tracker import t\n", "build/out.py": "x = 1\n", "dist/bundle.js": "var a = 1;\n"})
    proj = build_project(str(tmp_path), use_cache=False)
    assert "app/build/tracker.py" in proj.files and "app/build/tracker.py" in proj.files["app/main.py"].deps
    assert "build/out.py" not in proj.files and "dist/bundle.js" not in proj.files          # real build output is still skipped
