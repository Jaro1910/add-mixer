"""Dummy module ("atrapa") for add-mixer.

Implements the common module contract (SPEC 4.1) and fake versions of every
role (SPEC 4.2) using only the Python standard library plus the external
FFmpeg program. It loads no model; results are synthetic but have the right
type, so the whole card flow can be exercised without any real weights.

Test hook: the file named by ADDMIXER_DUMMY_SIMULATE holds "error", "oom" or "crash" for the next job.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

VERSION = "0.1.0"


class JobError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- generators

def write_png(path: Path, width: int, height: int, seed: int, alpha: bool = False) -> None:
    """Fast synthetic PNG: colour bands derived from the seed."""
    rnd = random.Random(seed)
    base = [rnd.randrange(40, 230) for _ in range(3)]
    accent = [rnd.randrange(40, 230) for _ in range(3)]
    bands = 12
    rows = []
    for b in range(bands):
        t = b / (bands - 1)
        px = bytearray()
        for x in range(width):
            u = x / max(1, width - 1)
            k = (t + u) / 2
            px += bytes(int(base[c] * (1 - k) + accent[c] * k) for c in range(3))
            if alpha:
                px.append(255)
        rows.append(b"\x00" + bytes(px))
    band_h = max(1, height // bands)
    raw = b"".join(rows[min(bands - 1, y // band_h)] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6 if alpha else 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 3)) + chunk(b"IEND", b""))


def write_wav(path: Path, seconds: float, seed: int) -> None:
    rate = 22050
    rnd = random.Random(seed)
    freq = rnd.choice([220, 262, 294, 330, 392, 440])
    one = b"".join(
        struct.pack("<h", int(9000 * math.sin(2 * math.pi * freq * i / rate) * (0.6 + 0.4 * math.sin(2 * math.pi * 2 * i / rate))))
        for i in range(rate)
    )
    total = int(rate * seconds)
    data = (one * (total // rate + 1))[: total * 2]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)


def ffmpeg(args: list[str]) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise JobError("ffmpeg_missing", "FFmpeg was not found in PATH")
    proc = subprocess.run([exe, "-y", "-hide_banner", "-loglevel", "error", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise JobError("module_error", "FFmpeg failed: " + proc.stderr.strip()[-400:])


def from_schema(schema: dict, name: str, index: int, hint: str):
    """Produce a value that satisfies a (simple) JSON schema."""
    if not isinstance(schema, dict):
        return f"Dummy {name}"
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type", "string")
    if isinstance(kind, list):
        kind = kind[0]
    if kind == "object":
        return {k: from_schema(v, k, index, hint) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        n = max(schema.get("minItems", 3), 1)
        return [from_schema(schema.get("items", {}), name, i, hint) for i in range(n)]
    if kind == "integer":
        return index + 1
    if kind == "number":
        return float(index + 1)
    if kind == "boolean":
        return True
    if name == "id":
        return f"s{index + 1}"
    # Letters, not digits: a made-up number in a text would rightly be refused by the facts check.
    return f"Dummy {name.replace('_', ' ')} {'ABCDEFGHIJKLMNOPQRSTUVWXYZ'[index % 26]}" + (f" ({hint})" if hint else "")


def fake_words(text: str, seconds: float | None = None) -> list[dict]:
    words = text.split() or ["dummy"]
    step = (seconds / len(words)) if seconds else 0.4
    return [{"word": w, "start": round(i * step, 3), "end": round((i + 1) * step, 3)} for i, w in enumerate(words)]


def wav_seconds(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / w.getframerate()
    except Exception:
        return None


# ------------------------------------------------------------------- server

class Module:
    def __init__(self, module_id: str, roles: list[str], delay: float):
        self.module_id = module_id
        self.roles = roles
        self.delay = delay
        self.loaded = False
        self.workdir = Path(tempfile.mkdtemp(prefix=f"addmixer-{module_id}-"))
        self.files: dict[str, Path] = {}
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()

    # --- job execution
    def submit(self, req: dict) -> str:
        job_id = uuid.uuid4().hex[:12]
        job = {"id": job_id, "state": "queued", "progress": 0.0, "message": "", "result": None, "error": None,
               "cancel": threading.Event(), "dir": self.workdir / job_id}
        job["dir"].mkdir()
        with self.lock:
            self.jobs[job_id] = job
        threading.Thread(target=self._run, args=(job, req), daemon=True).start()
        return job_id

    def _run(self, job: dict, req: dict) -> None:
        job["state"] = "running"
        try:
            role = req.get("role")
            if role not in self.roles:
                raise JobError("unsupported_role", f"This module does not provide the role '{role}'")
            if not self.loaded:
                raise JobError("not_loaded", "Model is not loaded; call /v1/load first")
            params = dict(req.get("params") or {})
            flag = Path(os.environ.get("ADDMIXER_DUMMY_SIMULATE") or "/nonexistent")
            simulate = flag.read_text().strip() if flag.is_file() else None
            steps = 8
            for i in range(steps):
                if job["cancel"].is_set():
                    raise Cancelled()
                time.sleep(self.delay / steps)
                job["progress"] = (i + 1) / (steps + 1)
                job["message"] = f"step {i + 1}/{steps}"
                if i == steps // 2:
                    if simulate == "crash":
                        os._exit(3)
                    if simulate == "oom":
                        raise JobError("out_of_vram", "Simulated: not enough VRAM to finish the task")
                    if simulate == "error":
                        raise JobError("module_error", "Simulated module failure")
            seed = params.get("seed")
            if seed is None:
                seed = random.randrange(2**31)
            params["seed"] = seed
            data, files = self._produce(role, req.get("function"), params, req.get("files") or {}, job["dir"], seed)
            job["result"] = {
                "data": data,
                "files": files,
                "meta": {"module": self.module_id, "model": "dummy-" + role, "version": VERSION, "seed": seed, "params": params},
            }
            job["progress"] = 1.0
            job["state"] = "done"
        except Cancelled:
            job["state"] = "cancelled"
        except JobError as e:
            job["error"] = {"code": e.code, "message": e.message}
            job["state"] = "failed"
        except Exception as e:  # noqa: BLE001
            job["error"] = {"code": "module_error", "message": f"{type(e).__name__}: {e}"}
            job["state"] = "failed"

    def _input(self, files: dict, name: str, required: bool = True) -> Path | None:
        fid = files.get(name)
        if fid is None:
            if required:
                raise JobError("missing_input", f"Required input file '{name}' was not provided")
            return None
        if fid not in self.files:
            raise JobError("missing_input", f"Unknown file id for '{name}'")
        return self.files[fid]

    def _produce(self, role, function, p, files, out: Path, seed: int):
        if role == "llm":
            hint = str(p.get("instruction", ""))[:40]
            schema = p.get("schema")
            data = from_schema(schema, "answer", 0, hint) if schema else {"text": f"Dummy answer to: {hint}"}
            return data, []
        if role == "vision":
            self._input(files, "image")
            schema = p.get("schema")
            data = from_schema(schema, "description", 0, "") if schema else {"description": "Dummy description: a product on a plain background"}
            return data, []
        if role == "transcription":
            audio = self._input(files, "audio")
            secs = wav_seconds(audio)
            if function == "align":
                text = str(p.get("text", ""))
                return {"words": fake_words(text, secs)}, []
            text = "this is a dummy transcription of the audio"
            return {"text": text, "words": fake_words(text, secs), "language": "en"}, []
        if role == "image":
            w, h = int(p.get("width", 512)), int(p.get("height", 512))
            write_png(out / "image.png", w, h, seed)
            return {"width": w, "height": h}, [{"name": "image.png", "kind": "image"}]
        if role == "background_removal":
            src = self._input(files, "image")
            cut = "if(lt(hypot(X-W/2,Y-H/2),min(W,H)*0.42),255,0)"
            ffmpeg(["-i", str(src), "-vf", f"format=rgba,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='{cut}'", str(out / "cutout.png")])
            ffmpeg(["-i", str(src), "-vf", f"format=gray,geq=lum='{cut}'", str(out / "mask.png")])
            return {}, [{"name": "cutout.png", "kind": "image"}, {"name": "mask.png", "kind": "image"}]
        if role == "video":
            dur = float(p.get("duration", 2.0))
            fps = int(p.get("fps", 24))
            start = self._input(files, "start_image", required=False)
            w, h = p.get("width"), p.get("height")
            if start is not None:
                vf = f"scale={int(w)}:{int(h)}," if w and h else "scale=trunc(iw/2)*2:trunc(ih/2)*2,"
                vf += f"zoompan=z='1+0.1*on/{max(1, int(dur * fps))}':d=1:s={int(w)}x{int(h)}:fps={fps}," if w and h else ""
                ffmpeg(["-loop", "1", "-i", str(start), "-t", str(dur), "-r", str(fps), "-vf", vf + "format=yuv420p",
                        "-c:v", "libx264", "-preset", "veryfast", str(out / "video.mp4")])
            else:
                w, h = int(w or 512), int(h or 512)
                col = "0x%06x" % random.Random(seed).randrange(0xFFFFFF)
                ffmpeg(["-f", "lavfi", "-i", f"color=c={col}:s={w}x{h}:d={dur}:r={fps}", "-vf", "format=yuv420p",
                        "-c:v", "libx264", "-preset", "veryfast", str(out / "video.mp4")])
            return {"duration": dur, "fps": fps}, [{"name": "video.mp4", "kind": "video"}]
        if role == "tts":
            text = str(p.get("text", ""))
            tempo = float(p.get("tempo", 1.0) or 1.0)
            secs = round(max(1.0, len(text.split()) * 0.4) / tempo, 2)
            write_wav(out / "voice.wav", secs, seed)
            return {"duration": secs, "text": text}, [{"name": "voice.wav", "kind": "audio"}]
        if role == "music":
            secs = float(p.get("duration", 10))
            write_wav(out / "music.wav", secs, seed)
            return {"duration": secs}, [{"name": "music.wav", "kind": "audio"}]
        if role == "upscale":
            src = self._input(files, "input")
            scale = float(p.get("scale", 2))
            is_video = src.suffix.lower() in (".mp4", ".webm", ".mov", ".mkv")
            name = "upscaled" + (".mp4" if is_video else ".png")
            vf = f"scale=trunc(iw*{scale}/2)*2:trunc(ih*{scale}/2)*2:flags=lanczos"
            extra = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"] if is_video else []
            ffmpeg(["-i", str(src), "-vf", vf, *extra, str(out / name)])
            return {"scale": scale}, [{"name": name, "kind": "video" if is_video else "image"}]
        raise JobError("unsupported_role", f"Unknown role '{role}'")


def make_handler(mod: Module):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep stdout clean
            pass

        def _json(self, obj, status=200):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> bytes:
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def _job(self, job_id):
            job = mod.jobs.get(job_id)
            if not job:
                self._json({"error": {"code": "not_found", "message": "No such job"}}, 404)
            return job

        def do_GET(self):
            url = urlparse(self.path)
            parts = [unquote(x) for x in url.path.strip("/").split("/")]
            if parts == ["v1", "status"]:
                busy = any(j["state"] in ("queued", "running") for j in mod.jobs.values())
                return self._json({"module": mod.module_id, "version": VERSION, "roles": mod.roles,
                                   "loaded": mod.loaded, "state": "busy" if busy else "ready"})
            if parts == ["v1", "capabilities"]:
                caps = {"llm": {"schema": True}, "vision": {"video_frames": False},
                        "transcription": {"align": True, "languages": ["en", "pl"]},
                        "image": {"max_resolution": 4096, "image_edit": False, "lora": False},
                        "video": {"max_seconds": 10, "audio_driven": False, "lora": False},
                        "tts": {"voice_cloning": False, "languages": ["en", "pl"]},
                        "music": {"max_seconds": 120}, "upscale": {"image": True, "video": True, "max_scale": 4},
                        "background_removal": {}}
                return self._json({"roles": mod.roles, "capabilities": {r: caps.get(r, {}) for r in mod.roles}})
            if len(parts) == 3 and parts[:2] == ["v1", "jobs"]:
                job = self._job(parts[2])
                if job:
                    self._json({k: job[k] for k in ("id", "state", "progress", "message", "result", "error")})
                return
            if len(parts) == 5 and parts[:2] == ["v1", "jobs"] and parts[3] == "files":
                job = self._job(parts[2])
                if not job:
                    return
                path = job["dir"] / Path(parts[4]).name
                if not path.is_file():
                    return self._json({"error": {"code": "not_found", "message": "No such file"}}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(path.stat().st_size))
                self.end_headers()
                with path.open("rb") as f:
                    shutil.copyfileobj(f, self.wfile)
                return
            self._json({"error": {"code": "not_found", "message": "Unknown address"}}, 404)

        def do_POST(self):
            url = urlparse(self.path)
            parts = [unquote(x) for x in url.path.strip("/").split("/")]
            body = self._body()
            if parts == ["v1", "load"]:
                time.sleep(min(mod.delay, 0.3))
                mod.loaded = True
                return self._json({"loaded": True})
            if parts == ["v1", "unload"]:
                mod.loaded = False
                return self._json({"loaded": False})
            if parts == ["v1", "files"]:
                name = Path(parse_qs(url.query).get("name", ["file.bin"])[0]).name
                fid = uuid.uuid4().hex[:12]
                d = mod.workdir / "in" / fid
                d.mkdir(parents=True)
                (d / name).write_bytes(body)
                mod.files[fid] = d / name
                return self._json({"file_id": fid})
            if parts == ["v1", "jobs"]:
                try:
                    req = json.loads(body or b"{}")
                except ValueError:
                    return self._json({"error": {"code": "bad_request", "message": "Body is not JSON"}}, 400)
                return self._json({"job_id": mod.submit(req)})
            if len(parts) == 4 and parts[:2] == ["v1", "jobs"] and parts[3] == "cancel":
                job = self._job(parts[2])
                if job:
                    job["cancel"].set()
                    self._json({"ok": True})
                return
            self._json({"error": {"code": "not_found", "message": "Unknown address"}}, 404)

        def do_DELETE(self):
            parts = urlparse(self.path).path.strip("/").split("/")
            if len(parts) == 3 and parts[:2] == ["v1", "jobs"]:
                job = mod.jobs.pop(parts[2], None)
                if job:
                    shutil.rmtree(job["dir"], ignore_errors=True)
                return self._json({"ok": True})
            self._json({"error": {"code": "not_found", "message": "Unknown address"}}, 404)

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--roles", required=True)
    ap.add_argument("--port", type=int, required=True)
    args = ap.parse_args()
    delay = float(os.environ.get("ADDMIXER_DUMMY_DELAY", "1.2"))
    mod = Module(args.id, args.roles.split(","), delay)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(mod))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(mod.workdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
