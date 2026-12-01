"""ComfyUI for the modules that work through it. When it is not running, the module starts it itself with the
settings of the working set-up it belongs to, and stops it again when the module frees its memory.
A ComfyUI that was already running is used as it is and left alone."""
from __future__ import annotations

import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import yaml

from contract import JobError

START_LIMIT_S = 300
started: subprocess.Popen | None = None


def _settings(setup: Path) -> dict:
    config = yaml.safe_load((setup / "config" / "pipeline_config.yaml").read_text(encoding="utf-8")) or {}
    return config.get("wan_audio_seedvr2") or config.get("wan_audio_video") or {}


def _alive(url: str) -> bool:
    try:
        return urllib.request.urlopen(f"{url}/system_stats", timeout=3).status == 200
    except (OSError, ValueError):
        return False


def ensure(setup: Path) -> None:
    """ComfyUI answers when this returns. `setup` is the working folder whose configuration names ComfyUI's address,
    its input folder (inside the ComfyUI folder) and its output folder."""
    global started
    s = _settings(setup)
    url = s.get("comfy_url") or "http://127.0.0.1:8188"
    if _alive(url):
        return
    folder = Path(s.get("comfy_input_dir") or "").parent
    python = folder / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.is_file() or not (folder / "main.py").is_file():
        raise JobError("module_error", f"ComfyUI is not running and was not found in {folder}")
    host, _, port = url.split("//")[-1].partition(":")
    cmd = [str(python), "main.py", "--listen", host, "--port", port or "8188"]
    if s.get("comfy_output_dir"):
        Path(s["comfy_output_dir"]).mkdir(parents=True, exist_ok=True)
        cmd += ["--output-directory", s["comfy_output_dir"]]
    started = subprocess.Popen(cmd, cwd=folder, stdout=sys.stderr, stderr=sys.stderr)   # its log goes to the module's log
    deadline = time.time() + START_LIMIT_S
    while time.time() < deadline:
        if started.poll() is not None:
            started = None
            raise JobError("module_error", "ComfyUI stopped while starting; see the module log")
        if _alive(url):
            return
        time.sleep(2)
    stop()
    raise JobError("module_error", "ComfyUI did not start in time; see the module log")


def stop() -> None:
    """Stops ComfyUI if this module started it, so its memory on the cards is free again."""
    global started
    p, started = started, None
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            p.kill()
