"""Verified promotion of `.mole/` output into a visible folder (e.g. the project root).

Safe by construction:
  * refuses if the map is stale (caller runs the manifest check first)
  * never overwrites a file mole didn't create (tracked in .mole-promoted.json)
  * anything it replaces or removes is backed up to <src>/backup/<timestamp>/
  * --dry-run shows exactly what would happen
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import List

MARK = ".mole-promoted.json"
SKIP_TOP = {"backup"}


def promote(src: Path, target: Path, dry: bool = False, force: bool = False) -> List[str]:
    rels = sorted(p.relative_to(src).as_posix() for p in src.rglob("*")
                  if p.is_file() and p.relative_to(src).parts[0] not in SKIP_TOP)
    marker = target / MARK
    prev: List[str] = json.loads(marker.read_text())["files"] if marker.exists() else []
    conflicts = [r for r in rels if (target / r).exists() and r not in prev and r != MARK]
    if conflicts and not force:
        raise FileExistsError("would overwrite files mole did not create:\n  " + "\n  ".join(conflicts[:10])
                              + "\nUse --to <other folder> or --force (originals are still backed up).")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bdir = src / "backup" / stamp
    log: List[str] = []

    def backup(rel: str) -> None:
        log.append(f"backup   {rel}")
        if not dry:
            (bdir / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target / rel, bdir / rel)

    for old in prev:
        if old not in rels and (target / old).exists():
            backup(old)
            log.append(f"remove   {old}   (no longer part of the map)")
            if not dry:
                (target / old).unlink()
    for r in rels:
        dst = target / r
        if dst.exists():
            backup(r)
        log.append(f"{'replace' if dst.exists() else 'create '}  {r}")
        if not dry:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / r, dst)
    if not dry:
        marker.write_text(json.dumps({"files": rels, "from": str(src), "at": stamp}, indent=1))
    return log
