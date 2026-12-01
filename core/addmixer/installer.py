"""Installing modules from their manifest (SPEC 5).

Per module: accept the licence, create its own environment (uv), get the weights
(download with checksum, or point at weights the user already has), run its test.
What was done is kept in <home>/installed/<module>.json.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
from pathlib import Path
from typing import Callable

from . import system
from .download import download, sha256_of
from .errors import AppError
from .project import now
from .registry import ModuleInfo
from .storage import read_json, write_json

Progress = Callable[[float, str], None]


class Installer:
    def __init__(self, home: Path, storage: Callable[[], Path]):
        self.home = home
        self.storage = storage  # where environments and weights go (may be another disk)

    # ---- state
    def _state_path(self, module_id: str) -> Path:
        return self.home / "installed" / f"{module_id}.json"

    def state(self, info: ModuleInfo) -> dict | None:
        return read_json(self._state_path(info.manifest.id))

    def installed(self, info: ModuleInfo) -> bool:
        return not info.manifest.needs_install or self.state(info) is not None

    def env_dir(self, module_id: str) -> Path:
        return self.storage() / "envs" / module_id

    def default_weights_dir(self, module_id: str) -> Path:
        return self.storage() / "weights" / module_id

    def python_for(self, info: ModuleInfo) -> str:
        if not info.manifest.environment.needed:
            return sys.executable
        st = self.state(info) or {}
        return st.get("python") or sys.executable

    def weights_dir_for(self, info: ModuleInfo) -> str:
        st = self.state(info) or {}
        return st.get("weights_dir") or str(self.default_weights_dir(info.manifest.id))

    def license_text(self, info: ModuleInfo) -> str | None:
        lic = info.manifest.license
        if lic is None or not lic.file:
            return None
        path = Path(info.dir) / lic.file
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None

    def plan(self, info: ModuleInfo) -> dict:
        """What installing this module means on this machine (shown before the user agrees)."""
        m = info.manifest
        scan = system.scan(self.storage())
        cards = sorted((g["total_mb"] for g in scan["gpus"]), reverse=True)
        parts = sorted(m.requirements.parts, reverse=True)
        fits = (not any(parts)) or (len(cards) >= len(parts) and all(c >= p for c, p in zip(cards, parts)))
        download_mb = sum((w.size_bytes or 0) for w in m.weights) // (1024 * 1024)
        return {"module": m.id, "fits_gpu": fits, "vram_parts_mb": m.requirements.parts,
                "disk_needed_mb": max(m.requirements.disk_mb, download_mb), "download_mb": download_mb,
                "disk_free_mb": scan["storage"]["free_mb"], "storage": scan["storage"]["path"],
                "license": m.license.model_dump() if m.license else None,
                "license_text": self.license_text(info), "needs_environment": m.environment.needed,
                "weights_files": len(m.weights), "questions": m.questions, "answers": self.answers_for(info), "installed": self.installed(info), "state": self.state(info)}

    # ---- install
    def answers_for(self, info: ModuleInfo) -> dict[str, str]:
        """Answers to the manifest's wizard questions, with defaults for the ones never asked."""
        given = (self.state(info) or {}).get("answers") or {}
        return {q["id"]: str(given.get(q["id"], q.get("default", "")) or "") for q in info.manifest.questions}

    async def install(self, info: ModuleInfo, *, accept_license: bool, weights_path: str | None,
                      verify_existing: bool, progress: Progress, cancelled: Callable[[], bool],
                      answers: dict | None = None, existing_python: str | None = None) -> dict:
        m = info.manifest
        if m.license is not None and not accept_license:
            raise AppError("license_not_accepted", m.license.name, module=m.id)
        state: dict = {"module": m.id, "version": m.version, "installed_at": now(), "python": None,
                       "weights_dir": None, "weights_source": None, "answers": dict(answers or {}),
                       "license": {"name": m.license.name, "accepted_at": now()} if m.license else None}

        if m.environment.needed and existing_python:
            # "I already have the environment" (owner's decision): a model the user already runs is connected
            # as it is; nothing is downloaded, and the module's test shows whether the environment fits.
            python = Path(existing_python).expanduser()
            if python.is_dir():
                python = python / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            if not python.is_file():
                raise AppError("python_missing", str(python), module=m.id, path=str(python))
            state["python"], state["environment_source"] = str(python), "existing"
        elif m.environment.needed:
            env = self.env_dir(m.id)
            state["python"] = str(await self._make_env(info, env, lambda p, t: progress(0.4 * p, t)))
            state["environment_source"] = "created"

        if m.weights:
            if weights_path:
                folder = Path(weights_path).expanduser()
                missing = [w.path for w in m.weights if not (folder / w.path).is_file()]
                if missing:
                    raise AppError("weights_missing", ", ".join(missing[:5]), module=m.id, path=str(folder),
                                   count=len(missing))
                if verify_existing:
                    await self._verify(m.weights, folder, lambda p, t: progress(0.4 + 0.6 * p, t), cancelled)
                state["weights_source"] = "existing"
            else:
                folder = self.default_weights_dir(m.id)
                need_mb = sum((w.size_bytes or 0) for w in m.weights if not (folder / w.path).is_file()) // 2**20
                if need_mb > system.free_mb(folder):
                    raise AppError("disk_full", f"{need_mb} MB", need_mb=need_mb, path=str(folder))
                await self._download_all(m.weights, folder, lambda p, t: progress(0.4 + 0.6 * p, t), cancelled)
                state["weights_source"] = "download"
            state["weights_dir"] = str(folder)
        if m.prepare:
            await self._prepare(info, state, lambda p, t: progress(0.4 + 0.6 * p, t), cancelled)
        write_json(self._state_path(m.id), state)
        progress(1.0, "")
        return state

    async def _prepare(self, info: ModuleInfo, state: dict, progress: Progress, cancelled) -> None:
        m = info.manifest
        answers = {q["id"]: str(state["answers"].get(q["id"], q.get("default", "")) or "") for q in m.questions}
        subst = {"python": state["python"] or sys.executable, "module_dir": info.dir, "answers": answers,
                 "weights_dir": state["weights_dir"] or ""}
        cmd = [part.format(**subst) for part in m.prepare.command]
        log_path = self.home / "logs" / f"install-{m.id}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT, cwd=info.dir)
        last = ""
        try:
            with log_path.open("ab") as log:
                log.write(f"\n$ {' '.join(cmd)}\n".encode())
                while True:
                    try:
                        raw = await asyncio.wait_for(proc.stdout.readline(), 1.0)
                    except asyncio.TimeoutError:
                        raw = None
                    if cancelled():
                        raise AppError("job_cancelled", module=m.id)
                    if raw is None:
                        continue
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line.startswith("PROGRESS "):
                        _, frac, *text = line.split(" ", 2)
                        progress(min(float(frac), 0.999), text[0] if text else "")
                    elif line:
                        last = line
                        log.write(raw)
            if await proc.wait() != 0:
                raise AppError("prepare_failed", last[-600:], module=m.id)
        finally:
            if proc.returncode is None:
                proc.terminate()  # the step stops its own helpers on SIGTERM
                try:
                    await asyncio.wait_for(proc.wait(), 20)
                except asyncio.TimeoutError:
                    proc.kill()

    async def _make_env(self, info: ModuleInfo, env: Path, progress: Progress) -> Path:
        uv = shutil.which("uv")
        if not uv:
            raise AppError("uv_missing")
        e = info.manifest.environment
        python = env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        steps: list[tuple[str, list[str]]] = []
        if not python.is_file():
            steps.append(("python", [uv, "venv", "--python", e.python or "3.12", str(env)]))
        if e.torch:
            cmd = [uv, "pip", "install", "--python", str(python), *e.torch.packages]
            if e.torch.index_url:
                cmd += ["--index-url", e.torch.index_url]
            steps.append(("torch", cmd))
        if e.packages:
            steps.append(("packages", [uv, "pip", "install", "--python", str(python), *e.packages]))
        log_path = self.home / "logs" / f"install-{info.manifest.id}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env_vars = {**os.environ, "UV_HTTP_TIMEOUT": "300"}
        for i, (name, cmd) in enumerate(steps):
            # A dropped connection must not fail the whole installation: uv keeps what it already
            # downloaded, so a repeated step continues instead of starting over.
            for attempt in range(1, 4):
                progress(i / len(steps), f"environment: {name}" + (f" (attempt {attempt})" if attempt > 1 else ""))
                with log_path.open("ab") as log:
                    log.write(f"\n$ {' '.join(cmd)}\n".encode())
                    log.flush()
                    proc = await asyncio.create_subprocess_exec(*cmd, stdout=log, stderr=asyncio.subprocess.STDOUT,
                                                                cwd=info.dir, env=env_vars)
                    try:
                        code = await proc.wait()
                    except asyncio.CancelledError:
                        proc.kill()
                        raise
                if code == 0:
                    break
                if attempt == 3:
                    tail = log_path.read_text(encoding="utf-8", errors="replace")[-800:]
                    raise AppError("environment_failed", tail, module=info.manifest.id, step=name)
                await asyncio.sleep(5)
        progress(1.0, "environment ready")
        return python

    async def _download_all(self, weights, folder: Path, progress: Progress, cancelled) -> None:
        total = sum((w.size_bytes or 0) for w in weights) or None
        done = 0
        for i, w in enumerate(weights):
            base = done

            def on_progress(have: int, _file_total: int | None, base=base, w=w, i=i) -> None:
                frac = ((base + have) / total) if total else (i / len(weights))
                progress(min(frac, 0.999), f"{w.path} ({i + 1}/{len(weights)})")

            await download(w.url, folder / w.path, sha256=w.sha256, size=w.size_bytes, on_progress=on_progress,
                           cancelled=cancelled)
            done += w.size_bytes or 0

    async def _verify(self, weights, folder: Path, progress: Progress, cancelled) -> None:
        checked = [w for w in weights if w.sha256]
        total = sum((w.size_bytes or 0) for w in checked) or 1
        done = 0

        def work(w) -> str:
            nonlocal done

            def on_bytes(n: int) -> None:
                nonlocal done
                done += n
                if cancelled():
                    raise AppError("job_cancelled")
            return sha256_of(folder / w.path, on_bytes)

        for i, w in enumerate(checked):
            progress(min(done / total, 0.999), f"checking {w.path} ({i + 1}/{len(checked)})")
            if await asyncio.to_thread(work, w) != w.sha256.lower():
                raise AppError("checksum_mismatch", w.path, file=w.path)

    def uninstall(self, info: ModuleInfo, delete_weights: bool) -> None:
        """Removes the environment; weights only when asked and only if this program downloaded them."""
        st = self.state(info) or {}
        shutil.rmtree(self.env_dir(info.manifest.id), ignore_errors=True)
        if delete_weights and st.get("weights_source") == "download" and st.get("weights_dir"):
            shutil.rmtree(st["weights_dir"], ignore_errors=True)
        self._state_path(info.manifest.id).unlink(missing_ok=True)
