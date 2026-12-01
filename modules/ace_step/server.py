"""add-mixer module: ACE-Step 1.5 (role: music). Description and length -> audio (SPEC 4.2).

`load` starts ACE-Step's own API server from its folder and environment, `unload` stops it, so its VRAM
is held only while music is being made. Tasks go through ACE-Step's documented API
(/release_task, /query_result, /v1/audio).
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
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_common"))
from contract import JobError, Module, serve  # noqa: E402

cfg: dict = {}
proc: subprocess.Popen | None = None
starter = ThreadPoolExecutor(max_workers=1)


def call(path: str, body: dict | None = None, timeout: float = 60):
    req = urllib.request.Request(cfg["base"] + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise JobError("module_error", f"ACE-Step answered {e.code}: {e.read().decode(errors='replace')[:300]}") from e
    except urllib.error.URLError as e:
        raise JobError("module_error", f"ACE-Step is not responding: {e.reason}") from e


def load() -> None:
    global proc
    if proc and proc.poll() is None:
        return
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "ACESTEP_INIT_LLM": "false"}   # plain text-to-music: the planning LM is not needed
    cmd = [cfg["python"], "acestep/api_server.py", "--host", "127.0.0.1", "--port", str(port)]

    def with_parent() -> None:  # Linux: ACE-Step is stopped even if this module is killed outright
        import ctypes
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)

    # Started from a thread that lives as long as the module: Linux ties "stop with the parent" to the thread that
    # started the process, and the thread of one request ends when the core closes its connection.
    proc = starter.submit(subprocess.Popen, cmd, cwd=cfg["dir"], env=env, stdout=sys.stderr, stderr=sys.stderr,
                          preexec_fn=with_parent if sys.platform.startswith("linux") else None).result()
    cfg["base"] = f"http://127.0.0.1:{port}"
    deadline = time.time() + 600
    while time.time() < deadline:
        if proc.poll() is not None:
            proc = None
            raise JobError("module_error", "ACE-Step stopped while starting; see the module log")
        try:
            urllib.request.urlopen(cfg["base"] + "/health", timeout=2)
            return
        except OSError:
            time.sleep(1)
    unload()
    raise JobError("module_error", "ACE-Step did not start in time")


def unload(*_args) -> None:
    global proc
    p, proc = proc, None
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(10)


def run(task):
    p = task.params
    duration = max(10.0, min(600.0, float(p.get("duration") or 30)))
    body = {"prompt": str(p.get("description") or "instrumental background music"), "lyrics": "[Instrumental]",
            "audio_duration": duration, "audio_format": "wav", "thinking": False, "batch_size": 1,
            "inference_steps": int(p.get("steps") or cfg["steps"]), "use_random_seed": False,
            "seed": int(p["seed"]) % 2**31}
    task_id = json.load(call("/release_task", body))["data"]["task_id"]
    started = time.time()
    while True:
        task.progress(min(0.95, (time.time() - started) / 90), "")   # raises when cancelled
        entry = json.load(call("/query_result", {"task_id_list": [task_id]}))["data"][0]
        if entry["status"] == 2:
            raise JobError("module_error", f"ACE-Step could not make the music: {str(entry.get('result'))[:300]}")
        if entry["status"] == 1:
            break
        if time.time() - started > 1800:
            raise JobError("module_error", "ACE-Step did not finish in time")
        time.sleep(2)
    result = json.loads(entry["result"]) if isinstance(entry["result"], str) else entry["result"]
    first = result[0]
    with call(first["file"], timeout=300) as r, open(task.out_dir / "music.wav", "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    metas = first.get("metas") or {}
    return ({"duration": duration, "bpm": metas.get("bpm"), "key": metas.get("keyscale")},
            [("music.wav", "audio")], {"dit_model": first.get("dit_model"), "steps": body["inference_steps"]})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--acestep-dir", required=True)
    ap.add_argument("--steps", default="8")
    a = ap.parse_args()
    folder = Path(a.acestep_dir).expanduser()
    python = folder / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    for path, what in ((folder / "acestep" / "api_server.py", "ACE-Step"), (python, "ACE-Step's Python (.venv)")):
        if not path.is_file():
            raise SystemExit(f"{what} was not found: {path}")
    cfg.update(dir=str(folder), python=str(python), steps=int(a.steps or 8))
    signal.signal(signal.SIGTERM, lambda *_: (unload(), os._exit(0)))  # the core stops a module with SIGTERM
    serve(Module("ace_step", "1.0.0", "ACE-Step 1.5", ["music"], {"music": {"min_duration": 10, "instrumental": True}},
                 load, unload, run), a.port)


if __name__ == "__main__":
    main()
