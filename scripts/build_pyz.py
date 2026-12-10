#!/usr/bin/env python3
"""Build dist/mole.pyz — the whole tool as ONE file you can copy anywhere and run with `python3 mole.pyz`."""
import shutil
import tempfile
import zipapp
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / "dist" / "mole.pyz"
out.parent.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    shutil.copytree(root / "src" / "mole", Path(tmp) / "mole", ignore=shutil.ignore_patterns("__pycache__"))
    (Path(tmp) / "__main__.py").write_text("from mole.cli import main\nmain()\n")
    zipapp.create_archive(tmp, out, interpreter="/usr/bin/env python3", compressed=True)
out.chmod(0o755)
print(f"built {out} ({out.stat().st_size // 1024} KB)  ->  ./mole.pyz tui   or   python3 mole.pyz map")
