"""add-mixer module: WAN 2.2 run the way the owner already runs it (role: video).

Nothing is installed or loaded here. A task is handed to the owner's working set-up in its own folder:
  i2v  1. the prompt is encoded by umT5 in that folder's main environment (its f5_embed engine),
       2. its WAN worker generates the clip in its `venv-wan` environment (src.reklamy.k8_wan_worker).
  s2v  its ComfyUI graph (src.reklamy.k8_video.run_s2v): picture + voice -> a person speaking.
This module only writes the task files, starts those two programs and returns the clip.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import signal
import subprocess
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_common"))
import comfy  # noqa: E402
from contract import Cancelled, JobError, Module, serve  # noqa: E402

cfg: dict = {}
running: list[subprocess.Popen] = []
MAX_FRAMES = 81                     # training limit of WAN: 5 s at 16 frames per second
SIZES = {"i2v": [(480, 832), (640, 640), (832, 480)], "s2v": [(704, 1024), (832, 832), (1024, 576)]}

EMBED = """
import gc, sys
from pathlib import Path
import torch
from src.common.config import load_config
from src.phases.f5_embed import STATIC_DEFAULT_SUFFIX, build_umt5, embed_prompts, extract_tokenizer
prompt_file, out = Path(sys.argv[1]), Path(sys.argv[2])
text_cfg = load_config().get("text_embed") or {}
device = text_cfg.get("device") or "cuda:1"
tokenizer = extract_tokenizer(text_cfg["model_path"])
model = build_umt5(text_cfg["model_path"], device)
text = prompt_file.read_text(encoding="utf-8").rstrip().rstrip(".") + ". " + STATIC_DEFAULT_SUFFIX
torch.save(embed_prompts([text], model, tokenizer, device)[0], out)
del model; gc.collect(); torch.cuda.empty_cache()
"""

S2V = """
import json, sys
from pathlib import Path
from src.reklamy.k8_video import run_s2v
run_s2v(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
"""


def fps() -> int:
    """The frame rate of the owner's set-up (video_gen.fps in its configuration)."""
    try:
        text = (cfg["dir"] / "config" / "pipeline_config.yaml").read_text(encoding="utf-8")
        block = text.split("\nvideo_gen:", 1)[1]
        for line in block.splitlines():
            if line.strip().startswith("fps:"):
                return int(line.split(":", 1)[1].split("#")[0].strip())
    except (OSError, IndexError, ValueError):
        pass
    return 16


def nearest(kind: str, width: int, height: int) -> tuple[int, int]:
    want = width / height
    return min(SIZES[kind], key=lambda s: abs(math.log((s[0] / s[1]) / want)))


def step(task, cmd: list[str], lo: float, hi: float, label: str, expected_s: float) -> None:
    """Run one of the owner's programs to its end; stopped at once when the task is cancelled."""
    proc = subprocess.Popen(cmd, cwd=cfg["dir"], env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                            stdout=sys.stderr, stderr=sys.stderr)
    running.append(proc)
    started = time.time()
    try:
        while proc.poll() is None:
            task.progress(lo + (hi - lo) * min(0.97, (time.time() - started) / expected_s), label)
            time.sleep(1)
    except Cancelled:
        proc.terminate()
        raise
    finally:
        running.remove(proc)
    if proc.returncode != 0:
        raise JobError("module_error", f"{label}: the program ended with an error (code {proc.returncode}); see the module log")


def run(task):
    p = task.params
    image = task.input("start_image")
    width, height = int(p.get("width") or 480), int(p.get("height") or 832)
    seed = int(p["seed"]) % 2**31
    out = task.out_dir / "video.mp4"
    prompt = str(p.get("prompt") or "")
    if task.function == "s2v":
        comfy.ensure(cfg["dir"])   # speech-to-video is a ComfyUI graph
        audio = task.input("audio")
        with wave.open(str(audio)) as w:
            seconds = w.getnframes() / w.getframerate()
        size = nearest("s2v", width, height)
        job = {"id": f"addmixer_{seed}", "size": list(size), "init_image": str(image), "audio": str(audio),
               "audio_s": seconds, "prompt": prompt, "out": str(out), "seed": seed}
        job_file = task.out_dir / "s2v_task.json"
        job_file.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        step(task, [cfg["python"], "-u", "-c", S2V, str(job_file)], 0.0, 1.0, "s2v", max(120.0, seconds * 60))
        job_file.unlink(missing_ok=True)
    else:
        rate = fps()
        size = nearest("i2v", width, height)
        need = math.ceil(float(p.get("duration") or 4) * rate)
        frames = min(MAX_FRAMES, ((need - 1 + 3) // 4) * 4 + 1)      # WAN's grid: 4k+1 frames, rounded up
        prompt_file, embeds = task.out_dir / "prompt.txt", task.out_dir / "prompt.pt"
        prompt_file.write_text(prompt, encoding="utf-8")
        step(task, [cfg["python"], "-u", "-c", EMBED, str(prompt_file), str(embeds)], 0.0, 0.1, "encoding the prompt", 90.0)
        tasks_file = task.out_dir / "wan_tasks.json"
        tasks_file.write_text(json.dumps({"size": list(size), "items": [{
            "id": "addmixer", "init_image": str(image), "embeds": str(embeds), "n_frames": frames, "seed": seed,
            "out": str(out)}]}, ensure_ascii=False), encoding="utf-8")
        step(task, [cfg["wan_python"], "-u", "-m", "src.reklamy.k8_wan_worker", str(tasks_file)], 0.1, 1.0, "generating", 900.0)
        for leftover in (prompt_file, embeds, tasks_file):
            leftover.unlink(missing_ok=True)
        seconds = frames / rate
    if not out.is_file():
        raise JobError("module_error", "the clip was not written; see the module log")
    return ({"duration": round(seconds, 3), "width": size[0], "height": size[1]}, [("video.mp4", "video")],
            {"function": task.function or "i2v"})


def stop_all(*_args) -> None:
    for proc in list(running):
        proc.terminate()
    comfy.stop()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--dir", required=True, help="the folder of the owner's working WAN set-up")
    a = ap.parse_args()
    folder = Path(a.dir).expanduser()
    exe = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    python, wan_python = folder / "venv" / exe, folder / "venv-wan" / exe
    for path, what in ((python, "The main environment (venv)"), (wan_python, "The WAN environment (venv-wan)"),
                       (folder / "src" / "reklamy" / "k8_wan_worker.py", "The WAN worker")):
        if not path.is_file():
            raise SystemExit(f"{what} was not found: {path}")
    cfg.update(dir=folder, python=str(python), wan_python=str(wan_python))
    signal.signal(signal.SIGTERM, lambda *_: (stop_all(), os._exit(0)))
    nothing = lambda: None  # noqa: E731  the owner's programs load and free the models themselves, per task
    caps = {"video": {"i2v": True, "s2v": True, "max_seconds": MAX_FRAMES / 16}}
    serve(Module("wan22_local", "1.0.0", "WAN 2.2", ["video"], caps, nothing, stop_all, run), a.port)


if __name__ == "__main__":
    main()
