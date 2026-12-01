"""HTTP API used by the interface."""
from __future__ import annotations

import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, cards, config, presets, scene, timeline
from .core import Core
from .errors import AppError
from .flows import ROLES
from .storage import read_json


class CreateProject(BaseModel):
    name: str
    parent: str | None = None
    preset: str
    theme: str | None = None


class OpenProject(BaseModel):
    path: str


class RunCard(BaseModel):
    params: dict[str, Any] = {}
    item_id: str | None = None


class SubmitInput(BaseModel):
    data: dict[str, Any]


class SelectVersion(BaseModel):
    n: int


class InstallModule(BaseModel):
    accept_license: bool = False
    weights_path: str | None = None   # "I already have the weights"
    verify_existing: bool = True
    answers: dict[str, Any] = {}
    existing_python: str | None = None   # "I already have the environment"


class AddEndpoint(BaseModel):
    name: str = ""
    url: str
    vram_mb: int = 0
    kind: str = "addmixer"   # addmixer | openai | ollama
    model: str = ""
    api_key: str = ""
    vision: bool = False


class ApiModel(BaseModel):
    provider: str
    model: str
    api_key: str = ""


class SourceCrop(BaseModel):
    path: str
    x: float
    y: float
    w: float
    h: float


class SceneDoc(BaseModel):
    doc: dict[str, Any]
    history: dict[str, Any] | None = None


class ExportCommit(BaseModel):
    formats: list[str] = ["png"]
    quality: int = 90
    upscale: float = 0     # the upscale step of the Final card: 0 = none, 2 = twice the size


class EditCard(BaseModel):
    data: Any
    item_id: str | None = None


class ModuleGpus(BaseModel):
    gpus: list[int]


class ProbeEndpoint(BaseModel):
    kind: str = "addmixer"
    url: str
    api_key: str = ""


class Named(BaseModel):
    name: str


