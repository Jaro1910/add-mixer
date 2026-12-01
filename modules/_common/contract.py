"""Module side of the add-mixer contract (SPEC 4.1), standard library only.

A real module imports this file and provides three things:
    load()    put the model into VRAM
    unload()  free the VRAM
    run(job)  do one task and return (data, [(file name, kind)], extra metadata)

Everything else (HTTP addresses, task threads, progress, cancelling, files) is here,
so every module behaves the same towards the core.
"""
from __future__ import annotations

import json
import random
import shutil
import tempfile
import threading
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


class JobError(Exception):
    """Failure with a code the core understands, e.g. out_of_vram, unsupported_size, missing_input."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class Cancelled(Exception):
    pass


class Task:
    """What `run` receives."""

    def __init__(self, role, function, params, files, out_dir: Path, state: dict):
        self.role, self.function, self.params, self.files, self.out_dir = role, function, params, files, out_dir
        self._state = state

    def progress(self, fraction: float, message: str = "") -> None:
        """Report progress; raises Cancelled when the user cancelled, so call it between steps."""
        self._state["progress"], self._state["message"] = max(0.0, min(1.0, fraction)), message
        if self._state["cancel"].is_set():
            raise Cancelled()

    def input(self, name: str, required: bool = True) -> Path | None:
        path = self.files.get(name)
        if path is None and required:
            raise JobError("missing_input", f"Required input file '{name}' was not provided")
        return path


class Module:
    def __init__(self, module_id: str, version: str, model: str, roles: list[str], capabilities: dict,
                 load, unload, run, oom_types: tuple = ()):
        self.id, self.version, self.model, self.roles, self.capabilities = module_id, version, model, roles, capabilities
        self._load, self._unload, self._run, self._oom = load, unload, run, oom_types
        self.loaded = False
        self.gpu = threading.Lock()  # one task at a time
        self.work = Path(tempfile.mkdtemp(prefix=f"addmixer-{module_id}-"))
        self.uploads: dict[str, Path] = {}
        self.jobs: dict[str, dict] = {}

    def load(self) -> None:
        with self.gpu:
            if not self.loaded:
                self._load()
                self.loaded = True

    def unload(self) -> None:
        with self.gpu:
            if self.loaded:
                self._unload()
                self.loaded = False

    def submit(self, req: dict) -> str:
        job_id = uuid.uuid4().hex[:12]
        state = {"id": job_id, "state": "queued", "progress": 0.0, "message": "", "result": None, "error": None,
                 "cancel": threading.Event(), "dir": self.work / job_id}
        state["dir"].mkdir()
        self.jobs[job_id] = state
        threading.Thread(target=self._execute, args=(state, req), daemon=True).start()
        return job_id

    def _execute(self, state: dict, req: dict) -> None:
        try:
            role = req.get("role")
            if role not in self.roles:
                raise JobError("unsupported_role", f"This module does not provide the role '{role}'")
            params = dict(req.get("params") or {})
            if params.get("seed") is None:
                params["seed"] = random.randrange(2**31)
            files = {}
            for name, fid in (req.get("files") or {}).items():
                if fid not in self.uploads:
                    raise JobError("missing_input", f"Unknown file id for '{name}'")
                files[name] = self.uploads[fid]
            task = Task(role, req.get("function"), params, files, state["dir"], state)
            with self.gpu:
                if not self.loaded:
                    raise JobError("not_loaded", "Model is not loaded; call /v1/load first")
                state["state"] = "running"
                data, out_files, extra = self._run(task)
            state["result"] = {
                "data": data,
                "files": [{"name": n, "kind": k} for n, k in out_files],
                "meta": {"module": self.id, "model": self.model, "version": self.version, "seed": params["seed"],
                         "params": {k: v for k, v in params.items() if k != "schema"}, **(extra or {})},
            }
            state["progress"], state["state"] = 1.0, "done"
        except Cancelled:
            state["state"] = "cancelled"
        except JobError as e:
            state["error"], state["state"] = {"code": e.code, "message": e.message}, "failed"
        except self._oom as e:  # type: ignore[misc]
            state["error"], state["state"] = {"code": "out_of_vram", "message": str(e)[:300]}, "failed"
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            state["error"], state["state"] = {"code": "module_error", "message": f"{type(e).__name__}: {e}"[:500]}, "failed"


def serve(mod: Module, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _json(self, obj, status=200):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _missing(self, what="Unknown address"):
            self._json({"error": {"code": "not_found", "message": what}}, 404)

        def _fail(self, e: Exception):
            code = e.code if isinstance(e, JobError) else ("out_of_vram" if isinstance(e, mod._oom) else "module_error")
            traceback.print_exc()
            self._json({"error": {"code": code, "message": f"{type(e).__name__}: {e}"[:500]}}, 500)

        def do_GET(self):
            parts = [unquote(x) for x in urlparse(self.path).path.strip("/").split("/")]
            if parts == ["v1", "status"]:
                busy = any(j["state"] in ("queued", "running") for j in mod.jobs.values())
                return self._json({"module": mod.id, "version": mod.version, "roles": mod.roles,
                                   "loaded": mod.loaded, "state": "busy" if busy else "ready"})
            if parts == ["v1", "capabilities"]:
                return self._json({"roles": mod.roles, "capabilities": mod.capabilities})
            if len(parts) >= 3 and parts[:2] == ["v1", "jobs"]:
                job = mod.jobs.get(parts[2])
                if not job:
                    return self._missing("No such job")
                if len(parts) == 3:
                    return self._json({k: job[k] for k in ("id", "state", "progress", "message", "result", "error")})
                if len(parts) == 5 and parts[3] == "files":
                    path = job["dir"] / Path(parts[4]).name
                    if not path.is_file():
                        return self._missing("No such file")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(path.stat().st_size))
                    self.end_headers()
                    with path.open("rb") as f:
                        shutil.copyfileobj(f, self.wfile)
                    return
            self._missing()

        def do_POST(self):
            url = urlparse(self.path)
            parts = [unquote(x) for x in url.path.strip("/").split("/")]
            length = int(self.headers.get("Content-Length") or 0)
            try:
                if parts == ["v1", "files"]:
                    name = Path(parse_qs(url.query).get("name", ["file.bin"])[0]).name
                    fid = uuid.uuid4().hex[:12]
                    folder = mod.work / "in" / fid
                    folder.mkdir(parents=True)
                    with (folder / name).open("wb") as f:
                        left = length
                        while left > 0:
                            chunk = self.rfile.read(min(left, 1 << 20))
                            if not chunk:
                                break
                            f.write(chunk)
                            left -= len(chunk)
                    mod.uploads[fid] = folder / name
                    return self._json({"file_id": fid})
                body = self.rfile.read(length)
                if parts == ["v1", "load"]:
                    mod.load()
                    return self._json({"loaded": True})
                if parts == ["v1", "unload"]:
                    mod.unload()
                    return self._json({"loaded": False})
                if parts == ["v1", "jobs"]:
                    return self._json({"job_id": mod.submit(json.loads(body or b"{}"))})
                if len(parts) == 4 and parts[:2] == ["v1", "jobs"] and parts[3] == "cancel":
                    job = mod.jobs.get(parts[2])
                    if not job:
                        return self._missing("No such job")
                    job["cancel"].set()
                    return self._json({"ok": True})
            except Exception as e:  # noqa: BLE001
                return self._fail(e)
            self._missing()

        def do_DELETE(self):
            parts = urlparse(self.path).path.strip("/").split("/")
            if len(parts) == 3 and parts[:2] == ["v1", "jobs"]:
                job = mod.jobs.pop(parts[2], None)
                if job:
                    shutil.rmtree(job["dir"], ignore_errors=True)
                return self._json({"ok": True})
            self._missing()

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(mod.work, ignore_errors=True)
