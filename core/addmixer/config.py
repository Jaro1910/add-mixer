"""Locations of data. Nothing user-specific lives inside the repo."""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILTIN_MODULES_DIR = REPO_ROOT / "modules"
DATA_DIR = REPO_ROOT / "data"
UI_DIST_DIR = REPO_ROOT / "app" / "ui" / "dist"


def user_data_dir() -> Path:
    """Settings, logs, list of recent projects, later: weights and module environments."""
    override = os.environ.get("ADDMIXER_HOME")
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        path = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "add-mixer"
    else:
        path = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "add-mixer"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_projects_dir() -> Path:
    override = os.environ.get("ADDMIXER_HOME")
    return (Path(override) / "projects") if override else (Path.home() / "AddMixer")
