"""add-mixer module: a language model served by Ollama (roles: llm, optionally vision).

The module starts its own private `ollama serve` on a free port, so the GPU manager decides
which cards it may use (CUDA_VISIBLE_DEVICES) and can unload it like any other module.
With --external-url it talks to an Ollama server the user already runs (own HTTP endpoint).
Ollama itself is an external program, like FFmpeg; the model must be in the Ollama model folder.
"""
from __future__ import annotations

import argparse
import atexit
import base64
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contract import JobError, Module, serve  # noqa: E402

state: dict = {}


def call(path: str, body: dict | None = None, timeout: float = 600):
    req = urllib.request.Request(state["base"] + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:400]
        low = detail.lower()
        code = "out_of_vram" if ("memory" in low or "vram" in low) else "module_error"
        if e.code == 404 or "not found" in low:
            code = "model_not_found"
        raise JobError(code, f"Ollama: {detail}") from e
    except urllib.error.URLError as e:
        raise JobError("module_error", f"Ollama is not responding: {e.reason}") from e


def start_ollama(binary: str, models_dir: str | None) -> None:
    exe = shutil.which(binary) or (binary if Path(binary).is_file() else None)
    if not exe:
        raise SystemExit(f"Ollama was not found ({binary}). Install it from https://ollama.com and try again.")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "OLLAMA_HOST": f"127.0.0.1:{port}", "OLLAMA_KEEP_ALIVE": "-1", "OLLAMA_MAX_LOADED_MODELS": "1"}
    if models_dir:
        env["OLLAMA_MODELS"] = models_dir
    def with_parent() -> None:  # Linux: Ollama is terminated even if this module is killed outright
        import ctypes
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)

    proc = subprocess.Popen([exe, "serve"], env=env, stdout=sys.stderr, stderr=sys.stderr,
                            preexec_fn=with_parent if sys.platform.startswith("linux") else None)

    def stop(*_args) -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()

    atexit.register(stop)
    # The core stops a module with SIGTERM; Python would then exit without running atexit.
    signal.signal(signal.SIGTERM, lambda *_: (stop(), os._exit(0)))
    state["base"], state["proc"] = f"http://127.0.0.1:{port}", proc
    for _ in range(150):
        if proc.poll() is not None:
            raise SystemExit("Ollama stopped right after starting")
        try:
            urllib.request.urlopen(state["base"] + "/api/version", timeout=1)
            return
        except OSError:
            time.sleep(0.2)
    raise SystemExit("Ollama did not start in time")


def load() -> None:
    call("/api/generate", {"model": state["model"], "keep_alive": -1}, timeout=900).read()


def unload() -> None:
    call("/api/generate", {"model": state["model"], "keep_alive": 0}, timeout=120).read()


def run(task):
    p = task.params
    schema = p.get("schema")
    if task.role == "vision":
        text = str(p.get("question") or "Describe the image.")
        images = [base64.b64encode(task.input("image").read_bytes()).decode()]
    else:
        text = str(p.get("instruction") or "")
        if p.get("data") is not None:
            text += "\n\nDATA:\n" + (p["data"] if isinstance(p["data"], str) else json.dumps(p["data"], ensure_ascii=False, indent=2))
        images = None
    if schema:
        text += "\n\nAnswer with JSON only, matching the required structure."
    message = {"role": "user", "content": text, **({"images": images} if images else {})}
    options = {"seed": int(p["seed"]) % 2**31, "num_ctx": int(p.get("num_ctx", state["num_ctx"])),
               **state["sampling"]}  # sampling comes from the manifest: each model card recommends its own
    if p.get("temperature") is not None:
        options["temperature"] = float(p["temperature"])
    body = {"model": state["model"], "messages": [message], "stream": True, "options": options, "keep_alive": -1,
            "think": bool(p.get("think", True))}
    if schema:
        body["format"] = schema
    try:
        resp = call("/api/chat", body)
    except JobError as e:
        if "think" not in e.message.lower():
            raise
        body.pop("think")  # this model has no thinking switch
        resp = call("/api/chat", body)
    parts, n, stats = [], 0, {}
    expected = int(p.get("expected_tokens", 1500))
    with resp:
        for line in resp:
            if not line.strip():
                continue
            chunk = json.loads(line)
            if chunk.get("error"):
                raise JobError("module_error", f"Ollama: {chunk['error']}")
            msg = chunk.get("message") or {}
            parts.append(msg.get("content") or "")  # msg["thinking"] is the model's reasoning: not part of the answer
            n += 1
            task.progress(min(0.95, n / expected), f"{n} tokens" + (" (thinking)" if msg.get("thinking") else ""))  # raises when cancelled -> connection closes
            if chunk.get("done"):
                stats = {k: chunk.get(k) for k in ("eval_count", "prompt_eval_count", "total_duration")}
    content = "".join(parts).strip()
    if schema:
        try:
            data = json.loads(content)
        except ValueError as e:
            raise JobError("invalid_response", f"The model did not return valid JSON: {content[:200]}") from e
    else:
        data = {"text": content}
    return data, [], {"ollama_model": state["model"], "tokens": stats.get("eval_count")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--model", required=True, help="Ollama model tag")
    ap.add_argument("--roles", default="llm")
    ap.add_argument("--ollama", default="ollama")
    ap.add_argument("--models-dir", default="")
    ap.add_argument("--num-ctx", type=int, default=8192)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--top-p", type=float)
    ap.add_argument("--top-k", type=int)
    ap.add_argument("--external-url", default="", help="use an Ollama server that is already running (own endpoint)")
    a = ap.parse_args()
    state["model"], state["num_ctx"] = a.model, a.num_ctx
    state["sampling"] = {k: v for k, v in (("temperature", a.temperature), ("top_p", a.top_p), ("top_k", a.top_k))
                         if v is not None}
    if a.external_url:
        state["base"] = a.external_url.rstrip("/")
    else:
        start_ollama(a.ollama or "ollama", a.models_dir or None)
    roles = a.roles.split(",")
    caps = {"llm": {"schema": True}, "vision": {"video_frames": False}}
    serve(Module(a.id, "1.0.0", a.model, roles, {r: caps.get(r, {}) for r in roles}, load, unload, run), a.port)


if __name__ == "__main__":
    main()
