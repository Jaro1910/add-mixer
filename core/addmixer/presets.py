"""Blocks and presets (SPEC 13).

A block is a small data file: a scene, a layout, a text style, a background, a transition, a sound set-up
or a visual theme. A preset joins scene blocks and their settings with the card graph of the ad. The visual
theme is chosen separately, before the preset: every preset works with every theme (SPEC 13).
"""
from __future__ import annotations

import io
import json
import re
import shutil
import uuid
import zipfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from . import config
from .errors import AppError
from .flows import CardDef, Flow, validate_flow
from .storage import read_json, write_json

KINDS = ("scene", "layout", "transition", "sound")
FORMAT = 1


def blocks() -> dict[str, dict[str, dict]]:
    """{kind: {id: block}} from data/blocks."""
    out: dict[str, dict[str, dict]] = {k: {} for k in KINDS}
    for path in sorted((config.DATA_DIR / "blocks").glob("*/*.json")):
        b = read_json(path)
        if b and b.get("kind") in out:
            out[b["kind"]][b["id"]] = b
    return out


def scene_kinds() -> list[dict]:
    """The kinds of scene a preset can ask for (SPEC 13)."""
    return read_json(config.DATA_DIR / "scene_kinds.json", [])


def effects(home: Path | None = None) -> list[dict]:
    """Overlaid animations: the starting list, plus the user's own added from files."""
    own = read_json(home / "effects" / "effects.json", []) if home else []
    return read_json(config.DATA_DIR / "effects.json", []) + own


def categories(home: Path | None = None) -> list[dict]:
    """The starting categories, plus the ones the user added."""
    own = read_json(home / "preset_categories.json", []) if home else []
    return read_json(config.DATA_DIR / "preset_categories.json", []) + own


class PresetScene(BaseModel):
    block: str                       # a scene block
    layout: str = "text_bottom"
    recipe: str | None = None        # the user's own wording of the slot recipe; None = the block's
    kind: str = "photo_static"       # the kind of scene (SPEC 13): photo with zoom, video, text card, ...


class Preset(BaseModel):
    format: int = FORMAT
    id: str
    name: dict[str, str]
    category: str
    ad_type: str = "static"          # static | video
    scenes: list[PresetScene]
    transition: str = "cut"
    sound: str = "silent"
    cards: list[CardDef]             # the card graph
    builtin: bool = False


def cards_for(sound: str, scenes: list[dict] | None = None, ad_type: str = "static") -> list[dict]:
    """The card graph of a preset: the cards of SPEC 10 in their order, only the ones this preset needs.

    Without a voice-over: no Voice-over and Subtitles. Without music: no Music. Scene videos only when a scene
    is of a kind that needs the video model. Preview and a video in Final only for a video ad.
    """
    block = blocks()["sound"].get(sound) or {}
    kinds = {k["id"]: k for k in scene_kinds()}
    needs_video = any(kinds.get(sc.get("kind"), {}).get("needs_video_model") for sc in scenes or [])
    video_ad = ad_type == "video"
    leave_out = set()
    if not block.get("voice"):
        leave_out |= {"voice", "subtitles"}
    if not block.get("music"):
        leave_out.add("music")
    if not needs_video:
        leave_out.add("videos")
    if scenes and all(kinds.get(sc.get("kind"), {}).get("source") == "none" for sc in scenes):
        leave_out |= {"materials", "images"}   # only text cards: there is no picture to choose or to make
    if not video_ad:
        leave_out.add("preview")
    out = []
    for card in read_json(config.DATA_DIR / "cards.json", []):
        if card["id"] in leave_out:
            continue
        card = dict(card)
        present = lambda *ids: [x for x in ids if x not in leave_out]   # noqa: E731
        if card["id"] == "music":
            card["requires"] = ["script", "brief", *present("voice")]
        elif card["id"] == "videos":
            card["requires"] = ["images", "script", "brief", *present("voice")]   # the length of a scene comes from its voice-over
        elif card["id"] == "editor":
            card["requires"] = ["script", "brief", *present("images", "videos", "voice", "subtitles", "music")]
        elif card["id"] == "final":
            card["requires"] = ["editor", "brief", *present("preview")]
            card["params"] = {"output": "video" if video_ad else "images", "quality": "final"}
        out.append(card)
    return out


def validate(preset: Preset, home: Path | None = None) -> list[dict]:
    """Problems that make a preset unusable; empty = valid. Checked when a preset is saved or imported."""
    lib = blocks()
    problems: list[dict] = []
    kinds = {k["id"] for k in scene_kinds()}
    for sc in preset.scenes:
        if sc.kind not in kinds:
            problems.append({"code": "preset_unknown_block", "kind": "scene kind", "block": sc.kind})
    if preset.category not in {c["id"] for c in categories(home)}:
        problems.append({"code": "preset_unknown_category", "category": preset.category})
    if not preset.scenes:
        problems.append({"code": "preset_no_scenes"})
    refs = [("transition", preset.transition), ("sound", preset.sound)]
    for s in preset.scenes:
        refs += [("scene", s.block), ("layout", s.layout)]
    for kind, ref in refs:
        if ref not in lib[kind]:
            problems.append({"code": "preset_unknown_block", "kind": kind, "block": ref})
    # SPEC 10: a card may not need something from a later step
    problems += validate_flow(Flow(id=preset.id, name=preset.name, cards=preset.cards))
    return problems


