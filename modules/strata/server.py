"""add-mixer module: a model run by Strata (roles: llm, vision).

Strata serves the OpenAI chat format, so tasks go through the same translator as any OpenAI-format server.
This file adds the part that differs: `load` starts Strata with the chosen configuration on the cards
chosen for it, `unload` stops it, so its RAM and VRAM are held only while the model is in use.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_common"))
import openai_server as bridge  # noqa: E402
from contract import JobError, Module, serve  # noqa: E402

cfg: dict = {}
proc: subprocess.Popen | None = None
starter = ThreadPoolExecutor(max_workers=1)


def load() -> None:
    global proc
    if proc and proc.poll() is None:
        return
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ)
    # The core passes the cards chosen for this model (numbered like nvidia-smi, the first is the main one).
    # Strata sets CUDA_VISIBLE_DEVICES for its engine itself, so they go in as its own option.
    cards = env.pop("CUDA_VISIBLE_DEVICES", "")
    cmd = [cfg["python"], str(cfg["dir"] / "serve" / "server.py"), "--engine", "strata", "--config", cfg["config"],
           "--port", str(port)] + (["--gpu", cards] if cards else [])

    def with_parent() -> None:  # Linux: Strata is stopped even if this module is killed outright
        import ctypes
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)

    # Started from a thread that lives as long as the module: Linux ties "stop with the parent" to the thread that
    # started the process, and the thread of one request ends when the core closes its connection.
    proc = starter.submit(subprocess.Popen, cmd, cwd=cfg["dir"], env=env, stdout=sys.stderr, stderr=sys.stderr,
                          preexec_fn=with_parent if sys.platform.startswith("linux") else None).result()
    bridge.state["base"] = f"http://127.0.0.1:{port}/v1"
    deadline = time.time() + 900
    while time.time() < deadline:
        if proc.poll() is not None:
            proc = None
            raise JobError("module_error", "Strata stopped while loading the model; see the module log")
        try:
            health = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2))
            if health.get("loaded"):
                bridge.state["model"] = health.get("model") or bridge.state["model"]
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    unload()
    raise JobError("module_error", "Strata did not load the model in time")


def unload(*_args) -> None:
    global proc
    p, proc = proc, None
    if p and p.poll() is None:
        p.terminate()  # Strata stops its engine on SIGTERM
        try:
            p.wait(60)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(10)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--strata-dir", required=True)
    ap.add_argument("--config", required=True)
    a = ap.parse_args()
    folder = Path(a.strata_dir).expanduser()
    config = Path(a.config).expanduser()
    config = config if config.is_absolute() else folder / config
    python = folder / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    for path, what in ((folder / "serve" / "server.py", "Strata"), (config, "The Strata configuration"), (python, "Strata's Python")):
        if not path.is_file():
            raise SystemExit(f"{what} was not found: {path}")
    cfg.update(dir=folder, config=str(config), python=str(python))
    model = json.loads(config.read_text(encoding="utf-8")).get("model_name", "strata")
    bridge.state.update(base="", model=model, key="")
    signal.signal(signal.SIGTERM, lambda *_: (unload(), os._exit(0)))  # the core stops a module with SIGTERM
    roles = ["llm", "vision"]
    caps = {"llm": {"schema": True}, "vision": {"video_frames": False}}
    serve(Module(a.id, "1.0.0", model, roles, caps, load, unload, bridge.run), a.port)


if __name__ == "__main__":
    main()
