"""Install step for Ollama modules: download the model with Ollama, but only when it is not there yet.

Prints lines "PROGRESS <0..1> <text>" for the installer. Exit code 0 = the model is in the Ollama folder.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ollama_server as o  # noqa: E402


def say(fraction: float, text: str) -> None:
    print(f"PROGRESS {fraction:.4f} {text}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--ollama", default="ollama")
    ap.add_argument("--models-dir", default="")
    a = ap.parse_args()
    o.start_ollama(a.ollama or "ollama", a.models_dir or None)
    try:
        wanted = a.model if ":" in a.model else a.model + ":latest"
        have = {m["name"] for m in json.load(o.call("/api/tags", timeout=30)).get("models", [])}
        if wanted in have:
            say(1.0, f"{a.model}: already present, nothing downloaded")
            return 0
        say(0.0, f"{a.model}: downloading")
        sizes: dict[str, tuple[int, int]] = {}
        with o.call("/api/pull", {"model": a.model, "stream": True}, timeout=3600) as resp:
            for line in resp:
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    print(f"Ollama: {chunk['error']}", flush=True)
                    return 1
                if chunk.get("digest") and chunk.get("total"):
                    sizes[chunk["digest"]] = (chunk.get("completed", 0), chunk["total"])
                    done, total = (sum(x) for x in zip(*sizes.values()))
                    say(min(done / total, 0.999), f"{a.model}: {done // 2**20} / {total // 2**20} MB")
        say(1.0, f"{a.model}: downloaded")
        return 0
    except o.JobError as e:
        print(e.message, flush=True)
        return 1
    finally:
        o.state["proc"].terminate()
        o.state["proc"].wait(15)


if __name__ == "__main__":
    sys.exit(main())
