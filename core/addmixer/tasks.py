"""Text cards that need more than one model call: the product card and the script (SPEC 8, 9, 10).

A task card reads the user's sources and approved earlier cards, calls the roles it needs through the
same module contract as every other card, and returns one result for the user to correct and approve.
"""
from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import Path
from typing import Any, Awaitable, Callable

import jsonschema

from . import config, documents, prompts, webpage
from .errors import AppError
from .project import Item, Project
from .storage import read_json

MAX_SOURCE_CHARS = 9000      # one source (a page, a PDF) inside the model's input
MAX_MATERIAL_CHARS = 26000   # all sources together
PAGE_IMAGES = 4              # pictures taken from one product page
LLM_CONTEXT = 16384


class TaskContext:
    """What a task gets from the core. `role` runs one request on the active module of a role."""

    def __init__(self, project: Project, card, inputs: dict[str, int], params: dict, item_id: str | None,
                 role: Callable[..., Awaitable[dict]], has_role: Callable[[str], bool],
                 progress: Callable[..., None], profile: Callable[[str], dict],
                 capabilities: Callable[[str], dict] | None = None):
        self.project, self.card, self.inputs, self.params, self.item_id = project, card, inputs, params, item_id
        self.role, self.has_role, self.progress, self.profile = role, has_role, progress, profile
        self.capabilities = capabilities or (lambda role: {})
        self.brand: dict | None = None   # brand kit chosen in the brief
        self.library = None              # the user's libraries (LoRA)

    def current_version(self):
        rec = self.project.data.cards[self.card.id]
        return self.project.version(self.card.id, rec.current) if rec.current else None

    def dep(self, card_id: str) -> Any:
        v = self.project.version(card_id, self.inputs[card_id])
        return v.items[0].data if v.items else None

    def current(self) -> Any:
        rec = self.project.data.cards[self.card.id]
        v = self.project.version(self.card.id, rec.current) if rec.current else None
        return v.items[0].data if v and v.items else None


async def llm_json(ctx: TaskContext, prompt: str, schema: dict, check: Callable[[Any], list[str]] | None = None,
                   retries: int = 2, expected_tokens: int = 900) -> tuple[Any, dict]:
    """Ask the LLM for an answer in a schema; the answer is validated and asked for again when wrong (SPEC 4.2)."""
    problems: list[str] = []
    for attempt in range(retries + 1):
        text = prompt
        if problems:
            text += ("\n\n## YOUR PREVIOUS ANSWER WAS REJECTED\n" + "\n".join(f"- {p}" for p in problems) +
                     "\nAnswer again and fix exactly these problems.")
        params = {"instruction": text, "schema": schema, "expected_tokens": expected_tokens, "num_ctx": LLM_CONTEXT}
        for key in ("seed", "temperature"):
            if ctx.params.get(key) is not None:
                params[key] = ctx.params[key] if key != "seed" else int(ctx.params[key]) + attempt
        result = await ctx.role("llm", params)
        data = result.get("data")
        try:
            jsonschema.validate(data, schema)
            problems = check(data) if check else []
        except jsonschema.ValidationError as e:
            problems = [f"The answer does not match the required structure: {e.message}"]
        if not problems:
            meta = dict(result.get("meta") or {})
            meta["attempts"] = attempt + 1
            return data, meta
    raise AppError("invalid_response", "; ".join(problems)[:600])


# ------------------------------------------------------------------ media helpers (FFmpeg is an external program)