def create_app(core: Core | None = None, token: str | None = None, on_ready=None) -> FastAPI:
    token = token if token is not None else os.environ.get("ADDMIXER_TOKEN") or None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.core = core or Core()
        if on_ready:
            on_ready()
        yield
        await app.state.core.shutdown()

    app = FastAPI(title="add-mixer core", version=__version__, lifespan=lifespan)

    def C() -> Core:
        return app.state.core

    def authorised(given: str | None) -> bool:
        return token is None or (given is not None and hmac.compare_digest(given, token))

    @app.middleware("http")
    async def check_token(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            given = request.headers.get("x-addmixer-token") or request.query_params.get("token")
            if not authorised(given):
                return JSONResponse({"error": {"code": "unauthorised", "detail": "", "params": {}}}, status_code=401)
        return await call_next(request)

    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        return JSONResponse({"error": exc.to_dict()}, status_code=exc.status)

    # ---- general
    @app.get("/api/health")
    async def health():
        return {"ok": True, "version": __version__}

    @app.get("/api/meta")
    async def meta():
        return {"version": __version__, "roles": ROLES, "sizes": read_json(config.DATA_DIR / "sizes.json", []),
                "default_projects_dir": str(config.default_projects_dir())}

    @app.get("/api/settings")
    async def get_settings():
        return C().settings

    @app.put("/api/settings")
    async def put_settings(patch: dict[str, Any]):
        return C().update_settings(patch)

    # ---- projects
    @app.get("/api/projects")
    async def list_projects():
        return C().recent()

    @app.post("/api/projects")
    async def create_project(body: CreateProject):
        p = C().create_project(body.name, body.parent, body.preset, body.theme)
        return C().project_view(p)

    @app.post("/api/projects/open")
    async def open_project(body: OpenProject):
        return C().project_view(C().open_project(body.path))

    @app.delete("/api/projects/{pid}")
    async def forget_project(pid: str):
        """Removes the project from the list only; files on disk are not touched."""
        C().forget_recent(pid)
        return {"ok": True}

    @app.get("/api/projects/{pid}")
    async def get_project(pid: str):
        return C().project_view(C().project(pid))

    @app.get("/api/projects/{pid}/cards/{cid}/versions/{n}")
    async def get_version(pid: str, cid: str, n: int):
        p = C().project(pid)
        if cid not in p.data.cards:
            raise AppError("card_not_found", cid, status=404)
        v = p.version(cid, n)
        states = cards.compute_states(p)[cid]
        fresh = states["inputs_now"] is not None and v.inputs == states["inputs_now"]
        return {**v.model_dump(), "fresh": fresh}

    def _card(pid: str, cid: str):
        p = C().project(pid)
        if cid not in p.data.cards:
            raise AppError("card_not_found", cid, status=404)
        return p

    @app.post("/api/projects/{pid}/cards/{cid}/run")
    async def run_card(pid: str, cid: str, body: RunCard):
        p = _card(pid, cid)
        job = C().run_card(p, cid, body.params, body.item_id)
        C().changed(p)
        return job.public()

    @app.post("/api/projects/{pid}/cards/{cid}/submit")
    async def submit_input(pid: str, cid: str, body: SubmitInput):
        p = _card(pid, cid)
        cards.submit_input(p, cid, body.data)
        C().changed(p)
        return C().project_view(p)

    @app.post("/api/projects/{pid}/cards/{cid}/edit")
    async def edit_card(pid: str, cid: str, body: EditCard):
        p = _card(pid, cid)
        cards.edit_current(p, cid, body.data, body.item_id)
        C().changed(p)
        return C().project_view(p)

    @app.get("/api/projects/{pid}/cards/{cid}/defaults")
    async def card_defaults(pid: str, cid: str):
        return cards.input_defaults(_card(pid, cid), cid)

    @app.get("/api/projects/{pid}/cards/{cid}/prompt")
    async def card_prompt(pid: str, cid: str):
        return C().card_prompt(_card(pid, cid), cid)

    @app.post("/api/projects/{pid}/sources")
    async def add_source(pid: str, name: str, request: Request):
        p = C().project(pid)
        body = await request.body()
        return C().add_source_file(p, name, [body])

    @app.post("/api/projects/{pid}/sources/crop")
    async def crop_source(pid: str, body: SourceCrop):
        return await C().crop_source(C().project(pid), body.path, body.x, body.y, body.w, body.h)

    # ---- editor and export (scene.py)
    def _inputs(p, cid: str) -> dict:
        return cards.require_runnable(p, cid)

    @app.get("/api/projects/{pid}/cards/{cid}/draft")
    async def get_draft(pid: str, cid: str):
        p = _card(pid, cid)
        return scene.get_draft(p, cid, _inputs(p, cid), C().brand_for(p))

    @app.put("/api/projects/{pid}/cards/{cid}/draft")
    async def put_draft(pid: str, cid: str, body: SceneDoc):
        scene.put_draft(_card(pid, cid), cid, body.doc, body.history)
        return {"saved": True}

    @app.post("/api/projects/{pid}/cards/{cid}/draft/rebuild")
    async def rebuild_draft(pid: str, cid: str):
        p = _card(pid, cid)
        return scene.rebuild_draft(p, cid, _inputs(p, cid), C().brand_for(p))

    @app.post("/api/projects/{pid}/cards/{cid}/snapshot")
    async def snapshot(pid: str, cid: str):
        p = _card(pid, cid)
        scene.snapshot(p, cid, _inputs(p, cid))
        C().changed(p)
        return C().project_view(p)

    @app.get("/api/effects/{effect_id}/file")
    async def effect_file(effect_id: str):
        entry = next((e for e in presets.effects(C().home) if e["id"] == effect_id and e.get("file")), None)
        if entry is None or not Path(entry["file"]).is_file():
            raise AppError("file_not_found", effect_id, status=404)
        return FileResponse(entry["file"])

    @app.post("/api/projects/{pid}/assets")
    async def add_asset(pid: str, name: str, request: Request):
        return scene.add_asset(C().project(pid), name, await request.body())

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str):
        job = C().queue.jobs.get(job_id)
        if job is None:
            raise AppError("job_not_found", job_id, status=404)
        return {**job.public(), "result": job.result if job.state == "done" else None}

    @app.post("/api/projects/{pid}/cards/{cid}/export/start")
    async def export_start(pid: str, cid: str):
        p = _card(pid, cid)
        _inputs(p, cid)
        scene.start_export(p, cid)
        return {"started": True}

    @app.post("/api/projects/{pid}/cards/{cid}/export/frame")
    async def export_frame(pid: str, cid: str, page: str, size: str, request: Request):
        scene.add_frame(_card(pid, cid), cid, page, size, await request.body())
        return {"saved": True}

    @app.post("/api/projects/{pid}/cards/{cid}/export/commit")
    async def export_commit(pid: str, cid: str, body: ExportCommit):
        from .tasks import _ffmpeg
        p = _card(pid, cid)
        await scene.commit_export(p, cid, _inputs(p, cid), body.formats, body.quality, _ffmpeg, C().upscale_file, body.upscale)
        C().changed(p)
        return C().project_view(p)

    # ---- video render: preview and final (timeline.py)
    def _editor_version(p) -> int:
        usable = cards.compute_states(p)["editor"]["usable"]
        if usable is None:
            raise AppError("card_locked", "editor", blocked_by=["editor"])
        return usable

    @app.get("/api/projects/{pid}/cards/{cid}/timeline")
    async def draft_timeline(pid: str, cid: str):
        """The timeline of the editor's working copy, with light copies of the clips for playback."""
        from .tasks import _ffmpeg
        p = _card(pid, cid)
        inputs = _inputs(p, cid)
        tl = timeline.build_from(p, scene.get_draft(p, cid, inputs, C().brand_for(p))["doc"], inputs)
        tl.pop("doc")
        tl["proxies"] = await timeline.proxies(p, tl, _ffmpeg)
        return tl

    @app.post("/api/projects/{pid}/cards/{cid}/render/start")
    async def render_start(pid: str, cid: str):
        from .tasks import _ffmpeg
        p = _card(pid, cid)
        _inputs(p, cid)
        quality = (p.data.flow.card(cid).params or {}).get("quality", "final")
        return await timeline.start(p, cid, _editor_version(p), quality, _ffmpeg)

    @app.get("/api/projects/{pid}/cards/{cid}/render/plan")
    async def render_plan(pid: str, cid: str):
        plan = read_json(timeline._work(_card(pid, cid), cid) / "plan.json")
        if plan is None:
            raise AppError("card_nothing_to_do", cid, status=404)
        return plan

    @app.post("/api/projects/{pid}/cards/{cid}/render/commit")
    async def render_commit(pid: str, cid: str, body: ExportCommit):
        from .tasks import _ffmpeg
        p = _card(pid, cid)
        await timeline.commit(p, cid, _inputs(p, cid), body.formats, _ffmpeg, C().upscale_file, body.upscale)
        C().changed(p)
        return C().project_view(p)

    # ---- the separate upscale tool
    @app.post("/api/tools/upscale")
    async def upscale_tool(name: str, request: Request, scale: float = 2.0):
        return C().upscale_tool(name, await request.body(), scale).public()

    @app.get("/api/tools/upscale/{file_name}")
    async def upscale_result(file_name: str):
        path = (C().home / "tools" / "upscale" / Path(file_name).name)
        if not path.is_file():
            raise AppError("file_not_found", file_name, status=404)
        return FileResponse(path, filename=path.name)

    @app.get("/api/lists")
    async def lists():
        from . import prompts
        out = {name: prompts.data_list(name) for name in ("sizes", "industries", "tones")}
        # the languages of the ad are the ones the active TTS module supports
        try:
            tts = C().module_for("tts").manifest.capabilities.get("languages") or []
        except AppError:
            tts = []
        out["languages"] = [{"id": code} for code in tts]
        out["brand_kits"] = [{"id": k["id"], "name": k["name"]} for k in C().library.kits()]
        out["voices"] = [{"id": v["id"], "name": v["name"]} for v in C().library.voices()]
        return out

    # ---- libraries: brand kits and LoRA
    @app.get("/api/brand-kits")
    async def brand_kits():
        return C().library.kits()

    @app.post("/api/brand-kits")
    async def save_brand_kit(body: dict[str, Any]):
        return C().library.save_kit(body.get("id"), body)

    @app.post("/api/brand-kits/{kit_id}/logo")
    async def brand_logo(kit_id: str, name: str, request: Request):
        return C().library.set_logo(kit_id, name, await request.body())

    @app.get("/api/brand-kits/{kit_id}/logo")
    async def get_brand_logo(kit_id: str):
        return FileResponse(C().library.logo_file(kit_id))

    @app.delete("/api/brand-kits/{kit_id}")
    async def delete_brand_kit(kit_id: str):
        C().library.delete_kit(kit_id)
        return {"deleted": True}

    # ---- blocks and presets
    def _preset_view(p, look=None):
        c = C()
        v = presets.view(p, lambda role: c._module_id_or_none(role, None) is not None)
        if look is not None:   # the preset drawn on example data in the chosen theme: the strip of its scenes
            v["sample"] = scene.sample_document(presets.resolve(p), "1080x1920", look, p.category)
        return v

    @app.get("/api/presets")
    async def list_presets(theme: str = ""):
        look = presets.resolve_theme(theme or presets.themes()[0]["id"], C().home)
        return {"presets": [_preset_view(p, look) for p in C().presets.list()], "categories": presets.categories(C().home),
                "blocks": presets.blocks(), "scene_kinds": presets.scene_kinds(), "effects": presets.effects(C().home)}

    @app.get("/api/samples/{name}")
    async def sample_photo(name: str):
        path = config.DATA_DIR / "samples" / Path(name).name
        if not path.is_file():
            raise AppError("file_not_found", name, status=404)
        return FileResponse(path)

    # ---- visual themes: chosen before the preset
    @app.get("/api/themes")
    async def list_themes():
        home = C().home
        return {"categories": presets.theme_categories(),
                "themes": [{**t, "sample": scene.theme_sample(presets.resolve_theme(t["id"], home))} for t in presets.themes(home)]}

    @app.post("/api/themes/preview")
    async def preview_theme(body: dict[str, Any]):
        """A theme that is being made, drawn on the example data before it is saved."""
        return {"doc": scene.theme_sample(body)}

    @app.post("/api/themes")
    async def save_theme(body: dict[str, Any]):
        return presets.save_theme(C().home, body)

    @app.delete("/api/themes/{theme_id}")
    async def delete_theme(theme_id: str):
        presets.delete_theme(C().home, theme_id)
        return {"deleted": True}

    @app.post("/api/preset-categories")
    async def add_preset_category(body: Named):
        return C().presets.add_category(body.name)

    @app.post("/api/effects")
    async def add_effect(name: str, file: str, request: Request):
        return C().presets.add_effect(name, file, await request.body())

    @app.post("/api/presets")
    async def save_preset(body: dict[str, Any]):
        return _preset_view(C().presets.save(body))

    @app.post("/api/presets/import")
    async def import_preset(request: Request):
        return _preset_view(C().presets.import_file(await request.body()))

    @app.post("/api/presets/{preset_id}/duplicate")
    async def duplicate_preset(preset_id: str):
        return _preset_view(C().presets.duplicate(preset_id))

    @app.delete("/api/presets/{preset_id}")
    async def delete_preset(preset_id: str):
        C().presets.delete(preset_id)
        return {"deleted": True}

    @app.get("/api/presets/{preset_id}/export")
    async def export_preset(preset_id: str):
        from fastapi.responses import Response
        return Response(C().presets.export(preset_id), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{preset_id}.ampreset"'})

    @app.get("/api/voices")
    async def voices():
        return C().library.voices()

    @app.post("/api/voices")
    async def save_voice(request: Request, name: str, language: str = "", transcript: str = "", id: str = "",
                         file: str = ""):
        body = await request.body()
        return C().library.save_voice(id or None, {"name": name, "language": language, "transcript": transcript},
                                      file or None, body or None)

    @app.post("/api/projects/{pid}/cards/{cid}/keep-voice")
    async def keep_voice(pid: str, cid: str, name: str = ""):
        return C().keep_voice(_card(pid, cid), cid, name)

    @app.get("/api/voices/{voice_id}/sample")
    async def voice_sample(voice_id: str):
        v = C().library.voice(voice_id)
        if v is None:
            raise AppError("file_not_found", voice_id, status=404)
        return FileResponse(v["sample"])

    @app.delete("/api/voices/{voice_id}")
    async def delete_voice(voice_id: str):
        C().library.delete_voice(voice_id)
        return {"deleted": True}

    @app.get("/api/loras")
    async def loras():
        return C().library.loras()

    @app.post("/api/loras")
    async def save_lora(body: dict[str, Any]):
        return C().library.save_lora(body.get("id"), body)

    @app.delete("/api/loras/{lora_id}")
    async def delete_lora(lora_id: str):
        C().library.delete_lora(lora_id)
        return {"deleted": True}

    @app.post("/api/projects/{pid}/cards/{cid}/approve")
    async def approve(pid: str, cid: str):
        p = _card(pid, cid)
        cards.approve(p, cid)
        C().changed(p)
        return C().project_view(p)

    @app.post("/api/projects/{pid}/cards/{cid}/unapprove")
    async def unapprove(pid: str, cid: str):
        p = _card(pid, cid)
        cards.unapprove(p, cid)
        C().changed(p)
        return C().project_view(p)

    @app.post("/api/projects/{pid}/cards/{cid}/select")
    async def select(pid: str, cid: str, body: SelectVersion):
        p = _card(pid, cid)
        cards.select_version(p, cid, body.n)
        C().changed(p)
        return C().project_view(p)

    @app.get("/api/projects/{pid}/files/{path:path}")
    async def project_file(pid: str, path: str):
        return FileResponse(C().project(pid).resolve_file(path))

    # ---- jobs, GPU, modules
    @app.get("/api/jobs")
    async def jobs():
        return [j.public() for j in sorted(C().queue.jobs.values(), key=lambda j: j.created, reverse=True)]

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel(job_id: str):
        C().queue.cancel(job_id)
        return {"ok": True}

    @app.get("/api/gpu")
    async def gpu():
        return await asyncio.to_thread(C().gpu.snapshot)

    @app.get("/api/modules")
    async def modules():
        return C().modules_view()

    @app.post("/api/modules/{mid}/test")
    async def test_module(mid: str):
        return C().test_module(mid).public()

    @app.post("/api/modules/{mid}/unload")
    async def unload_module(mid: str):
        await C().gpu.unload(mid)
        await C().runner.stop(mid)
        C().emit({"type": "gpu"})
        return {"ok": True}

    @app.get("/api/system")
    async def system_scan():
        from . import system
        return await asyncio.to_thread(system.scan, C().storage_dir())

    @app.get("/api/modules/{mid}/plan")
    async def install_plan(mid: str):
        return await asyncio.to_thread(C().installer.plan, C()._info(mid))

    @app.post("/api/modules/{mid}/install")
    async def install(mid: str, body: InstallModule):
        return C().install_module(mid, body.accept_license, body.weights_path, body.verify_existing,
                                  body.answers, body.existing_python).public()

    @app.delete("/api/modules/{mid}")
    async def uninstall(mid: str, delete_weights: bool = False):
        await C().uninstall_module(mid, delete_weights)
        return {"ok": True}

    @app.post("/api/endpoints")
    async def add_endpoint(body: AddEndpoint):
        return await C().add_endpoint(body.name, body.url, body.vram_mb, body.kind, body.model, body.api_key,
                                      body.vision)

    @app.post("/api/modules/{module_id}/gpus")
    async def set_module_gpus(module_id: str, body: ModuleGpus):
        await C().set_module_gpus(module_id, body.gpus)
        return C().modules_view()

    @app.get("/api/api-models")
    async def api_models():
        return C().api_view()

    @app.put("/api/api-models/{role}")
    async def set_api_model(role: str, body: ApiModel):
        await C().set_api(role, body.provider, body.model, body.api_key)
        return C().api_view()

    @app.delete("/api/api-models/{role}")
    async def clear_api_model(role: str):
        await C().clear_api(role)
        return C().api_view()

    @app.post("/api/endpoints/probe")
    async def probe_endpoint(body: ProbeEndpoint):
        found = await C().probe_endpoint(body.kind, body.url, body.api_key)
        return {"url": found["url"], "models": found["models"]}

    @app.put("/api/active/{role}")
    async def set_active(role: str, body: Named):
        C().set_active(role, body.name)
        return C().modules_view()

    @app.post("/api/profiles")
    async def save_profile(body: Named):
        if not body.name.strip():
            raise AppError("profile_name_empty")
        C().save_profile(body.name)
        return C().modules_view()

    @app.post("/api/profiles/apply")
    async def apply_profile(body: Named):
        C().apply_profile(body.name)
        return C().modules_view()

    @app.delete("/api/profiles/{name}")
    async def delete_profile(name: str):
        C().delete_profile(name)
        return C().modules_view()

    @app.websocket("/api/events")
    async def events(ws: WebSocket):
        if not authorised(ws.query_params.get("token")):
            await ws.close(code=4401)
            return
        await ws.accept()
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        C().listeners.add(q)
        gone = asyncio.create_task(ws.receive())  # completes when the window disconnects
        try:
            while True:
                nxt = asyncio.create_task(q.get())
                done, _ = await asyncio.wait({gone, nxt}, return_when=asyncio.FIRST_COMPLETED)
                if gone in done:
                    nxt.cancel()
                    break
                await ws.send_json(nxt.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            gone.cancel()
            C().listeners.discard(q)

    if config.UI_DIST_DIR.is_dir():
        app.mount("/", StaticFiles(directory=config.UI_DIST_DIR, html=True), name="ui")
    return app
