"""User preferences (theme…) and per-project sessions. Stored outside your projects."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict


def config_path() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "mole" / "config.json"


def session_path(root: Path) -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "mole"
    return base / f"session-{hashlib.sha1(str(root).encode()).hexdigest()[:12]}.json"


def load() -> Dict[str, Any]:
    try:
        return json.loads(config_path().read_text())
    except (OSError, ValueError):
        return {}


def save(data: Dict[str, Any]) -> None:
    try:
        p = config_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=1))
    except OSError:
        pass


def load_session(root: Path) -> Dict[str, Any]:
    try:
        return json.loads(session_path(root).read_text())
    except (OSError, ValueError):
        return {}


def save_session(root: Path, data: Dict[str, Any]) -> None:
    try:
        p = session_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data))
    except OSError:
        pass