def required_roles(preset: Preset) -> list[str]:
    from .tasks import TASKS
    roles: list[str] = []
    for c in preset.cards:
        roles += TASKS[c.task]["roles"] if c.kind == "task" and c.task in TASKS else [c.role] if c.kind == "job" and c.role else []
    return sorted(set(roles))


def theme_categories() -> list[dict]:
    """Visual categories of the themes (modern, muted, neon, ...)."""
    return read_json(config.DATA_DIR / "theme_categories.json", [])


# a theme: named colours and typefaces, the base look of a scene, and what every scene changes in it
THEME_PARTS = ("colors", "fonts", "base", "scenes")


def themes(home: Path | None = None) -> list[dict]:
    """The visual themes: the whole look of an ad, scene by scene (colours, typefaces, text formatting, shades,
    plates and frames, backgrounds), chosen before the preset. The starting ones, plus the user's own."""
    out = []
    for folder, own in ((config.DATA_DIR / "themes", False), ((home / "themes") if home else None, True)):
        for path in sorted(folder.glob("*.json")) if folder and folder.is_dir() else []:
            theme = read_json(path)
            if theme and theme.get("id"):
                out.append({**theme, "own": own})
    return out


def resolve_theme(theme_id: str, home: Path | None = None) -> dict:
    """A theme as it is stored inside a project, so the project does not change when the library is edited."""
    theme = next((t for t in themes(home) if t["id"] == theme_id), None)
    if theme is None:
        raise AppError("theme_not_found", theme_id, status=404)
    return {"id": theme["id"], "name": theme.get("name", {}), "photos": theme.get("photos"),
            **{part: theme.get(part) or {} for part in THEME_PARTS}}


def save_theme(home: Path, data: dict) -> dict:
    """The user's own theme. A starting theme is never overwritten: saving one makes a copy."""
    builtin = {t["id"] for t in themes()}
    theme_id = data.get("id") if data.get("id") and data["id"] not in builtin else "user_" + uuid.uuid4().hex[:8]
    name = data.get("name") or {}
    if not any(str(v).strip() for v in name.values()):
        raise AppError("theme_invalid", "name")
    if data.get("category") not in {c["id"] for c in theme_categories()}:
        raise AppError("theme_invalid", "category")
    for part in THEME_PARTS:
        if not isinstance(data.get(part, {}), dict):
            raise AppError("theme_invalid", part)
    theme = {"id": theme_id, "name": name, "category": data["category"], "photos": data.get("photos"),
             **{part: data.get(part) or {} for part in THEME_PARTS}}
    write_json(home / "themes" / f"{theme_id}.json", theme)
    return {**theme, "own": True}


def delete_theme(home: Path, theme_id: str) -> None:
    path = home / "themes" / f"{Path(theme_id).name}.json"
    if not path.is_file():
        raise AppError("theme_not_found", theme_id, status=404)
    path.unlink()


def resolve(preset: Preset) -> dict:
    """The preset with its blocks written out, stored inside a project so the project does not depend on the library."""
    lib = blocks()
    scenes = []
    for s in preset.scenes:
        block = lib["scene"][s.block]
        kind = next(k for k in scene_kinds() if k["id"] == s.kind)
        scenes.append({"block": s.block, "recipe": s.recipe or block["recipe"], "layout": lib["layout"][s.layout]["text"],
                       "kind": kind})
    return {"id": preset.id, "name": preset.name, "ad_type": preset.ad_type, "scenes": scenes,
            "transition": preset.transition}


