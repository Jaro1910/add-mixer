"""Application core: ties projects, cards, modules, the queue and the GPU manager together."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import jsonschema

from . import cards, config
from .errors import AppError
from .flows import Flow
from .gpu import Device, GpuManager
from .installer import Installer
from .jobs import Job, JobQueue, new_job_id
from .project import Item, FileRef, Project, now
from .registry import ModuleInfo, Registry
from .runner import Runner
from .storage import read_json, write_json

DEFAULT_SETTINGS = {"language": "en", "ui_mode": "simple", "active_modules": {}, "gpu_assignment": {},
                    "storage_dir": None, "profiles": {}, "module_folders": {}, "module_gpus": {},
                    "api_previous": {}}


class Core:
    def __init__(self, home: Path | None = None, module_dirs: list[Path] | None = None,
                 devices: list[Device] | None = None):
        self.home = home or config.user_data_dir()
        self.registry = Registry(module_dirs or [config.BUILTIN_MODULES_DIR, self.home / "modules"],
                                 self.home / "endpoints.json",
                                 folders=lambda: getattr(self, "settings", {}).get("module_folders") or {},
                                 gpus=lambda: getattr(self, "settings", {}).get("module_gpus") or {})
        self.runner = Runner(self.home / "logs")
        self.installer = Installer(self.home, self.storage_dir)
        self.runner.context = lambda info: {"python": self.installer.python_for(info),
                                            "weights_dir": self.installer.weights_dir_for(info),
                                            "answers": self.installer.answers_for(info)}
        self.gpu = GpuManager(self.runner, devices)
        from .library import Library
        from .presets import PresetStore
        self.library = Library(self.home)
        self.presets = PresetStore(self.home)
        self.listeners: set[asyncio.Queue] = set()
        self.queue = JobQueue(self.emit)
        self.projects: dict[str, Project] = {}
        self.settings = {**DEFAULT_SETTINGS, **(read_json(self.home / "settings.json") or {})}
        self.gpu.assignment = dict(self.settings["gpu_assignment"])
        self.registry.scan()  # entries made from an engine's configuration files depend on the settings

    def storage_dir(self) -> Path:
        """Where module environments and weights are kept; can be moved to a bigger disk in settings."""
        chosen = self.settings.get("storage_dir") if hasattr(self, "settings") else None
        return Path(chosen).expanduser() if chosen else self.home

    # ---- events
    def emit(self, event: dict) -> None:
        for q in list(self.listeners):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def shutdown(self) -> None:
        await self.queue.shutdown()
        await self.runner.stop_all()

    # ---- settings
    def update_settings(self, patch: dict) -> dict:
        for key in DEFAULT_SETTINGS:
            if key in patch:
                self.settings[key] = patch[key]
        self.gpu.assignment = dict(self.settings["gpu_assignment"])
        if "module_folders" in patch or "module_gpus" in patch:
            self.registry.scan()
        write_json(self.home / "settings.json", self.settings)
        self.emit({"type": "settings"})
        return self.settings

    # ---- projects
    def _recent_path(self) -> Path:
        return self.home / "recent.json"

    def recent(self) -> list[dict]:
        items = read_json(self._recent_path(), [])
        for it in items:
            it["exists"] = (Path(it["path"]) / "project.json").is_file()
        return items

    def _remember(self, project: Project) -> None:
        items = [it for it in read_json(self._recent_path(), []) if it["id"] != project.data.id
                 and it["path"] != str(project.root)]
        items.insert(0, {"id": project.data.id, "name": project.data.name, "path": str(project.root), "opened": now()})
        write_json(self._recent_path(), items[:50])

    def forget_recent(self, project_id: str) -> None:
        write_json(self._recent_path(), [it for it in read_json(self._recent_path(), []) if it["id"] != project_id])
        self.projects.pop(project_id, None)

    def keep_voice(self, project: Project, card_id: str, name: str) -> dict:
        """The voice of a voice-over card goes to the library: its first recording as the sample, with its text."""
        rec = project.data.cards.get(card_id)
        version = project.version(card_id, rec.current) if rec and rec.current else None
        item = next((it for it in version.items if it.files), None) if version else None
        if item is None:
            raise AppError("card_no_result", card_id)
        return self.library.save_voice(None, {"name": name.strip() or project.data.name, "language": "",
                                              "transcript": str(item.data.get("spoken") or item.data.get("text") or "")},
                                       "voice.wav", (project.root / item.files[0].path).read_bytes())

    def create_project(self, name: str, parent: str | None, preset_id: str, theme_id: str | None = None) -> Project:
        # Two choices start a project (SPEC 10): the visual theme, then the preset. Both are written into
        # the project with their blocks, so the project does not change when the libraries are edited later.
        from . import presets
        folder = Path(parent).expanduser() if parent else config.default_projects_dir()
        if not theme_id:
            raise AppError("theme_required", preset_id)
        theme = presets.resolve_theme(theme_id, self.home)
        preset = self.presets.get(preset_id)
        project = Project.create(folder, name, Flow(id=preset.id, name=preset.name, cards=preset.cards))
        project.data.settings["preset"] = presets.resolve(preset)
        project.data.settings["theme"] = theme
        project.save()
        self.projects[project.data.id] = project
        self._remember(project)
        return project

    def open_project(self, path: str) -> Project:
        root = Path(path).expanduser()
        if root.name == "project.json":
            root = root.parent
        project = Project.load(root)
        self.projects[project.data.id] = project
        self._remember(project)
        return project

    def project(self, project_id: str) -> Project:
        if project_id not in self.projects:
            entry = next((it for it in read_json(self._recent_path(), []) if it["id"] == project_id), None)
            if entry is None:
                raise AppError("project_not_found", project_id, status=404)
            self.projects[project_id] = Project.load(Path(entry["path"]))
        return self.projects[project_id]

    def project_view(self, project: Project) -> dict:
        states = cards.compute_states(project)
        out_cards = []
        for c in project.data.flow.cards:
            rec = project.data.cards[c.id]
            job = self.queue.active_for_card(project.data.id, c.id)
            out_cards.append({**c.model_dump(), **states[c.id], "current": rec.current, "approved": rec.approved,
                              "versions": rec.versions, "last_error": rec.last_error,
                              "job": job.public() if job else None,
                              "module": self._module_id_or_none(self._card_role(c), project),
                              # cards that only compute (subtitles, mix) and input cards need no model
                              "needs_module": self._card_role(c) is not None})
        d = project.data
        return {"id": d.id, "name": d.name, "path": str(project.root), "created": d.created, "modified": d.modified,
                "settings": d.settings, "flow": {"id": d.flow.id, "name": d.flow.name}, "cards": out_cards}

    @staticmethod
    def _card_role(card) -> str | None:
        if card.kind == "task":
            from .tasks import TASKS
            return (TASKS[card.task]["roles"] or [None])[0] if card.task in TASKS else None
        return card.role

    def changed(self, project: Project) -> None:
        self.emit({"type": "project", "project_id": project.data.id})

    # ---- modules
    def module_for(self, role: str, project: Project | None = None) -> ModuleInfo:
        """Active module for a role: project override, then the global choice, then the first installed."""
        wanted = []
        if project is not None:
            wanted.append((project.data.settings.get("modules") or {}).get(role))
        wanted.append(self.settings["active_modules"].get(role))
        for mid in wanted:
            info = self.registry.modules.get(mid) if mid else None
            if info and role in info.manifest.roles and self.installer.installed(info):
                return info
        available = [m for m in self.registry.for_role(role) if self.installer.installed(m)]
        if not available:
            raise AppError("no_module_for_role", role, role=role)
        return available[0]

    def _module_id_or_none(self, role: str | None, project: Project) -> str | None:
        if not role:
            return None
        try:
            return self.module_for(role, project).manifest.id
        except AppError:
            return None

    def modules_view(self) -> dict:
        out = []
        for info in self.registry.modules.values():
            m = info.manifest
            mp = self.runner.running(m.id)
            st = self.installer.state(info)
            out.append({"id": m.id, "name": m.name, "version": m.version, "roles": m.roles,
                        "vram_mb": sum(m.requirements.parts), "vram_parts_mb": m.requirements.parts,
                        "has_test": bool(m.test), "running": mp is not None,
                        "port": mp.port if mp else None, "capabilities": m.capabilities,
                        "needs_install": m.needs_install, "installed": self.installer.installed(info),
                        "install": st, "endpoint": info.endpoint, "endpoint_kind": info.endpoint_kind,
                        "endpoint_model": info.endpoint_model,
                        "gpus": m.requirements.whole_gpus, "gpu_choice": info.gpu_choice,
                        "license": m.license.model_dump() if m.license else None,
                        "last_test": (self.settings.get("tests") or {}).get(m.id)})
        active = {}
        from .flows import ROLES
        for role in ROLES:
            try:
                active[role] = self.module_for(role).manifest.id
            except AppError:
                active[role] = None
        return {"modules": out, "active": active, "problems": self.registry.problems,
                "profiles": self.settings.get("profiles") or {}}

    # ---- installing and managing modules (SPEC 5)
    def _info(self, module_id: str) -> ModuleInfo:
        info = self.registry.modules.get(module_id)
        if info is None:
            raise AppError("module_not_found", module_id, status=404)
        return info

    def install_module(self, module_id: str, accept_license: bool, weights_path: str | None,
                       verify_existing: bool, answers: dict | None = None,
                       existing_python: str | None = None) -> Job:
        info = self._info(module_id)
        if any(j.active and j.kind == "install" and j.module_id == module_id for j in self.queue.jobs.values()):
            raise AppError("install_running", module_id)
        job = Job(id=new_job_id(), kind="install", role=info.manifest.roles[0], module_id=module_id)

        async def work(job: Job) -> Any:
            job.state = "running"
            try:
                return await self.installer.install(
                    info, accept_license=accept_license, weights_path=weights_path, verify_existing=verify_existing,
                    progress=lambda p, m: self.queue.progress(job, p, m), cancelled=lambda: job.cancel_requested,
                    answers=answers, existing_python=existing_python)
            finally:
                self.emit({"type": "settings"})

        return self.queue.submit(job, work)

    async def uninstall_module(self, module_id: str, delete_weights: bool) -> None:
        info = self._info(module_id)
        await self.gpu.unload(module_id)
        await self.runner.stop(module_id)
        if info.endpoint:
            path = self.home / "endpoints.json"
            write_json(path, [e for e in read_json(path, []) if e["id"] != module_id])
            self.registry.scan()
        else:
            self.installer.uninstall(info, delete_weights)
        self.emit({"type": "settings"})

    async def set_module_gpus(self, module_id: str, gpus: list[int]) -> None:
        """Cards for a model whose engine lets the user choose them (the engine decides their order itself)."""
        info = self._info(module_id)
        if not info.gpu_choice:
            raise AppError("module_no_gpu_choice", module_id)
        known = {d.index for d in self.gpu.devices}
        if not gpus or len(set(gpus)) != len(gpus) or any(g not in known for g in gpus):
            raise AppError("gpu_missing", str(gpus), module=module_id, gpu=",".join(map(str, gpus)))
        await self.gpu.unload(module_id)   # it has to start again on the new cards
        await self.runner.stop(module_id)
        self.update_settings({"module_gpus": {**self.settings["module_gpus"], module_id: gpus}})

    async def probe_endpoint(self, kind: str, url: str, api_key: str = "") -> dict:
        """Ask a server what it offers. Returns the address to store and, for OpenAI/Ollama servers, the model names."""
        import httpx
        url = url.strip().rstrip("/")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        if kind == "addmixer":
            tries = [(url, "/v1/capabilities")]
        elif kind == "ollama":
            tries = [(url, "/api/tags")]
        elif kind == "openai":  # the base address usually ends with /v1, but people paste it both ways
            tries = [(url, "/models"), (url + "/v1", "/models")]
        else:
            raise AppError("endpoint_unknown_kind", kind)
        last = ""
        async with httpx.AsyncClient(timeout=10, headers=headers) as client:
            for base, path in tries:
                try:
                    r = await client.get(base + path)
                    if r.status_code in (401, 403):
                        raise AppError("endpoint_unauthorized", base)
                    data = r.raise_for_status().json()
                except (httpx.HTTPError, ValueError) as e:
                    last = f"{base}{path}: {e}"
                    continue
                if kind == "addmixer":
                    return {"url": base, "models": [], "capabilities": data}
                if kind == "ollama":
                    return {"url": base, "models": sorted(m["name"] for m in data.get("models", []))}
                return {"url": base, "models": sorted(m["id"] for m in data.get("data", []))}
        raise AppError("module_unreachable", last)

    async def add_endpoint(self, name: str, url: str, vram_mb: int = 0, kind: str = "addmixer", model: str = "",
                           api_key: str = "", vision: bool = False) -> dict:
        """Own HTTP endpoint: a server the user runs, on this or another computer. It may speak the module
        contract itself, or the OpenAI or Ollama chat format (then it serves the roles LLM and, if ticked, Vision)."""
        from .flows import ROLES
        probe = await self.probe_endpoint(kind, url, api_key)
        url, model, capabilities = probe["url"], model.strip(), {}
        if kind == "addmixer":
            caps = probe["capabilities"]
            roles = [r for r in caps.get("roles", []) if r in ROLES]
            capabilities = caps.get("capabilities", {})
            if not roles:
                raise AppError("endpoint_no_roles", url)
        else:
            if not model and len(probe["models"]) == 1:
                model = probe["models"][0]
            if not model:
                raise AppError("endpoint_model_required", url)
            if probe["models"] and model not in probe["models"]:
                raise AppError("endpoint_model_missing", model, model=model)
            if kind == "ollama" and not vision:
                vision = await self._ollama_has_vision(url, model)
            roles = ["llm", "vision"] if vision else ["llm"]
            capabilities = {"schema": True}
        path = self.home / "endpoints.json"
        entry = {"id": "endpoint_" + new_job_id()[:8], "name": name.strip() or model or url, "url": url, "roles": roles,
                 "vram_mb": vram_mb, "capabilities": capabilities, "kind": kind}
        if kind != "addmixer":
            entry.update(model=model, api_key=api_key)
        write_json(path, read_json(path, []) + [entry])
        self.registry.scan()
        self.emit({"type": "settings"})
        return {k: v for k, v in entry.items() if k != "api_key"}

    # ---- a role served by a provider's API (decisions 75, 76)
    def api_view(self) -> dict:
        from .registry import api_providers
        chosen = {e["roles"][0]: {"provider": e["provider"], "model": e["model"]}
                  for e in read_json(self.home / "endpoints.json", []) if e.get("kind") == "api"}
        return {"providers": {role: [{"id": x["id"], "name": x["name"], "model": x.get("model", "")} for x in spec["providers"]]
                              for role, spec in api_providers().items()}, "chosen": chosen}

    async def set_api(self, role: str, provider: str, model: str, api_key: str) -> None:
        """Serve a role with a provider's model. The key is kept in endpoints.json in the user data folder, which
        only the user can read; an empty key keeps the one already stored for this provider."""
        from .registry import api_providers
        if not any(x["id"] == provider for x in (api_providers().get(role) or {}).get("providers") or []):
            raise AppError("api_provider_unknown", provider, role=role)
        mid, path, model = f"api_{role}", self.home / "endpoints.json", model.strip()
        entries = read_json(path, [])
        old = next((e for e in entries if e["id"] == mid), None)
        key = api_key.strip() or (old["api_key"] if old and old["provider"] == provider else "")
        if not model or not key:
            raise AppError("api_incomplete", role, role=role)
        await self.gpu.unload(mid)
        await self.runner.stop(mid)   # it starts again with the new model and key
        write_json(path, [e for e in entries if e["id"] != mid]
                   + [{"id": mid, "kind": "api", "roles": [role], "provider": provider, "model": model, "api_key": key}])
        self.registry.scan()
        active = self.settings["active_modules"].get(role)
        changes = {"active_modules": {**self.settings["active_modules"], role: mid}}
        if active != mid:
            changes["api_previous"] = {**self.settings["api_previous"], role: active}
        self.update_settings(changes)

    async def clear_api(self, role: str) -> None:
        """Back to the model the role had before the API was switched on."""
        mid, path = f"api_{role}", self.home / "endpoints.json"
        await self.gpu.unload(mid)
        await self.runner.stop(mid)
        write_json(path, [e for e in read_json(path, []) if e["id"] != mid])
        self.registry.scan()
        previous = dict(self.settings["api_previous"])
        active = {**self.settings["active_modules"], role: previous.pop(role, None)}
        self.update_settings({"active_modules": {r: m for r, m in active.items() if m}, "api_previous": previous})

    @staticmethod
    async def _ollama_has_vision(url: str, model: str) -> bool:
        import httpx
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.post(url + "/api/show", json={"model": model})
                return "vision" in (r.raise_for_status().json().get("capabilities") or [])
        except (httpx.HTTPError, ValueError):
            return False

    def set_active(self, role: str, module_id: str) -> None:
        info = self._info(module_id)
        if role not in info.manifest.roles:
            raise AppError("module_wrong_role", module_id, role=role)
        if not self.installer.installed(info):
            raise AppError("module_not_installed", module_id)
        self.update_settings({"active_modules": {**self.settings["active_modules"], role: module_id}})

    def save_profile(self, name: str) -> None:
        """A profile is the current choice of active modules under a name, switched back with one click."""
        from .flows import ROLES
        current = {}
        for role in ROLES:
            try:
                current[role] = self.module_for(role).manifest.id
            except AppError:
                pass
        self.update_settings({"profiles": {**self.settings["profiles"], name.strip(): current}})

    def apply_profile(self, name: str) -> None:
        profile = self.settings["profiles"].get(name)
        if profile is None:
            raise AppError("profile_not_found", name, status=404)
        self.update_settings({"active_modules": {**self.settings["active_modules"], **profile}})

    def delete_profile(self, name: str) -> None:
        self.update_settings({"profiles": {k: v for k, v in self.settings["profiles"].items() if k != name}})

    def test_module(self, module_id: str) -> Job:
        info = self.registry.modules.get(module_id)
        if info is None:
            raise AppError("module_not_found", module_id, status=404)
        test = info.manifest.test
        if not self.installer.installed(info):
            raise AppError("module_not_installed", module_id)
        if not test:
            raise AppError("module_has_no_test", module_id)
        job = Job(id=new_job_id(), kind="test", role=test["role"], module_id=module_id)

        async def work(job: Job) -> Any:
            async with self.gpu.lease(info) as (mp, device):
                job.state, job.device = "running", device.name
                self.emit({"type": "gpu"})
                files = {name: await self.runner.upload(mp, Path(info.dir) / rel)
                         for name, rel in (test.get("files") or {}).items()}  # sample inputs kept with the module
                request = {"role": test["role"], "function": test.get("function"), "params": test.get("params") or {},
                           "files": files}
                result, mjob = await self.runner.run_job(mp, request, lambda p, m: self.queue.progress(job, p, m),
                                                         lambda: job.cancel_requested)
                await self.runner.forget_job(mp, mjob)
                return {"meta": result.get("meta"), "files": [f["name"] for f in result.get("files") or []]}

        return self.queue.submit(job, self._with_gpu_events(work))

    def _with_gpu_events(self, work):
        async def wrapped(job: Job):
            try:
                return await work(job)
            finally:
                self.emit({"type": "gpu"})
        return wrapped

    # ---- task cards: text cards that call several roles (tasks.py)
    def _task_context(self, project: Project, card, inputs: dict, params: dict, item_id: str | None,
                      job: Job | None = None):
        from .tasks import TaskContext
        written: list[Path] = []

        def has_role(role: str) -> bool:
            return self._module_id_or_none(role, project) is not None

        def profile(role: str) -> dict:
            try:
                return self.module_for(role, project).manifest.prompt_profile
            except AppError:
                return {}

        span = {"lo": 0.0, "width": 0.01}

        def progress(p: float, msg: str, span_width: float = 0.01, **kw) -> None:
            span["lo"], span["width"] = p, kw.get("span", span_width)
            if job is not None:
                self.queue.progress(job, p, msg)

        def capabilities(role: str) -> dict:
            try:
                return self.module_for(role, project).manifest.capabilities
            except AppError:
                return {}

        async def role(name: str, request_params: dict, files: dict[str, Path] | None = None,
                       function: str | None = None, keep_files: bool = False) -> dict:
            info = self.module_for(name, project)
            async with self.gpu.lease(info) as (mp, device):
                if job is not None:
                    job.state, job.device = "running", device.name
                    self.emit({"type": "gpu"})
                    self.emit({"type": "job", "job": job.public()})
                file_ids = {k: await self.runner.upload(mp, path) for k, path in (files or {}).items()}
                request = {"role": name, "function": function, "params": request_params, "files": file_ids}
                lo, width, label = span["lo"], span["width"], (job.message if job else "")
                result, mjob = await self.runner.run_job(
                    mp, request,
                    lambda p, m: job is not None and self.queue.progress(job, lo + width * p, f"{label} · {m}" if m and width > 0.02 else (m or label)),
                    lambda: bool(job and job.cancel_requested))
                saved = []
                if keep_files:  # result files go into the project; a failed card removes them again
                    for f in result.get("files") or []:
                        dest, rel = project.new_file_path(card.id, f["name"])
                        written.append(dest)
                        await self.runner.download(mp, mjob, f["name"], dest)
                        saved.append(FileRef(path=rel, name=f["name"], kind=f.get("kind", "other")))
                await self.runner.forget_job(mp, mjob)
                return {**result, "saved": saved}

        ctx = TaskContext(project, card, inputs, params, item_id, role, has_role, progress, profile, capabilities)
        ctx.written = written
        ctx.brand = self.brand_for(project)
        ctx.library = self.library
        return ctx

    def brand_for(self, project: Project) -> dict | None:
        """The brand kit chosen in the project's approved brief, if any."""
        if "brief" not in project.data.cards:
            return None
        usable = cards.compute_states(project)["brief"]["usable"]
        if usable is None:
            return None
        brief = project.version("brief", usable).items[0].data or {}
        return self.library.for_project(project, brief.get("brand"))

    def card_prompt(self, project: Project, card_id: str) -> dict:
        """The prompt a task card would send, layer by layer, so the user can read and change it (SPEC 9)."""
        from .tasks import TASKS
        card = project.data.flow.card(card_id)
        if card.kind != "task":
            raise AppError("card_has_no_prompt", card_id)
        inputs = cards.require_runnable(project, card_id)
        if TASKS[card.task]["prompt"] is None:
            raise AppError("card_has_no_prompt", card_id)
        return TASKS[card.task]["prompt"](self._task_context(project, card, inputs, {}, None))

    def _run_task_card(self, project: Project, card, user_params: dict | None, item_id: str | None) -> Job:
        from .tasks import TASKS
        task = TASKS[card.task]
        pid, card_id = project.data.id, card.id
        if self.queue.active_for_card(pid, card_id):
            raise AppError("card_busy", card_id)
        inputs = cards.require_runnable(project, card_id)
        rec = project.data.cards[card_id]
        base = project.version(card_id, rec.current) if rec.current else None
        if base is not None and base.inputs != inputs:
            base = None
        if item_id is not None and base is None:
            raise AppError("card_result_stale", card_id)
        # a card that only computes (subtitles, mix) needs no model
        info = self.module_for(task["roles"][0], project) if task["roles"] else None
        user_params = dict(user_params or {})
        job = Job(id=new_job_id(), kind="card", role=task["roles"][0] if task["roles"] else "core",
                  module_id=info.manifest.id if info else "core", project_id=pid, card_id=card_id, item_id=item_id)

        async def work(job: Job) -> Any:
            ctx = self._task_context(project, card, inputs, user_params, item_id, job)
            try:
                produced = await task["run"](ctx)
                items = produced if isinstance(produced, list) else [produced]
                if item_id is not None and isinstance(produced, list):   # one element again: the others stay
                    new = {it.id: it for it in items}
                    items = [new.get(it.id, it) for it in base.items]
                for key in ("texts",):   # the user's own wording per element is remembered like the prompts
                    if base is not None and isinstance(base.params.get(key), dict):
                        user_params[key] = {**base.params[key], **(user_params.get(key) or {})}
                params = user_params
                if base is not None and isinstance(base.params.get("prompts"), dict):
                    params = {**user_params, "prompts": {**base.params["prompts"], **(user_params.get("prompts") or {})}}
                v = project.add_version(card_id, origin="regenerate" if item_id else "run", inputs=inputs,
                                        params=params, items=items, regenerated_item=item_id)
                return {"version": v.n}
            except BaseException as e:
                for path in ctx.written:
                    path.unlink(missing_ok=True)
                if isinstance(e, AppError) and e.code != "job_cancelled":
                    project.data.cards[card_id].last_error = {**e.to_dict(), "at": now()}
                    project.save()
                raise
            finally:
                self.changed(project)

        return self.queue.submit(job, self._with_gpu_events(work))

    async def upscale_file(self, src: Path, dest_dir: Path, scale: float, on_progress=None, cancelled=None) -> Path:
        """Enlarge a picture or a video with the active Upscale module. Out of VRAM or any other failure is
        raised as an error with its cause; nothing that exists is changed (SPEC 10)."""
        info = self.module_for("upscale")
        async with self.gpu.lease(info) as (mp, _device):
            self.emit({"type": "gpu"})
            fid = await self.runner.upload(mp, src)
            result, mjob = await self.runner.run_job(
                mp, {"role": "upscale", "function": None, "params": {"scale": scale}, "files": {"input": fid}},
                on_progress or (lambda p, m: None), cancelled or (lambda: False))
            try:
                produced = next(iter(result.get("files") or []), None)
                if produced is None:
                    raise AppError("module_error", "the upscale module returned no file", module=info.manifest.id)
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = dest_dir / f"{src.stem}_x{scale:g}{Path(produced['name']).suffix}"
                await self.runner.download(mp, mjob, produced["name"], dest)
                return dest
            finally:
                await self.runner.forget_job(mp, mjob)

    def upscale_tool(self, name: str, data: bytes, scale: float) -> Job:
        """The separate upscale tool (SPEC 12): any picture or video, outside of a project."""
        from .project import safe_folder_name
        folder = self.home / "tools" / "upscale"
        folder.mkdir(parents=True, exist_ok=True)
        src = folder / f"{new_job_id()[:8]}_{safe_folder_name(Path(name).name)}"
        src.write_bytes(data)
        info = self.module_for("upscale")
        job = Job(id=new_job_id(), kind="tool", role="upscale", module_id=info.manifest.id)

        async def work(job: Job) -> Any:
            job.state = "running"
            try:
                out = await self.upscale_file(src, folder, scale, lambda p, m: self.queue.progress(job, p, m),
                                              lambda: job.cancel_requested)
                return {"file": out.name, "path": str(out)}
            finally:
                src.unlink(missing_ok=True)

        return self.queue.submit(job, self._with_gpu_events(work))

    def add_source_file(self, project: Project, name: str, chunks) -> dict:
        """Copy a file the user chose into the project, so the project stays complete when moved."""
        from . import documents
        kind = documents.kind_of(name)
        if kind is None:
            raise AppError("source_unsupported", name, name=name)
        from .project import safe_folder_name
        entry_id = new_job_id()[:8]
        rel = f"sources/{entry_id}_{safe_folder_name(Path(name).name)}"
        dest = project.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as f:
            for chunk in chunks:
                f.write(chunk)
        return {"id": entry_id, "kind": kind, "name": Path(name).name, "path": rel}

    async def crop_source(self, project: Project, rel: str, x: float, y: float, w: float, h: float) -> dict:
        """The part of a source photo the user framed (fractions of its sides), as a file of its own next to the
        original; the later cards get this file."""
        from .tasks import _ffmpeg
        src = project.resolve_file(rel)
        x, y = min(max(x, 0.0), 0.98), min(max(y, 0.0), 0.98)
        w, h = min(max(w, 0.02), 1 - x), min(max(h, 0.02), 1 - y)
        out = f"sources/crops/{src.stem}_{round(x * 1000)}_{round(y * 1000)}_{round(w * 1000)}_{round(h * 1000)}.png"
        dest = project.root / out
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not await _ffmpeg(["-i", str(src), "-vf", f"crop=iw*{w}:ih*{h}:iw*{x}:ih*{y}", "-frames:v", "1", str(dest)]):
            raise AppError("source_unsupported", rel, name=src.name)
        return {"path": out}

    # ---- running cards
    def run_card(self, project: Project, card_id: str, user_params: dict | None = None,
                 item_id: str | None = None) -> Job:
        card = project.data.flow.card(card_id)
        if card.kind == "task":
            return self._run_task_card(project, card, user_params, item_id)
        if card.kind != "job":
            raise AppError("card_not_runnable", card_id)
        pid = project.data.id
        if self.queue.active_for_card(pid, card_id):
            raise AppError("card_busy", card_id)
        inputs = cards.require_runnable(project, card_id)
        plan = cards.item_plan(project, card, inputs)
        base = None
        if item_id is not None:
            rec = project.data.cards[card_id]
            base = project.version(card_id, rec.current) if rec.current else None
            if base is None or base.inputs != inputs or base.item(item_id) is None:
                raise AppError("card_result_stale", card_id)
            plan = [p for p in plan if p[0] == item_id]
            if not plan:
                raise AppError("item_not_found", item_id, status=404)
        if not plan:
            raise AppError("card_nothing_to_do", card_id)
        info = self.module_for(card.role, project)
        user_params = dict(user_params or {})
        job = Job(id=new_job_id(), kind="card", role=card.role, module_id=info.manifest.id, project_id=pid,
                  card_id=card_id, item_id=item_id)

        async def work(job: Job) -> Any:
            written: list[Path] = []
            try:
                async with self.gpu.lease(info) as (mp, device):
                    job.state, job.device = "running", device.name
                    self.emit({"type": "gpu"})
                    self.emit({"type": "job", "job": job.public()})
                    new_items: list[Item] = []
                    for idx, (iid, element) in enumerate(plan):
                        params, files = cards.build_request(project, card, inputs, iid, element, user_params)
                        file_ids = {name: await self.runner.upload(mp, project.root / ref.path)
                                    for name, ref in files.items()}
                        request = {"role": card.role, "function": card.function, "params": params, "files": file_ids}

                        def on_progress(p: float, msg: str, idx=idx) -> None:
                            self.queue.progress(job, (idx + p) / len(plan), msg)

                        result, mjob = await self.runner.run_job(mp, request, on_progress,
                                                                 lambda: job.cancel_requested)
                        schema = params.get("schema") if isinstance(params, dict) else None
                        if schema:
                            try:
                                jsonschema.validate(result.get("data"), schema)
                            except jsonschema.ValidationError as e:
                                raise AppError("invalid_response", e.message, module=info.manifest.id) from e
                        refs = []
                        for f in result.get("files") or []:
                            dest, rel = project.new_file_path(card_id, f["name"])
                            written.append(dest)
                            await self.runner.download(mp, mjob, f["name"], dest)
                            refs.append(FileRef(path=rel, name=f["name"], kind=f.get("kind", "other")))
                        await self.runner.forget_job(mp, mjob)
                        new_items.append(Item(id=iid, data=result.get("data"), files=refs,
                                              meta=result.get("meta") or {}))
                if base is not None:
                    items = [new_items[0] if it.id == item_id else it for it in base.items]
                    origin = "regenerate"
                else:
                    items, origin = new_items, "run"
                v = project.add_version(card_id, origin=origin, inputs=inputs, params=user_params, items=items,
                                        regenerated_item=item_id)
                return {"version": v.n}
            except BaseException as e:
                # SPEC 10: a failed task leaves approved results untouched; the card simply has no new version.
                for path in written:
                    path.unlink(missing_ok=True)
                if isinstance(e, AppError) and e.code != "job_cancelled":
                    project.data.cards[card_id].last_error = {**e.to_dict(), "at": now()}
                    project.save()
                raise
            finally:
                self.changed(project)

        return self.queue.submit(job, self._with_gpu_events(work))
