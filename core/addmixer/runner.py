"""Module processes and the HTTP client for the common contract (SPEC 4.1)."""
from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from .errors import AppError
from .registry import ModuleInfo


def _die_with_parent():
    """Linux: the module is terminated if the core dies without cleaning up (even on a hard kill)."""
    if not sys.platform.startswith("linux"):
        return None

    def set_pdeathsig() -> None:
        import ctypes
        import signal
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG

    return set_pdeathsig


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ModuleProcess:
    """A running module: a process we started, or the user's own HTTP endpoint (proc is None)."""

    def __init__(self, info: ModuleInfo, proc: subprocess.Popen | None, port: int | None, log_path: Path,
                 base: str | None = None):
        self.info = info
        self.proc = proc
        self.port = port
        self.log_path = log_path
        self.base = base or f"http://127.0.0.1:{port}"
        self.http = httpx.AsyncClient(base_url=self.base, timeout=httpx.Timeout(30, read=1800))

    @property
    def alive(self) -> bool:
        return self.proc is None or self.proc.poll() is None


class Runner:
    def __init__(self, log_dir: Path):
        self.log_dir = log_dir
        self.procs: dict[str, ModuleProcess] = {}
        # extra values for the start command: {python} of the module's own environment, {weights_dir}, answers
        self.context: Callable[[ModuleInfo], dict[str, Any]] = lambda info: {}

    def running(self, module_id: str) -> ModuleProcess | None:
        p = self.procs.get(module_id)
        if p and not p.alive:
            self._forget(module_id)
            return None
        return p

    def _forget(self, module_id: str) -> None:
        p = self.procs.pop(module_id, None)
        if p:
            try:
                asyncio.get_running_loop().create_task(p.http.aclose())
            except RuntimeError:
                pass

    async def start(self, info: ModuleInfo, gpu_indices: list[int]) -> ModuleProcess:
        mid = info.manifest.id
        existing = self.running(mid)
        if existing:
            return existing
        if info.endpoint and not info.manifest.start.command:
            mp = ModuleProcess(info, None, None, self.log_dir / f"{mid}.log", base=info.endpoint.rstrip("/"))
            try:
                r = await mp.http.get("/v1/status", timeout=5)
                r.raise_for_status()
            except httpx.HTTPError as e:
                await mp.http.aclose()
                raise AppError("module_unreachable", f"{info.endpoint}: {e}", module=mid) from e
            self.procs[mid] = mp
            return mp
        port = free_port()
        subst = {"python": sys.executable, "module_dir": info.dir, "port": str(port), "answers": {},
                 **self.context(info)}
        cmd = [part.format(**subst) for part in info.manifest.start.command]
        env = {**os.environ, **info.manifest.start.env}
        if gpu_indices:
            env["CUDA_VISIBLE_DEVICES"] = ",".join(str(i) for i in gpu_indices)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.log_dir / f"{mid}.log"
        log = log_path.open("ab")
        try:
            proc = subprocess.Popen(cmd, cwd=info.dir, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    preexec_fn=_die_with_parent())
        except OSError as e:
            raise AppError("module_start_failed", str(e), module=mid) from e
        finally:
            log.close()
        mp = ModuleProcess(info, proc, port, log_path)
        deadline = asyncio.get_running_loop().time() + info.manifest.start.startup_timeout_s
        while True:
            if not mp.alive:
                await mp.http.aclose()
                raise AppError("module_start_failed", _tail(log_path), module=mid)
            try:
                r = await mp.http.get("/v1/status", timeout=2)
                if r.status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if asyncio.get_running_loop().time() > deadline:
                proc.kill()
                await mp.http.aclose()
                raise AppError("module_start_timeout", _tail(log_path), module=mid)
            await asyncio.sleep(0.1)
        self.procs[mid] = mp
        return mp

    async def stop(self, module_id: str) -> None:
        p = self.procs.pop(module_id, None)
        if not p:
            return
        await p.http.aclose()
        if p.proc is not None and p.alive:
            p.proc.terminate()
            try:
                await asyncio.to_thread(p.proc.wait, 5)
            except subprocess.TimeoutExpired:
                p.proc.kill()

    async def stop_all(self) -> None:
        for mid in list(self.procs):
            await self.stop(mid)

    # ---- contract calls
    async def call(self, mp: ModuleProcess, method: str, url: str, **kw) -> Any:
        mid = mp.info.manifest.id
        try:
            r = await mp.http.request(method, url, **kw)
        except httpx.HTTPError as e:
            if not mp.alive:
                self._forget(mid)
                raise AppError("module_crashed", _tail(mp.log_path), module=mid) from e
            raise AppError("module_unreachable", f"{type(e).__name__}: {e}", module=mid) from e
        if r.status_code >= 400:
            try:
                err = r.json().get("error", {})
            except ValueError:
                err = {}
            raise AppError(err.get("code", "module_error"), err.get("message", r.text[:300]), module=mid)
        return r

    async def load(self, mp: ModuleProcess) -> None:
        await self.call(mp, "POST", "/v1/load")

    async def unload(self, mp: ModuleProcess) -> None:
        await self.call(mp, "POST", "/v1/unload")

    async def upload(self, mp: ModuleProcess, path: Path) -> str:
        data = await asyncio.to_thread(path.read_bytes)
        r = await self.call(mp, "POST", "/v1/files", params={"name": path.name}, content=data,
                            headers={"Content-Type": "application/octet-stream"})
        return r.json()["file_id"]

    async def run_job(self, mp: ModuleProcess, request: dict, on_progress: Callable[[float, str], None],
                      cancelled: Callable[[], bool]) -> tuple[dict, str]:
        """Submit a task and wait for it. Returns (result, module job id)."""
        mid = mp.info.manifest.id
        job_id = (await self.call(mp, "POST", "/v1/jobs", json=request)).json()["job_id"]
        cancel_sent = False
        while True:
            if cancelled() and not cancel_sent:
                cancel_sent = True
                await self.call(mp, "POST", f"/v1/jobs/{job_id}/cancel")
            st = (await self.call(mp, "GET", f"/v1/jobs/{job_id}")).json()
            on_progress(float(st.get("progress") or 0), st.get("message") or "")
            if st["state"] == "done":
                return st["result"], job_id
            if st["state"] == "cancelled":
                raise AppError("job_cancelled", module=mid)
            if st["state"] == "failed":
                err = st.get("error") or {}
                raise AppError(err.get("code", "module_error"), err.get("message", ""), module=mid)
            await asyncio.sleep(0.15)

    async def download(self, mp: ModuleProcess, job_id: str, name: str, dest: Path) -> None:
        mid = mp.info.manifest.id
        try:
            async with mp.http.stream("GET", f"/v1/jobs/{job_id}/files/{name}") as r:
                if r.status_code != 200:
                    raise AppError("module_error", f"result file '{name}' is missing", module=mid)
                with dest.open("wb") as f:
                    async for chunk in r.aiter_bytes():
                        f.write(chunk)
        except httpx.HTTPError as e:
            dest.unlink(missing_ok=True)
            code = "module_unreachable" if mp.alive else "module_crashed"
            raise AppError(code, str(e), module=mid) from e

    async def forget_job(self, mp: ModuleProcess, job_id: str) -> None:
        try:
            await mp.http.delete(f"/v1/jobs/{job_id}")
        except httpx.HTTPError:
            pass


def _tail(path: Path, limit: int = 600) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:].strip()
    except OSError:
        return ""
