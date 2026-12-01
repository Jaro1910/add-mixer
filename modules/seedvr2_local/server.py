"""add-mixer module: SeedVR2 run the way the owner already runs it (role: upscale, picture and video).

Nothing is installed or loaded here. The file is handed to the owner's working SeedVR2 function
(src.rolki_wan_audio.w7_seedvr2.seedvr2_upscale: a ComfyUI graph, ComfyUI has to be running).
That function works on video; a picture goes through it as a one-frame clip and comes back as a picture.
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_common"))
import comfy  # noqa: E402
from contract import Cancelled, JobError, Module, serve  # noqa: E402

cfg: dict = {}
running: list[subprocess.Popen] = []
VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}

UPSCALE = """
import sys
from pathlib import Path
from src.common.config import load_config
from src.rolki_wan_audio.w7_seedvr2 import CONFIG_KEY, seedvr2_upscale
src, dst, scale = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
cfg = load_config()
cfg[CONFIG_KEY] = {**(cfg.get(CONFIG_KEY) or {}), "scale_multiplier": scale}
seedvr2_upscale(src, dst, cfg, tag="addmixer_" + src.stem)
"""


def ffmpeg(args: list[str]) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise JobError("ffmpeg_missing", "FFmpeg was not found")
    if subprocess.run([exe, "-y", "-loglevel", "error", *args]).returncode != 0:
        raise JobError("module_error", "FFmpeg could not convert the file")


def run(task):
    src = task.input("input")
    scale = max(1.0, float(task.params.get("scale") or 2.0))
    video = src.suffix.lower() in VIDEO
    clip = src
    if not video:   # a picture as a short clip of identical frames, without loss
        clip = task.out_dir / "frame.mp4"
        ffmpeg(["-loop", "1", "-i", str(src), "-frames:v", "5", "-r", "5", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv444p", str(clip)])
    out_clip = task.out_dir / "upscaled.mp4"
    proc = subprocess.Popen([cfg["python"], "-u", "-c", UPSCALE, str(clip), str(out_clip), str(scale)], cwd=cfg["dir"],
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, stdout=sys.stderr, stderr=sys.stderr)
    running.append(proc)
    started = time.time()
    try:
        while proc.poll() is None:
            task.progress(min(0.95, (time.time() - started) / 240), "SeedVR2")
            time.sleep(1)
    except Cancelled:
        proc.terminate()
        raise
    finally:
        running.remove(proc)
    if proc.returncode != 0 or not out_clip.is_file():
        raise JobError("module_error", f"SeedVR2 ended with an error (code {proc.returncode}); see the module log")
    if video:
        return {"scale": scale}, [("upscaled.mp4", "video")], {}
    ffmpeg(["-i", str(out_clip), "-frames:v", "1", str(task.out_dir / "upscaled.png")])
    out_clip.unlink(missing_ok=True)
    clip.unlink(missing_ok=True)
    return {"scale": scale}, [("upscaled.png", "image")], {}


def stop_all(*_args) -> None:
    for proc in list(running):
        proc.terminate()
    comfy.stop()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--dir", required=True, help="the folder of the owner's working SeedVR2 set-up")
    a = ap.parse_args()
    folder = Path(a.dir).expanduser()
    python = folder / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    for path, what in ((python, "The environment (venv)"), (folder / "src" / "rolki_wan_audio" / "w7_seedvr2.py", "The SeedVR2 script")):
        if not path.is_file():
            raise SystemExit(f"{what} was not found: {path}")
    cfg.update(dir=folder, python=str(python))
    signal.signal(signal.SIGTERM, lambda *_: (stop_all(), os._exit(0)))
    serve(Module("seedvr2_local", "1.0.0", "SeedVR2", ["upscale"], {"upscale": {"image": True, "video": True}},
                 lambda: comfy.ensure(folder), stop_all, run), a.port)


if __name__ == "__main__":
    main()
