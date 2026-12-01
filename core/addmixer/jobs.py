"""Task queue. Tasks wait for their GPU inside GpuManager.lease (first come, first served per card)."""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .errors import AppError
from .project import now


@dataclass
class Job:
    id: str
    kind: str  # card | test
    role: str
    module_id: str
    project_id: str | None = None
    card_id: str | None = None
    item_id: str | None = None
    state: str = "queued"  # queued | running | done | failed | cancelled
    progress: float = 0.0
    message: str = ""
    error: dict | None = None
    result: Any = None
    device: str | None = None
    created: str = field(default_factory=now)
    finished: str | None = None
    cancel_requested: bool = False
    task: asyncio.Task | None = None

    @property
    def active(self) -> bool:
        return self.state in ("queued", "running")

    def public(self) -> dict:
        return {k: getattr(self, k) for k in (
            "id", "kind", "role", "module_id", "project_id", "card_id", "item_id", "state", "progress", "message",
            "error", "result", "device", "created", "finished", "cancel_requested")}


class JobQueue:
    def __init__(self, emit: Callable[[dict], None]):
        self.jobs: dict[str, Job] = {}
        self.emit = emit
        self._last_emit = 0.0

    def submit(self, job: Job, work: Callable[[Job], Awaitable[Any]]) -> Job:
        self.jobs[job.id] = job

        async def run() -> None:
            try:
                job.result = await work(job)
                job.state = "done"
                job.progress = 1.0
            except asyncio.CancelledError:
                job.state = "cancelled"
            except AppError as e:
                if e.code == "job_cancelled":
                    job.state = "cancelled"
                else:
                    job.state = "failed"
                    job.error = e.to_dict()
            except Exception as e:  # noqa: BLE001
                job.state = "failed"
                job.error = {"code": "internal_error", "detail": f"{type(e).__name__}: {e}", "params": {}}
            finally:
                job.finished = now()
                self.emit({"type": "job", "job": job.public()})
                self._trim()

        job.task = asyncio.get_running_loop().create_task(run())
        self.emit({"type": "job", "job": job.public()})
        return job

    def progress(self, job: Job, progress: float, message: str = "") -> None:
        job.progress, job.message = progress, message
        loop_time = asyncio.get_running_loop().time()
        if loop_time - self._last_emit > 0.2:
            self._last_emit = loop_time
            self.emit({"type": "job", "job": job.public()})

    def cancel(self, job_id: str) -> None:
        job = self.jobs.get(job_id)
        if not job or not job.active:
            return
        job.cancel_requested = True
        if job.state == "queued" and job.task:
            job.task.cancel()  # still waiting for a GPU: nothing to tell the module
        self.emit({"type": "job", "job": job.public()})

    def active_for_card(self, project_id: str, card_id: str) -> Job | None:
        return next((j for j in self.jobs.values()
                     if j.active and j.project_id == project_id and j.card_id == card_id), None)

    def _trim(self, keep: int = 200) -> None:
        done = [j for j in self.jobs.values() if not j.active]
        for j in sorted(done, key=lambda j: j.finished or "")[:-keep]:
            self.jobs.pop(j.id, None)

    async def shutdown(self) -> None:
        tasks = [j.task for j in self.jobs.values() if j.active and j.task]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


def new_job_id() -> str:
    return uuid.uuid4().hex[:12]