class PresetStore:
    def __init__(self, home: Path):
        self.home = home
        self.user_dir = home / "presets"
        self.builtin_dir = config.DATA_DIR / "presets"

    def _read(self, path: Path, builtin: bool) -> Preset | None:
        raw = read_json(path)
        if raw is None:
            return None
        try:
            return Preset.model_validate({**raw, "builtin": builtin})
        except ValidationError:
            return None

    def list(self) -> list[Preset]:
        out = []
        for folder, builtin in ((self.builtin_dir, True), (self.user_dir, False)):
            for path in sorted(folder.glob("*/preset.json")):
                p = self._read(path, builtin)
                if p:
                    out.append(p)
        return out

    def get(self, preset_id: str) -> Preset:
        p = next((x for x in self.list() if x.id == preset_id), None)
        if p is None:
            raise AppError("preset_not_found", preset_id, status=404)
        return p

    def folder(self, preset: Preset) -> Path:
        return (self.builtin_dir if preset.builtin else self.user_dir) / preset.id

    def save(self, data: dict) -> Preset:
        """Save the user's preset. A preset with a wrong card graph or unknown blocks is refused with the reasons."""
        data = dict(data)
        data.pop("builtin", None)
        if not data.get("id") or any(p.id == data["id"] and p.builtin for p in self.list()):
            data["id"] = "user_" + uuid.uuid4().hex[:8]
        if not data.get("cards"):
            data["cards"] = cards_for(data.get("sound", "silent"), data.get("scenes") or [], data.get("ad_type", "static"))
        try:
            preset = Preset.model_validate(data)
        except ValidationError as e:
            raise AppError("preset_invalid", str(e)[:400], problems=[{"code": "preset_malformed"}]) from e
        if not re.fullmatch(r"[a-z0-9_]+", preset.id):
            raise AppError("preset_invalid", preset.id, problems=[{"code": "preset_malformed"}])
        if not any(str(v).strip() for v in preset.name.values()):
            raise AppError("preset_invalid", "name", problems=[{"code": "preset_no_name"}])
        problems = validate(preset, self.home)
        if problems:
            raise AppError("preset_invalid", json.dumps(problems, ensure_ascii=False)[:600], problems=problems)
        write_json(self.user_dir / preset.id / "preset.json", preset.model_dump(exclude={"builtin"}))
        return preset

    def add_category(self, name: str) -> dict:
        """A category of the user's own, next to the starting ones (SPEC 13)."""
        name = name.strip()
        if not name:
            raise AppError("preset_invalid", "category", problems=[{"code": "preset_no_name"}])
        path = self.home / "preset_categories.json"
        own = read_json(path, [])
        entry = {"id": "user_" + uuid.uuid4().hex[:8], "name": {"en": name}}
        write_json(path, own + [entry])
        return entry

    def add_effect(self, name: str, file_name: str, data: bytes) -> dict:
        """The user's own effect from a file: an animation with transparency, laid over a scene."""
        suffix = Path(file_name).suffix.lower()
        if suffix not in (".webm", ".mov", ".mp4", ".gif", ".png", ".apng", ".webp"):
            raise AppError("source_unsupported", file_name, name=file_name)
        folder = self.home / "effects"
        folder.mkdir(parents=True, exist_ok=True)
        entry = {"id": "user_" + uuid.uuid4().hex[:8], "name": {"en": name.strip() or Path(file_name).stem}, "group": "own",
                 "file": ""}
        dest = folder / f"{entry['id']}{suffix}"
        dest.write_bytes(data)
        entry["file"] = str(dest)
        write_json(folder / "effects.json", read_json(folder / "effects.json", []) + [entry])
        return entry

    def duplicate(self, preset_id: str, name: str | None = None) -> Preset:
        src = self.get(preset_id)
        data = src.model_dump(exclude={"builtin"})
        data["id"] = ""
        data["name"] = {k: (name or f"{v} (copy)") for k, v in src.name.items()}
        return self.save(data)

    def delete(self, preset_id: str) -> None:
        p = self.get(preset_id)
        if p.builtin:
            raise AppError("preset_builtin", preset_id)
        shutil.rmtree(self.folder(p), ignore_errors=True)

    # one file: preset.json and the blocks it uses that a library may not have
    def export(self, preset_id: str) -> bytes:
        p = self.get(preset_id)
        lib = blocks()
        used = {("transition", p.transition), ("sound", p.sound)}
        used |= {("scene", s.block) for s in p.scenes} | {("layout", s.layout) for s in p.scenes}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("preset.json", json.dumps(p.model_dump(exclude={"builtin"}), ensure_ascii=False, indent=1))
            for kind, bid in sorted(x for x in used if x[1] in lib.get(x[0], {})):
                z.writestr(f"blocks/{kind}/{bid}.json", json.dumps(lib[kind][bid], ensure_ascii=False, indent=1))
        return buf.getvalue()

    def import_file(self, data: bytes) -> Preset:
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            raw = json.loads(z.read("preset.json"))
        except (zipfile.BadZipFile, KeyError, ValueError) as e:
            raise AppError("preset_invalid", "not a preset file", problems=[{"code": "preset_malformed"}]) from e
        if any(p.id == raw.get("id") for p in self.list()):
            raw["id"] = ""   # a new id instead of overwriting a preset that is already here
        # Blocks this library does not have yet come with the file; existing blocks are never overwritten.
        lib = blocks()
        for name in z.namelist():
            m = re.fullmatch(r"blocks/([a-z_]+)/([a-z0-9_]+)\.json", name)
            if m and m.group(1) in KINDS and m.group(2) not in lib[m.group(1)]:
                dest = config.DATA_DIR / "blocks" / m.group(1) / f"{m.group(2)}.json"
                block = json.loads(z.read(name))
                if block.get("id") == m.group(2) and block.get("kind") == m.group(1):
                    write_json(dest, block)
        preset = self.save(raw)
        return preset


def view(preset: Preset, has_role) -> dict[str, Any]:
    roles = required_roles(preset)
    return {**preset.model_dump(), "requires": roles, "missing_roles": [r for r in roles if not has_role(r)]}
