"""System scan for the installer (SPEC 5): OS, GPUs, VRAM, driver, free disk space, required programs."""
from __future__ import annotations

import platform
import shutil
import subprocess
from pathlib import Path


def _gpus() -> tuple[list[dict], str | None]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return [], None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=index,name,memory.total,memory.used,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return [], None
    gpus, driver = [], None
    for line in out.strip().splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) != 5:
            continue
        driver = parts[4]
        gpus.append({"index": int(parts[0]), "name": parts[1], "total_mb": int(parts[2]), "used_mb": int(parts[3])})
    return gpus, driver


def _version(cmd: list[str]) -> str | None:
    exe = shutil.which(cmd[0])
    if not exe:
        return None
    try:
        out = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=10)
        return (out.stdout or out.stderr).strip().splitlines()[0][:120]
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def free_mb(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free // (1024 * 1024)


def scan(storage: Path) -> dict:
    gpus, driver = _gpus()
    return {
        "os": {"system": platform.system(), "release": platform.release(), "version": platform.version()[:120],
               "machine": platform.machine()},
        "gpus": gpus,
        "driver": driver,
        "storage": {"path": str(storage), "free_mb": free_mb(storage)},
        "programs": {"uv": _version(["uv", "--version"]), "ffmpeg": _version(["ffmpeg", "-version"])},
    }