async def _ffmpeg(args: list[str]) -> bool:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise AppError("ffmpeg_missing")
    proc = await asyncio.create_subprocess_exec(exe, "-y", "-loglevel", "error", *args,
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    return await proc.wait() == 0


async def audio_for_transcription(src: Path, dest: Path) -> Path | None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    ok = await _ffmpeg(["-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(dest)])
    return dest if ok and dest.is_file() and dest.stat().st_size > 1000 else None  # no audio track -> nothing


async def frame_of(src: Path, dest: Path) -> Path | None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    ok = await _ffmpeg(["-ss", "1", "-i", str(src), "-frames:v", "1", str(dest)]) or \
        await _ffmpeg(["-i", str(src), "-frames:v", "1", str(dest)])
    return dest if ok and dest.is_file() else None


# ------------------------------------------------------------------ product card

VISION_SCHEMA = {"type": "object", "required": ["description"], "properties": {"description": {"type": "string"}}}
VISION_QUESTION = ("Describe what is visible in this picture for someone preparing an advertisement: the object, "
                   "its colours and materials, the setting, any readable text. Describe only what you see; "
                   "do not guess the brand, price or features. Two to four sentences.")


def product_schema() -> dict:
    text = {"type": "string"}
    return {"type": "object",
            "required": ["name", "what_it_is", "purpose", "features", "price", "audience", "category"],
            "properties": {"name": text, "what_it_is": text, "purpose": text,
                           "features": {"type": "array", "items": text}, "price": text, "audience": text,
                           "category": {"type": "string", "enum": [x["id"] for x in prompts.data_list("industries")]}}}


PRODUCT_PROMPT = """You fill in a product card: the single source of truth about what is being advertised.
Use only the SOURCES below. Do not add anything from your own knowledge.
- name: the product's name as written in the sources.
- what_it_is: one sentence saying what kind of thing it is.
- purpose: what it is used for.
- features: every concrete feature, parameter and included item the sources state, one per entry, with its number or unit when given. Do not merge and do not skip any.
- price: exactly as stated, with currency; an empty string if the sources give no price.
- audience: who it is for, if the sources say so; otherwise an empty string.
- category: the industry that fits best.
Write the texts in {language}. An unknown field stays empty; never guess."""


def _clip(text: str, limit: int = MAX_SOURCE_CHARS) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " […]"


async def product(ctx: TaskContext) -> Item:
    src = ctx.dep("sources") or {}
    entries = list(src.get("entries") or [])
    project, work = ctx.project, ctx.project.root / "cards" / ctx.card.id / "work"
    material: list[dict] = []   # what the LLM reads
    photos: list[dict] = []     # what is visible in the pictures (SPEC 8)
    warnings: list[dict] = []   # sources that could not be used, shown to the user
    pictures: list[tuple[str, Path, str]] = []   # (label, file, project-relative path)
    # photos of the product without a background: marked in the sources, never shown in the ad as they are
    cutouts = {e.get("path") for e in entries if e.get("cutout")}
    recordings: list[tuple[str, Path]] = []
    if str(src.get("text") or "").strip():
        material.append({"source": "text", "kind": "text", "text": _clip(src["text"])})

    steps = max(1, len(entries))
    for i, e in enumerate(entries):
        kind, name = e.get("kind"), e.get("name") or e.get("url") or e.get("id")
        ctx.progress(0.25 * i / steps, f"reading {name}")
        try:
            if kind == "url":
                page = await webpage.fetch(e["url"])
                head = [f"Title: {page['title']}"] + [f"{k}: {v}" for k, v in page["product"].items()]
                if page["description"]:
                    head.append(f"Page description: {page['description']}")
                material.append({"source": page["url"], "kind": "url", "text": _clip("\n".join(head) + "\n\n" + page["text"])})
                saved = 0
                for n, img in enumerate(page["images"][:12]):
                    if saved >= PAGE_IMAGES:
                        break
                    dest = await webpage.download_image(img, project.root / "sources" / "web" / f"{e['id']}_{n + 1}")
                    if dest:
                        saved += 1
                        pictures.append((f"picture {saved} from {page['url']}", dest, dest.relative_to(project.root).as_posix()))
            elif kind in ("pdf", "docx", "srt", "text"):
                body = documents.read_document(project.resolve_file(e["path"]), kind)
                if body.strip():
                    material.append({"source": name, "kind": kind, "text": _clip(body)})
                else:
                    warnings.append({"source": name, "code": "source_empty"})
            elif kind == "image":
                pictures.append((name, project.resolve_file(e["path"]), e["path"]))
            elif kind in ("audio", "video"):
                path = project.resolve_file(e["path"])
                if e.get("transcribe", True):   # the user switches this off for recordings without speech
                    recordings.append((name, path))
                if kind == "video":
                    frame = await frame_of(path, work / f"{e['id']}_frame.jpg")
                    if frame:
                        pictures.append((f"frame from {name}", frame, frame.relative_to(project.root).as_posix()))
        except AppError as err:
            if err.code == "ffmpeg_missing":
                raise
            warnings.append({"source": name, "code": err.code, "detail": err.detail[:200]})

    if recordings and not ctx.has_role("transcription"):
        warnings += [{"source": n, "code": "no_module_for_role", "role": "transcription"} for n, _ in recordings]
        recordings = []
    for i, (name, path) in enumerate(recordings):
        ctx.progress(0.25 + 0.2 * i / len(recordings), f"transcribing {name}")
        wav = await audio_for_transcription(path, work / f"{path.stem}_16k.wav")
        if wav is None:
            continue  # a video without sound is not an error
        result = await ctx.role("transcription", {}, files={"audio": wav})
        said = str((result.get("data") or {}).get("text") or "").strip()
        if said:
            material.append({"source": name, "kind": "transcript", "text": _clip(said)})

    if pictures and not ctx.has_role("vision"):
        warnings += [{"source": n, "code": "no_module_for_role", "role": "vision"} for n, _, _ in pictures]
        pictures = []
    for i, (name, path, rel) in enumerate(pictures):
        ctx.progress(0.45 + 0.25 * i / len(pictures), f"looking at {name}")
        question = VISION_QUESTION
        if material:  # the card is written in the language of the sources, so the descriptions are too
            question += ("\nWrite the description in the same language as this text: \""
                         + material[0]["text"][:200].replace("\n", " ") + "\"")
        result = await ctx.role("vision", {"question": question, "schema": VISION_SCHEMA, "expected_tokens": 150},
                                files={"image": path})
        d = result.get("data") or {}
        shows = str(d.get("description") or d.get("text") or "").strip()
        if shows:
            photos.append({"file": rel, "name": name, "shows": shows, **({"cutout": True} if rel in cutouts else {})})

    if not material and not photos:
        raise AppError("sources_empty", "; ".join(f"{w['source']}: {w['code']}" for w in warnings)[:400])
    total, blocks = 0, []
    for m in material:
        room = MAX_MATERIAL_CHARS - total
        if room < 500:
            warnings.append({"source": m["source"], "code": "source_too_long"})
            continue
        body = _clip(m["text"], room)
        total += len(body)
        blocks.append(f"### Source: {m['source']} ({m['kind']})\n{body}")
    if photos:
        blocks.append("### What the pictures show\n" + "\n".join(f"- {p['name']}: {p['shows']}" for p in photos))
    ctx.progress(0.72, "filling in the product card")
    language = prompts.language_name(src.get("language") or ctx.project.data.settings.get("language"))
    if not (src.get("language") or ctx.project.data.settings.get("language")):
        language = "the language of the sources"
    prompt = ctx.params.get("prompt") or PRODUCT_PROMPT.format(language=language)
    data, meta = await llm_json(ctx, prompts.with_data(prompt, sources="\n\n".join(blocks)), product_schema(),
                                expected_tokens=700)
    data["photos"] = photos
    meta["sources_used"] = [{"source": m["source"], "kind": m["kind"], "chars": len(m["text"])} for m in material]
    meta["warnings"] = warnings
    return Item(id="main", data=data, meta=meta)


def product_prompt(ctx: TaskContext) -> dict:
    text = PRODUCT_PROMPT.format(language="the language of the sources")
    return {"layers": [{"id": "task", "title": "Task", "text": text}], "prompt": text}


# ------------------------------------------------------------------ script

SCENE = {"type": "object", "required": ["voiceover", "on_screen_text", "image_description"],
         "properties": {"voiceover": {"type": "string"}, "on_screen_text": {"type": "string"},
                        "image_description": {"type": "string"}}}
def _voice_profile(ctx: TaskContext) -> dict | None:
    """The TTS module's profile, when this project has a voice-over card and the module asks for a spoken text."""
    if not any(c.id == "voice" for c in ctx.project.data.flow.cards):
        return None
    profile = ctx.profile("tts")
    return profile if profile.get("spoken_text") or profile.get("voice_design") else None


def _effects() -> list[dict]:
    from .presets import effects
    return effects(config.user_data_dir())


def scene_schema(spoken: bool, styled: bool = False) -> dict:
    """A scene of the script: its texts, the picture, the effect proposed for it (or none) and, for a speech model
    that takes it, the way the scene is spoken."""
    schema = {**SCENE, "required": [*SCENE["required"], "effect"],
              "properties": {**SCENE["properties"], "effect_why": {"type": "string"},
                             "effect": {"type": "string", "enum": ["none"] + [e["id"] for e in _effects()]}}}
    if spoken:
        schema = {**schema, "required": [*schema["required"], "voiceover_spoken"],
                  "properties": {**schema["properties"], "voiceover_spoken": {"type": "string"}}}
    if styled:
        schema = {**schema, "required": [*schema["required"], "voice_style"],
                  "properties": {**schema["properties"], "voice_style": {"type": "string"}}}
    return schema


def spoken_check(scenes: list[dict]) -> list[str]:
    """The speech model must not get digits: a scene whose spoken text still has them is asked for again."""
    return [f"Scene {i + 1}: `voiceover_spoken` still contains digits ({', '.join(sorted(set(re.findall(r'\d+', s.get('voiceover_spoken') or ''))))}). "
            "Write every number in words." for i, s in enumerate(scenes) if re.search(r"\d", s.get("voiceover_spoken") or "")]


def _script_parts(ctx: TaskContext) -> tuple[dict, dict, dict, list[dict]]:
    card, brief = ctx.dep("product") or {}, ctx.dep("brief") or {}
    preset = ctx.project.data.settings.get("preset")
    if not preset:   # the structure of the scenes and their recipes are the preset layer (SPEC 9)
        raise AppError("preset_required", ctx.card.id)
    structure = {"id": preset["id"], "scenes": [{"block": sc["block"], "recipe": sc["recipe"], "kind": sc.get("kind")}
                                               for sc in preset["scenes"]]}
    materials = [p for p in card.get("photos") or [] if p.get("shows")]
    return card, brief, structure, prompts.script_layers(brief, structure, ctx.profile("image"), ctx.brand,
                                                         _voice_profile(ctx), materials, _effects())


def _card_for_prompt(card: dict) -> dict:
    out = {k: v for k, v in card.items() if k not in ("photos", "category") and v not in ("", [], None)}
    if card.get("photos"):
        out["what_the_photos_show"] = [p.get("shows") for p in card["photos"] if p.get("shows")]
    return out


def script_prompt(ctx: TaskContext) -> dict:
    _, _, _, layers = _script_parts(ctx)
    return {"layers": layers, "prompt": prompts.join(layers)}


async def script(ctx: TaskContext) -> Item:
    card, brief, structure, layers = _script_parts(ctx)
    base_prompt = ctx.params.get("prompt") or prompts.join(layers)
    facts = _card_for_prompt(card)
    count = len(structure["scenes"])
    profile = _voice_profile(ctx) or {}
    spoken, designed = bool(profile.get("spoken_text")), bool(profile.get("voice_design"))
    voice = (ctx.current() or {}).get("voice")
    ctx.progress(0.05, "writing the script")
    if ctx.item_id is not None:  # one scene again, the others stay as they are
        current = ctx.current() or {}
        scenes = [dict(s) for s in current.get("scenes") or []]
        at = next((i for i, s in enumerate(scenes) if str(s.get("id")) == ctx.item_id), None)
        if at is None:
            raise AppError("item_not_found", ctx.item_id, status=404)
        prompt = prompts.with_data(
            base_prompt + f"\n\n## What to do now\nThe script below is already written. Write scene {at + 1} again, "
            "differently, so that it still fits between the others. Return only that one scene.",
            product_card=facts, current_script=[{k: v for k, v in s.items() if k != "id"} for s in scenes])
        new, meta = await llm_json(ctx, prompt, scene_schema(spoken, designed), (lambda sc: spoken_check([sc])) if spoken else None,
                                   expected_tokens=300)
        scenes[at] = {"id": scenes[at]["id"], **new}
    else:
        schema = {"type": "object", "required": ["scenes", *(["voice"] if designed else [])],
                  "properties": {"scenes": {"type": "array", "minItems": count, "maxItems": count, "items": scene_schema(spoken, designed)},
                                 **({"voice": {"type": "string"}} if designed else {})}}
        data, meta = await llm_json(ctx, prompts.with_data(base_prompt, product_card=facts), schema,
                                    (lambda d: spoken_check(d["scenes"])) if spoken else None, expected_tokens=900)
        # Scene numbers are given by the program, never by the model.
        scenes = [{"id": str(i + 1), **s} for i, s in enumerate(data["scenes"])]
        voice = data.get("voice")
    meta["layers"] = [layer["id"] for layer in layers]
    meta["prompt_edited"] = bool(ctx.params.get("prompt"))
    # the voice of the ad, described for a speech model that makes voices from a description
    return Item(id="main", data={"scenes": scenes, **({"voice": voice} if voice else {})}, meta=meta)


# ------------------------------------------------------------------ scene materials (SPEC 10, card 7)

def _own_materials(ctx: TaskContext) -> list[dict]:
    """The user's pictures (and frames of recordings) with what they show, from the approved product card."""
    card = ctx.dep("product") or {}
    return [{"id": f"M{i + 1}", "file": p["file"], "name": p.get("name"), "shows": p.get("shows") or "",
             "cutout": bool(p.get("cutout"))}
            for i, p in enumerate(card.get("photos") or []) if p.get("file")]


def _scene_kinds(ctx: TaskContext) -> list[dict]:
    preset = ctx.project.data.settings.get("preset") or {}
    return [sc.get("kind") or {} for sc in preset.get("scenes") or []]


async def materials(ctx: TaskContext) -> Item:
    """For every scene: which of the user's materials fit it. The model proposes, the user decides."""
    scenes = (ctx.dep("script") or {}).get("scenes") or []
    own, kinds = _own_materials(ctx), _scene_kinds(ctx)
    proposals: dict[str, dict] = {}
    meta: dict = {}
    wanting = [s for i, s in enumerate(scenes) if (kinds[i] if i < len(kinds) else {}).get("source") != "none"]
    if own and wanting:
        ids = [m["id"] for m in own]
        schema = {"type": "object", "required": ["scenes"], "properties": {"scenes": {
            "type": "array", "minItems": len(wanting), "maxItems": len(wanting), "items": {
                "type": "object", "required": ["candidates", "suggestion", "why", "scenery"], "properties": {
                    "candidates": {"type": "array", "maxItems": 3, "items": {"type": "string", "enum": ids}},
                    "suggestion": {"type": "string", "enum": ["own", "reference", "generate"]},
                    "why": {"type": "string"}, "scenery": {"type": "string"}}}}}}
        prompt = prompts.with_data(
            "You choose pictures for the scenes of an advertisement from the pictures the user gave. For every scene, "
            "in the same order, list up to three materials that fit it best (best first; none if nothing fits) and "
            "suggest one of: 'own' - show the best material as it is; 'reference' - a new picture is made with "
            "exactly what that material shows, in a new scenery; 'generate' - no material fits, generate from the "
            "description. Prefer the user's own pictures whenever the product is visible. "
            "A material marked cut_out is the product alone without a background: it is never shown as it is, only "
            "used as 'reference'. Give the reason in one short sentence.\n\n"
            + prompts.scenery_layer(ctx.profile("image")),
            product_card=_card_for_prompt(ctx.dep("product") or {}),
            materials=[{"id": m["id"], "shows": m["shows"], **({"cut_out": True} if m["cutout"] else {})} for m in own],
            scenes=[{"scene": s["id"], "kind": (kinds[i] if i < len(kinds) else {}).get("name", {}).get("en"),
                     "voiceover": s.get("voiceover"), "image_description": s.get("image_description")}
                    for i, s in enumerate(scenes) if s in wanting])
        ctx.progress(0.1, "matching materials to scenes")
        data, meta = await llm_json(ctx, prompt, schema, expected_tokens=500)
        proposals = {str(s["id"]): d for s, d in zip(wanting, data["scenes"])}
    by_id = {m["id"]: m for m in own}
    out = []
    for i, s in enumerate(scenes):
        kind = kinds[i] if i < len(kinds) else {}
        prop = proposals.get(str(s["id"]), {})
        cands = [{"file": by_id[c]["file"], "shows": by_id[c]["shows"]} for c in prop.get("candidates") or [] if c in by_id]
        cutout = bool(cands) and next(m["cutout"] for m in own if m["file"] == cands[0]["file"])
        if kind.get("source") == "none":
            mode = "none"
        elif not cands:
            mode = "generate"
        elif cutout:
            mode = "reference"   # a product without a background gets its scene from the image model
        elif kind.get("id") == "product_photo":
            mode = "own"     # this kind of scene is the user's product photo
        else:
            mode = prop.get("suggestion") or "own"
        out.append({"id": str(s["id"]), "kind": kind.get("id"), "mode": mode, "file": cands[0]["file"] if cands and mode != "generate" else None,
                    "candidates": cands, "why": prop.get("why", ""), "scenery": prop.get("scenery", "") if cands else ""})
    return Item(id="main", data={"scenes": out, "materials": own}, meta=meta)


def _choices(ctx: TaskContext) -> dict[str, dict]:
    """The user's approved choice of material per scene; empty when the project has no such card."""
    if "materials" not in ctx.inputs:
        return {}
    return {str(s["id"]): s for s in (ctx.dep("materials") or {}).get("scenes") or []}


# ------------------------------------------------------------------ scene images

async def image_size(path: Path) -> tuple[int, int]:
    exe = shutil.which("ffprobe")
    if not exe:
        raise AppError("ffmpeg_missing")
    proc = await asyncio.create_subprocess_exec(
        exe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x",
        str(path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    w, h = out.decode().strip().split("x")[:2]
    return int(w), int(h)


def _image_plan(ctx: TaskContext) -> list[dict]:
    """One picture per scene and per chosen ad size: generated separately, never cut from one picture (SPEC 10)."""
    from . import sizing
    script_data, brief = ctx.dep("script") or {}, ctx.dep("brief") or {}
    sizes = {x["id"]: x for x in prompts.data_list("sizes")}
    caps = ctx.capabilities("image")
    edits = ctx.params.get("prompts") or {}
    kept = (ctx.current_version().params.get("prompts") or {}) if ctx.current_version() else {}
    choices = _choices(ctx)
    plan = []
    for scene in script_data.get("scenes") or []:
        choice = choices.get(str(scene["id"]), {"mode": "generate", "file": None})
        if choice["mode"] == "none":      # a text card has no picture
            continue
        for size_id in brief.get("sizes") or []:
            size = sizes.get(size_id)
            if not size or not size.get("image", True):
                continue
            item_id = f"{scene['id']}@{size_id}"
            gw, gh = sizing.generation_size(size["width"], size["height"], caps)
            plan.append({"id": item_id, "scene": str(scene["id"]), "size": size_id, "width": size["width"],
                         "height": size["height"], "gen_width": gw, "gen_height": gh,
                         "mode": choice["mode"], "file": choice.get("file"),
                         # a picture made from a reference is the scenery written for it in the materials card
                         "prompt": edits.get(item_id) or kept.get(item_id)
                         or (choice.get("scenery") if choice["mode"] == "reference" else None)
                         or scene.get("image_description") or ""})
    return plan


def scene_images_prompt(ctx: TaskContext) -> dict:
    plan = _image_plan(ctx)
    return {"layers": [{"id": "script", "title": "Script", "text": ""}, {"id": "model_profile", "title": "Model profile", "text": ""}],
            "prompt": "", "items": [{k: p[k] for k in ("id", "scene", "size", "prompt", "gen_width", "gen_height", "mode", "file")} for p in plan]}


async def scene_images(ctx: TaskContext) -> list[Item]:
    from . import sizing
    plan = _image_plan(ctx)
    if ctx.item_id is not None:
        plan = [p for p in plan if p["id"] == ctx.item_id]
        if not plan:
            raise AppError("item_not_found", ctx.item_id, status=404)
    if not plan:
        raise AppError("card_nothing_to_do", ctx.card.id)
    profile = ctx.profile("image")
    chosen = ctx.params.get("loras")
    if chosen is None and ctx.current_version():
        chosen = ctx.current_version().params.get("loras")
    loras, trigger = ctx.library.resolve_loras(chosen or [], ctx.capabilities("image")) if ctx.library else ([], "")
    previous = {it.id: it for it in (ctx.current_version().items if ctx.current_version() else [])}
    items = []
    for i, p in enumerate(plan):
        ctx.progress(i / len(plan), f"{p['scene']} · {p['size']}", span=1 / len(plan))
        meta: dict = {"target": p["size"], "mode": p["mode"]}
        if p["mode"] == "own":
            # the user's own picture, shown as it is: only fitted to the ad size
            original = ctx.project.resolve_file(p["file"])
            src = ctx.project.root / "cards" / ctx.card.id / "work" / f"{p['id'].replace('@', '_')}{original.suffix}"
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, src)
            meta["material"] = p["file"]
        else:
            params = {"prompt": f"{trigger}, {p['prompt']}" if trigger else p["prompt"], "width": p["gen_width"],
                      "height": p["gen_height"]}
            files = {}
            if p["mode"] == "reference":
                if not ctx.capabilities("image").get("image_edit"):
                    raise AppError("image_edit_unsupported", p["id"])
                files["reference"] = ctx.project.resolve_file(p["file"])
                meta["material"] = p["file"]
            if loras:
                params["loras"] = loras
            negative = profile.get("edit_negative" if p["mode"] == "reference" else "negative")
            if negative:
                params["negative"] = negative
            for key in ("seed", "steps"):
                if ctx.params.get(key) is not None:
                    params[key] = ctx.params[key]
            result = await ctx.role("image", params, files=files, keep_files=True)
            raw = next((f for f in result["saved"] if f.kind == "image"), None)
            if raw is None:
                raise AppError("module_error", "the image module returned no picture")
            src = ctx.project.root / raw.path
            meta.update(result.get("meta") or {})
            meta.update(prompt=p["prompt"], target=p["size"], mode=p["mode"])
        ref = await _fit_to_size(ctx, src, p, meta)
        # earlier pictures of this element stay as candidates; the newest is the chosen one until the user picks another
        older = [f for f in (previous[p["id"]].files if p["id"] in previous and ctx.item_id else [])]
        items.append(Item(id=p["id"], data={"scene": p["scene"], "size": p["size"], "prompt": p["prompt"], "mode": p["mode"],
                                            "chosen": ref.path}, files=[ref, *older], meta=meta))
    return items


async def _fit_to_size(ctx: TaskContext, src: Path, p: dict, meta: dict):
    """Make the picture exactly the ad size: enlarged by the Upscale role when it is smaller, then cut."""
    from . import sizing
    from .project import FileRef
    w, h = await image_size(src)
    meta["generated" if p["mode"] != "own" else "original"] = f"{w}x{h}"
    factor = max(p["width"] / w, p["height"] / h)
    if factor > 1.001:
        up = await ctx.role("upscale", {"scale": factor}, files={"input": src}, keep_files=True)
        bigger = next((f for f in up["saved"] if f.kind == "image"), None)
        if bigger is None:
            raise AppError("module_error", "the upscale module returned no picture")
        src.unlink(missing_ok=True)
        src = ctx.project.root / bigger.path
        w, h = await image_size(src)
        meta["upscaled_by"] = (up.get("meta") or {}).get("module")
    dest, rel = ctx.project.new_file_path(ctx.card.id, f"{p['scene']}_{p['size']}.png")
    ctx.written.append(dest)
    if (w, h) == (p["width"], p["height"]) and src.suffix.lower() == ".png":
        shutil.copyfile(src, dest)
    else:
        vf, _ = sizing.fit_filter(w, h, p["width"], p["height"])
        if not await _ffmpeg(["-i", str(src), "-vf", vf, "-frames:v", "1", str(dest)]):
            raise AppError("module_error", f"could not fit the picture to {p['size']}")
        meta["fitted"] = "enlarged and cut" if factor > 1.001 else "reduced and cut"
        meta["enlarged_by"] = round(factor, 3)
    src.unlink(missing_ok=True)
    return FileRef(path=rel, name=dest.name, kind="image")


# ------------------------------------------------------------------ scene videos (SPEC 10, card 9)

DEFAULT_SCENE_SECONDS = 4.0


def scene_seconds(ctx: TaskContext) -> dict[str, float]:
    """The real length of every scene: from its voice-over when the project has one."""
    if "voice" not in ctx.inputs:
        return {}
    return {it.id: float(it.data.get("duration") or 0) for it in ctx.project.version("voice", ctx.inputs["voice"]).items}


async def scene_videos(ctx: TaskContext) -> list[Item]:
    """A clip for every scene whose kind needs the video model, from the approved picture, for every size."""
    from . import sizing
    from .project import FileRef
    scenes = (ctx.dep("script") or {}).get("scenes") or []
    kinds = _scene_kinds(ctx)
    images = {it.id: it for it in ctx.project.version("images", ctx.inputs["images"]).items}
    seconds = scene_seconds(ctx)
    voices = {it.id: it for it in ctx.project.version("voice", ctx.inputs["voice"]).items} if "voice" in ctx.inputs else {}
    sizes = {x["id"]: x for x in prompts.data_list("sizes")}
    caps = ctx.capabilities("video")
    plan = []
    for i, scene in enumerate(scenes):
        kind = kinds[i] if i < len(kinds) else {}
        if not kind.get("needs_video_model"):
            continue
        for item_id, image in images.items():
            sid, size_id = item_id.split("@")
            if sid != str(scene["id"]) or not sizes.get(size_id, {}).get("video", True):
                continue
            plan.append({"id": item_id, "scene": sid, "size": size_id, "image": image, "kind": kind,
                         "prompt": (ctx.params.get("prompts") or {}).get(item_id) or scene.get("image_description") or ""})
    if ctx.item_id is not None:
        plan = [p for p in plan if p["id"] == ctx.item_id]
    if not plan:
        raise AppError("card_nothing_to_do", ctx.card.id)
    items = []
    for n, p in enumerate(plan):
        ctx.progress(n / len(plan), f"{p['scene']} · {p['size']}", span=1 / len(plan))
        size = sizes[p["size"]]
        gw, gh = sizing.generation_size(size["width"], size["height"], caps) if caps.get("max_resolution") else (size["width"], size["height"])
        duration = round(seconds.get(p["scene"]) or DEFAULT_SCENE_SECONDS, 2)
        params = {"prompt": p["prompt"], "duration": duration, "fps": int(ctx.params.get("fps") or 24), "width": gw, "height": gh}
        files = {"start_image": ctx.project.root / ((p["image"].data or {}).get("chosen") or p["image"].files[0].path)}
        function = None
        if p["kind"].get("motion") == "model_s2v" and p["scene"] in voices and voices[p["scene"]].files:
            files["audio"] = ctx.project.root / voices[p["scene"]].files[0].path    # the voice drives the speaking person
            function = "s2v"
        for key in ("seed",):
            if ctx.params.get(key) is not None:
                params[key] = ctx.params[key]
        result = await ctx.role("video", params, files=files, function=function, keep_files=True)
        clip = next((f for f in result["saved"] if f.kind == "video"), None)
        if clip is None:
            raise AppError("module_error", "the video module returned no clip")
        meta = dict(result.get("meta") or {})
        meta.update(prompt=p["prompt"], target=p["size"], duration=duration, driven_by_voice=function == "s2v")
        items.append(Item(id=p["id"], data={"scene": p["scene"], "size": p["size"], "prompt": p["prompt"], "duration": duration},
                          files=[FileRef(path=clip.path, name=clip.name, kind="video")], meta=meta))
    return items


# ------------------------------------------------------------------ voice-over, subtitles, music, mix (SPEC 10, 11)

async def audio_seconds(path: Path) -> float:
    exe = shutil.which("ffprobe")
    if not exe:
        raise AppError("ffmpeg_missing")
    proc = await asyncio.create_subprocess_exec(exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                                str(path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    try:
        return float(out.decode().strip())
    except ValueError:
        return 0.0


async def voiceover(ctx: TaskContext) -> list[Item]:
    """One recording per scene; the real length of each scene comes from it. One scene can be recorded again."""
    script_data, brief = ctx.dep("script") or {}, ctx.dep("brief") or {}
    scenes = [s for s in script_data.get("scenes") or [] if str(s.get("voiceover") or "").strip()]
    if ctx.item_id is not None:
        scenes = [s for s in scenes if str(s["id"]) == ctx.item_id]
        if not scenes:
            raise AppError("item_not_found", ctx.item_id, status=404)
    if not scenes:
        raise AppError("card_nothing_to_do", ctx.card.id)
    voice = ctx.library.voice(ctx.params.get("voice") or brief.get("voice")) if ctx.library else None
    files = {"voice": Path(voice["sample"])} if voice else {}
    texts = ctx.params.get("texts") or {}
    # A speech model that makes a voice from a description (SPEC 11): one voice for the whole ad. The first recording
    # is made from the description; the others take that recording as their sample, each with its own tone.
    # A model that keeps the voice by its description alone (`voice_design_only`) gets the description every time.
    caps = ctx.capabilities("tts")
    described = "" if voice or not caps.get("voice_design") else str(script_data.get("voice") or "").strip()
    sampled = bool(described) and not caps.get("voice_design_only")
    anchor: Path | None = None
    if sampled and ctx.item_id is not None and ctx.current_version():   # one scene again: the voice of the others stays
        other = next((it for it in ctx.current_version().items if it.id != ctx.item_id and it.files), None)
        anchor = ctx.project.root / other.files[0].path if other else None
    items = []
    for i, scene in enumerate(scenes):
        sid = str(scene["id"])
        text = str(scene["voiceover"]).strip()                       # what the viewer reads (digits, abbreviations)
        spoken = str(texts.get(sid) or scene.get("voiceover_spoken") or text).strip()   # what the model reads
        ctx.progress(i / len(scenes), f"{sid}", span=0.6 / len(scenes))
        params = {"text": spoken, "language": brief.get("language") or "en", "tempo": float(ctx.params.get("tempo") or 1.0)}
        for key in ("seed",):
            if ctx.params.get(key) is not None:
                params[key] = ctx.params[key]
        if caps.get("style") and str(scene.get("voice_style") or "").strip():
            params["style"] = str(scene["voice_style"]).strip()
        if voice and voice.get("transcript"):
            params["voice_text"] = voice["transcript"]
        if described and anchor is None:
            params["voice_description"] = described
        result = await ctx.role("tts", params, files={"voice": anchor} if anchor else files, keep_files=True)
        audio = next((f for f in result["saved"] if f.kind == "audio"), None)
        if audio is None:
            raise AppError("module_error", "the TTS module returned no audio")
        path = ctx.project.root / audio.path
        if sampled and anchor is None:
            anchor = path
        duration = await audio_seconds(path)
        words: list[dict] = []
        if ctx.has_role("transcription") and ctx.capabilities("transcription").get("align"):
            # the text is known, so it is put onto the recording; nothing is recognised anew (SPEC 11)
            ctx.progress((i + 0.6) / len(scenes), f"{sid}: timing", span=0.3 / len(scenes))
            wav = await audio_for_transcription(path, ctx.project.root / "cards" / ctx.card.id / "work" / f"{sid}_16k.wav")
            aligned = await ctx.role("transcription", {"text": spoken, "language": brief.get("language")},
                                     files={"audio": wav or path}, function="align")
            from .subtitles import shown_words
            words = shown_words(text, (aligned.get("data") or {}).get("words") or [])
        meta = dict(result.get("meta") or {})
        meta["voice"] = voice["name"] if voice else described or None
        items.append(Item(id=sid, data={"scene": sid, "text": text, "spoken": spoken, "duration": round(duration, 3), "words": words},
                          files=[audio], meta=meta))
    return items


async def subtitles(ctx: TaskContext) -> list[Item]:
    """Lines for every scene and every ad size. Scenes corrected by hand are kept as they are."""
    from . import subtitles as sub
    if ctx.params.get("srt"):   # a ready SRT from the sources is used without changes
        return subtitles_from_srt(ctx, ctx.project.resolve_file(str(ctx.params["srt"])))
    brief = ctx.dep("brief") or {}
    sizes = brief.get("sizes") or []
    voice = ctx.project.version("voice", ctx.inputs["voice"])
    previous = {it.id: it for it in (ctx.current_version().items if ctx.current_version() else [])}
    items = []
    for it in voice.items:
        if ctx.item_id is not None and it.id != ctx.item_id:
            continue
        old = previous.get(it.id)
        audio = it.files[0].path if it.files else None
        if old and old.meta.get("edited") and old.data.get("audio") == audio and not ctx.params.get("overwrite_edited"):
            items.append(old)   # the user's corrections are not overwritten (SPEC 11)
            continue
        words = it.data.get("words") or []
        if not words:   # no timing available: the whole text for the whole length of the scene
            words = [{"word": w, "start": 0.0, "end": float(it.data.get("duration") or 0)} for w in [it.data.get("text") or ""]]
        lines = {size: sub.break_lines(words, sub.chars_per_line(size)) for size in sizes}
        items.append(Item(id=it.id, data={"scene": it.id, "text": it.data.get("text"), "audio": audio,
                                          "duration": it.data.get("duration"), "words": words, "lines": lines}))
    if not items:
        raise AppError("card_nothing_to_do", ctx.card.id)
    return items


def subtitles_from_srt(ctx: TaskContext, srt_path: Path) -> list[Item]:
    """A ready SRT file is used without changes: the same lines in every size."""
    brief = ctx.dep("brief") or {}
    cues = documents.parse_srt(documents.read_text(srt_path))
    if not cues:
        raise AppError("document_unreadable", srt_path.name, file=srt_path.name)
    lines = [{"start": c["start"], "end": c["end"], "text": c["text"]} for c in cues]
    return [Item(id="srt", data={"scene": "srt", "text": " ".join(c["text"] for c in cues), "audio": None,
                                 "duration": cues[-1]["end"], "words": [],
                                 "lines": {size: lines for size in brief.get("sizes") or []}}, meta={"from_srt": srt_path.name})]


async def music(ctx: TaskContext) -> Item:
    """Music for the known length of the whole ad (SPEC 10)."""
    brief = ctx.dep("brief") or {}
    voice = ctx.project.version("voice", ctx.inputs["voice"]) if "voice" in ctx.inputs else None
    total = sum(float(it.data.get("duration") or 0) for it in voice.items) if voice else 0.0
    duration = round(float(ctx.params.get("duration") or (total + 1.5 if total else 15.0)), 1)
    wanted = duration
    lowest = float(ctx.capabilities("music").get("min_duration") or 0)
    duration = max(duration, lowest)   # a model with a minimum length makes more; the mix cuts it to the voice
    pack = prompts.pack(brief.get("industry"))
    description = ctx.params.get("prompt") or (f"Instrumental background music for an advertisement, no vocals. "
                                               f"Mood: {pack['tone']}.")
    params = {"description": description, "duration": duration}
    for key in ("seed",):
        if ctx.params.get(key) is not None:
            params[key] = ctx.params[key]
    ctx.progress(0.05, "composing", span=0.9)
    result = await ctx.role("music", params, keep_files=True)
    audio = next((f for f in result["saved"] if f.kind == "audio"), None)
    if audio is None:
        raise AppError("module_error", "the music module returned no audio")
    meta = dict(result.get("meta") or {})
    meta["prompt"] = description
    return Item(id="main", data={"duration": round(await audio_seconds(ctx.project.root / audio.path), 3),
                                 "needed": wanted, "description": description}, files=[audio], meta=meta)


def music_prompt(ctx: TaskContext) -> dict:
    brief = ctx.dep("brief") or {}
    text = f"Instrumental background music for an advertisement, no vocals. Mood: {prompts.pack(brief.get('industry'))['tone']}."
    return {"layers": [{"id": "pack", "title": "Thematic pack", "text": text}], "prompt": text}


TASKS: dict[str, dict] = {
    "scene_videos": {"run": scene_videos, "prompt": None, "roles": ["video"], "optional_roles": []},
    "materials": {"run": materials, "prompt": None, "roles": ["llm"], "optional_roles": []},
    "voiceover": {"run": voiceover, "prompt": None, "roles": ["tts"], "optional_roles": ["transcription"]},
    "subtitles": {"run": subtitles, "prompt": None, "roles": [], "optional_roles": []},
    "music": {"run": music, "prompt": music_prompt, "roles": ["music"], "optional_roles": []},
    "scene_images": {"run": scene_images, "prompt": scene_images_prompt, "roles": ["image"], "optional_roles": []},
    "product": {"run": product, "prompt": product_prompt, "roles": ["llm"], "optional_roles": ["vision", "transcription"]},
    "script": {"run": script, "prompt": script_prompt, "roles": ["llm"], "optional_roles": []},
}
