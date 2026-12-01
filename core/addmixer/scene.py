"""The editor's document and the export of static ads (SPEC 12).

A document has one page per scene. A layer keeps its content and style once and its place separately for
every ad size (`box[size]`), because the same ad is laid out differently in each size.
The working copy (`draft.json`) is saved after every change; a version of the card is a snapshot of it.
"""
from __future__ import annotations

import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from . import config, prompts
from .errors import AppError
from .project import FileRef, Item, Project, safe_folder_name
from .storage import read_json, write_json

FORMAT = 1
EXPORT_FORMATS = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


def _sizes(ids: list[str]) -> list[dict]:
    known = {x["id"]: x for x in prompts.data_list("sizes")}
    return [known[i] for i in ids if i in known]


def text_box(w: int, h: int) -> dict:
    """Starting place of the on-screen text for a size; the user moves it afterwards."""
    ratio = w / h
    if ratio >= 3:      # wide banner: text on the right
        return {"x": round(w * 0.42), "y": round(h * 0.1), "w": round(w * 0.55), "h": round(h * 0.8), "rotation": 0,
                "fontSize": max(10, round(h * 0.3))}
    if ratio <= 0.42:   # tall banner
        return {"x": round(w * 0.06), "y": round(h * 0.62), "w": round(w * 0.88), "h": round(h * 0.3), "rotation": 0,
                "fontSize": max(10, round(w * 0.12))}
    return {"x": round(w * 0.06), "y": round(h * 0.64), "w": round(w * 0.88), "h": round(h * 0.26), "rotation": 0,
            "fontSize": max(10, round(min(w, h) * 0.075))}


def logo_box(w: int, h: int) -> dict:
    side = round(min(w, h) * (0.5 if min(w, h) < 200 else 0.16))
    margin = round(min(w, h) * 0.04)
    return {"x": w - side - margin, "y": margin, "w": side, "h": side, "rotation": 0}


def _class(w: int, h: int) -> str:
    r = w / h
    return "banner_wide" if r >= 3 else "banner_tall" if r <= 0.42 else "wide" if r > 1.2 else "tall" if r < 0.85 else "square"


def _preset_text_box(layout: dict, w: int, h: int) -> dict:
    p = layout[_class(w, h)]
    return {"x": round(w * p["x"]), "y": round(h * p["y"]), "w": round(w * p["w"]), "h": round(h * p["h"]), "rotation": 0,
            "fontSize": max(10, round((h if _class(w, h) == "banner_wide" else min(w, h)) * p["font"]))}


def _merge(*looks: dict | None) -> dict:
    """Later looks change the earlier ones, field by field; a null takes a field away."""
    out: dict = {}
    for look in looks:
        for key, value in (look or {}).items():
            out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def _fill(value: Any, names: dict[str, str]) -> Any:
    """"{accent}" -> the theme's colour or typeface of that name."""
    if isinstance(value, dict):
        return {k: _fill(v, names) for k, v in value.items()}
    if isinstance(value, str):
        return re.sub(r"\{(\w+)\}", lambda m: names.get(m.group(1), m.group(0)), value)
    return value


def _readable_on(colour: str) -> str:
    """Black or white, whichever reads on this colour."""
    try:
        r, g, b = (int(colour.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return "#ffffff"
    return "#000000" if 0.299 * r + 0.587 * g + 0.114 * b > 150 else "#ffffff"


def _names(theme: dict, brand: dict) -> dict[str, str]:
    """The theme's named colours and typefaces; a brand kit puts its own in their place (SPEC 13)."""
    names = {**(theme.get("colors") or {}), **(theme.get("fonts") or {})}
    colors = brand.get("colors") or []
    if colors:
        names["accent"], names["on_accent"] = colors[0], _readable_on(colors[0])
    if len(colors) > 1:
        names["bg"], names["ink"] = colors[1], _readable_on(colors[1])
    if brand.get("fonts"):
        names["head"] = brand["fonts"][0]
    return names


def build_document(project: Project, inputs: dict[str, int], brand: dict | None = None) -> dict:
    """First layout made from approved results: scene image as background, on-screen text, logo as watermark.
    With a preset, the place of the text comes from the scene's layout block and the look from the theme."""
    script = project.version("script", inputs["script"]).items[0].data
    brief = project.version("brief", inputs["brief"]).items[0].data
    images = {it.id: (it.data or {}).get("chosen") or it.files[0].path
              for it in project.version("images", inputs["images"]).items if it.files} \
        if "images" in inputs else {}
    preset = project.data.settings.get("preset") or {}
    # the look comes from the theme chosen for the project (older projects kept it inside the preset)
    return _document(script.get("scenes") or [], images, _sizes(brief.get("sizes") or []), brand, preset,
                     project.data.settings.get("theme") or preset.get("theme"))


# Example texts of the previews: a headline, a subline and a marked word, as a script gives them.
SAMPLE_TEXT = {"hook": "Still *waiting*?\nThere is a better way", "product": "Meet the *new* one\nMade to last",
               "benefits": "Light.\nFast.\n*Ready.*", "price": "*−30%*\nOnly this week",
               "quote": "“Best purchase this year”\n— Anna, Kraków", "steps": "1. Choose\n2. Order\n3. *Enjoy*",
               "countdown": "*3 days* left\nStarts 1 May", "cta": "Order today\nwww.example.com"}
# which example photo stands for a scene of a block (data/samples/<category>_<shot>.jpg)
SAMPLE_SHOT = {"hook": "hook", "product": "product", "benefits": "detail", "steps": "detail", "quote": "hook",
               "price": "cta", "countdown": "hook", "cta": "cta"}
# the scenes a theme is shown on: block, layout, kind of scene
THEME_STRIP = (("hook", "text_bottom", "photo_static"), ("product", "text_top", "photo_static"),
               ("benefits", "text_center", "plain_card"), ("price", "text_bottom", "product_photo"),
               ("cta", "text_center", "product_photo"))


def theme_sample(theme: dict, size_id: str = "1080x1920") -> dict:
    """A theme on example data, for its preview in the library (SPEC 13): a strip of scenes, each with its own look."""
    from .presets import Preset, PresetScene, resolve
    strip = Preset(id="sample", name={}, category="", cards=[],
                   scenes=[PresetScene(block=b, layout=l, kind=k) for b, l, k in THEME_STRIP])
    return sample_document(resolve(strip), size_id, theme, theme.get("photos") or "promotion")


def sample_document(resolved: dict, size_id: str, theme: dict | None = None, category: str | None = None) -> dict:
    """The preset on example data, for its preview (SPEC 13): every scene of the preset with an example text
    and, where the scene has a picture, an example photo of the preset's category."""
    scenes = [{"id": str(i + 1), "on_screen_text": SAMPLE_TEXT.get(sc["block"], "Your text")}
              for i, sc in enumerate(resolved["scenes"])]
    images = {}
    for i, sc in enumerate(resolved["scenes"]):
        name = f"{category}_{SAMPLE_SHOT.get(sc['block'], 'product')}.jpg"
        if (sc.get("kind") or {}).get("source") != "none" and (config.DATA_DIR / "samples" / name).is_file():
            images[f"{i + 1}@{size_id}"] = f"samples/{name}"
    return _document(scenes, images, _sizes([size_id]), None, resolved, theme)


def _document(scenes: list[dict], images: dict[str, str], sizes: list[dict], brand: dict | None,
              preset: dict | None, theme: dict | None = None) -> dict:
    brand = brand or {}
    preset = preset or {}
    theme = theme or {}
    names = _names(theme, brand)
    from .presets import effects as all_effects
    known_effects = {e["id"] for e in all_effects(config.user_data_dir())}
    whole = {s["id"]: {"x": 0, "y": 0, "w": s["width"], "h": s["height"], "rotation": 0} for s in sizes}
    pages = []
    for index, scene in enumerate(scenes):
        sid = str(scene["id"])
        layers = []
        spec = (preset.get("scenes") or [{}])[min(index, max(0, len(preset.get("scenes") or [1]) - 1))]
        layout, kind = spec.get("layout"), spec.get("kind") or {}
        by_size = {s["id"]: images[f"{sid}@{s['id']}"] for s in sizes if f"{sid}@{s['id']}" in images}
        pictured = kind.get("source") != "none" if kind else bool(by_size)
        # the theme's look of this scene: the base, changed for a card without a picture and for the scene's block
        looks = theme.get("scenes") or {}
        look = _fill(_merge(theme.get("base"), None if pictured else looks.get("plain"), looks.get(spec.get("block"))), names)
        if by_size:
            layers.append({"id": "background", "type": "image", "name": "Scene image", "srcBySize": by_size, "fit": "cover",
                           "style": {"opacity": 1}, "box": whole})
        boxes = {s["id"]: (_preset_text_box(layout, s["width"], s["height"]) if layout else text_box(s["width"], s["height"])) for s in sizes}
        if pictured and look.get("scrim"):   # a tint over the whole picture
            layers.append({"id": "scrim", "type": "shape", "name": "Shade", "shape": "rect",
                           "style": {"fill": look["scrim"], "opacity": 1}, "box": whole})
        if str(scene.get("on_screen_text") or "").strip():
            text = dict(look.get("text") or {})
            scale = text.pop("scale", 1)
            shade = text.pop("shade", None)
            if shade and pictured and sizes:
                # The picture is shaded only behind the text: from the top of the text (its accent line) to the edge
                # of the page the text stands at, never higher (owner's decision, 30.11.2026).
                box = boxes[sizes[0]["id"]]
                at = (box["y"] + box["h"] / 2) / sizes[0]["height"]
                text["shade"] = {"color": shade, "side": "top" if at < 0.4 else "bottom" if at > 0.6 else "middle"}
            for box in boxes.values():
                box["fontSize"] = max(10, round(box["fontSize"] * scale))
            style = {"fontFamily": "sans-serif", "fontWeight": 800, "italic": False, "underline": False, "color": "#ffffff",
                     "align": "center", "valign": "middle", "lineHeight": 1.15, "letterSpacing": 0,
                     "shadow": "0 0.04em 0.3em #000000b0", "opacity": 1, **text}
            if layout:
                cls = layout[_class(sizes[0]["width"], sizes[0]["height"])] if sizes else {}
                style["align"], style["valign"] = cls.get("align", "center"), cls.get("valign", "middle")
            layers.append({"id": "text", "type": "text", "name": "On-screen text", "text": scene["on_screen_text"],
                           "style": style, "box": boxes})
        if look.get("frame"):   # drawn over the text's shade, so the line stays whole
            frame = look["frame"]
            layers.append({"id": "frame", "type": "shape", "name": "Frame", "shape": "rect",
                           "style": {"fill": "transparent", "opacity": 1, "borderColor": frame["color"],
                                     "borderWidth": max(2, round(frame.get("width", 0.004) * 1000)), "radius": round(frame.get("radius", 0) * 1000)},
                           "box": {s["id"]: (lambda m: {"x": m, "y": m, "w": s["width"] - 2 * m, "h": s["height"] - 2 * m, "rotation": 0})(
                               round(min(s["width"], s["height"]) * frame.get("margin", 0.03))) for s in sizes}})
        if brand.get("logo"):
            layers.append({"id": "logo", "type": "image", "name": "Logo", "src": brand["logo"], "fit": "contain",
                           "watermark": True, "style": {"opacity": float(brand.get("logo_opacity", 0.9))},
                           "box": {s["id"]: logo_box(s["width"], s["height"]) for s in sizes}})
        pages.append({"id": sid, "name": f"Scene {sid}", "kind": kind.get("id"), "motion": kind.get("motion", "none"),
                      # proposed by the LLM while writing the script; the user changes it in the editing card
                      "effect": scene.get("effect") if scene.get("effect") in known_effects else None,
                      "effectWhy": scene.get("effect_why", "") if scene.get("effect") in known_effects else "",
                      "background": look.get("background", "#000000"),
                      "layers": layers})
    return {"format": FORMAT, "sizes": [s["id"] for s in sizes], "pages": pages,
            "transition": preset.get("transition", "cut"), "subtitleStyle": "line"}


def _draft_path(project: Project, card_id: str) -> Path:
    return project.card_dir(card_id) / "draft.json"


def get_draft(project: Project, card_id: str, inputs: dict[str, int], brand: dict | None = None) -> dict:
    """The working copy. Made from the approved results the first time; later it belongs to the user."""
    path = _draft_path(project, card_id)
    draft = read_json(path)
    if draft is None:
        draft = {"inputs": inputs, "doc": build_document(project, inputs, brand)}
        write_json(path, draft)
    return {**draft, "outdated": draft.get("inputs") != inputs}


def rebuild_draft(project: Project, card_id: str, inputs: dict[str, int], brand: dict | None = None) -> dict:
    draft = {"inputs": inputs, "doc": build_document(project, inputs, brand)}
    write_json(_draft_path(project, card_id), draft)
    return {**draft, "outdated": False}


def put_draft(project: Project, card_id: str, doc: dict, history: dict | None = None) -> None:
    path = _draft_path(project, card_id)
    draft = read_json(path) or {}
    if not isinstance(doc, dict) or not isinstance(doc.get("pages"), list):
        raise AppError("scene_invalid", card_id)
    # The undo history is kept with the project, so it survives closing the program.
    write_json(path, {**draft, "doc": doc, **({"history": history} if history is not None else {})})


def snapshot(project: Project, card_id: str, inputs: dict[str, int]):
    draft = read_json(_draft_path(project, card_id))
    if draft is None:
        raise AppError("card_no_result", card_id)
    if draft.get("inputs") != inputs:
        raise AppError("card_result_stale", card_id)
    return project.add_version(card_id, origin="manual", inputs=inputs, params={},
                               items=[Item(id="main", data=draft["doc"])])


def add_asset(project: Project, name: str, data: bytes) -> dict:
    """A picture the user puts on a layer (image, logo, mask): copied into the project."""
    if Path(name).suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg",
                                         ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"):
        raise AppError("source_unsupported", name, name=name)
    rel = f"assets/{uuid.uuid4().hex[:8]}_{safe_folder_name(Path(name).name)}"
    dest = project.root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return {"path": rel, "name": Path(name).name}


# ------------------------------------------------------------------ export

def _work(project: Project, card_id: str) -> Path:
    return project.card_dir(card_id) / "work" / "frames"


def start_export(project: Project, card_id: str) -> None:
    shutil.rmtree(_work(project, card_id), ignore_errors=True)


def add_frame(project: Project, card_id: str, page: str, size: str, png: bytes) -> None:
    """One rendered page in one size, exactly as the program's own Chromium drew it (preview = result)."""
    if not png.startswith(b"\x89PNG") or size not in {x["id"] for x in prompts.data_list("sizes")}:
        raise AppError("export_frame_invalid", f"{page}@{size}")
    w, h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    if f"{w}x{h}" != size:
        raise AppError("export_frame_invalid", f"{page}@{size}: {w}x{h}", got=f"{w}x{h}", size=size)
    folder = _work(project, card_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{safe_folder_name(page)}@{size}.png").write_bytes(png)


async def commit_export(project: Project, card_id: str, inputs: dict[str, int], formats: list[str], quality: int,
                        ffmpeg, upscale=None, scale: float = 0) -> Any:
    formats = [f for f in formats if f in EXPORT_FORMATS] or ["png"]
    frames = sorted(_work(project, card_id).glob("*.png"))
    if not frames:
        raise AppError("card_nothing_to_do", card_id)
    if upscale and scale > 1:   # the upscale step of the Final card: every rendered page is enlarged first
        bigger = []
        for frame in frames:
            out = await upscale(frame, frame.parent / "up", scale)
            target = frame.parent / "up" / frame.name
            out.rename(target)
            bigger.append(target)
        frames = bigger
    q = max(1, min(100, int(quality)))
    items, written = [], []
    try:
        for frame in frames:
            refs = []
            for fmt in formats:
                dest, rel = project.new_file_path(card_id, f"{project.data.name}_{frame.stem.replace('@', '_')}.{fmt}")
                written.append(dest)
                if fmt == "png":
                    shutil.copyfile(frame, dest)
                elif fmt == "jpg":   # no transparency in JPG: the picture is put on white
                    ok = await ffmpeg(["-i", str(frame), "-filter_complex",
                                       "[0]split[a][b];[a]drawbox=c=white:t=fill[bg];[bg][b]overlay,format=yuvj444p",
                                       "-frames:v", "1", "-q:v", str(max(1, round((100 - q) / 100 * 30) + 1)), str(dest)])
                else:
                    ok = await ffmpeg(["-i", str(frame), "-c:v", "libwebp", "-q:v", str(q), "-frames:v", "1", str(dest)])
                if fmt != "png" and not ok:
                    raise AppError("export_failed", f"{frame.name} -> {fmt}", format=fmt)
                refs.append(FileRef(path=rel, name=dest.name, kind="image"))
            page, size = frame.stem.split("@")
            items.append(Item(id=frame.stem, data={"page": page, "size": size, "formats": formats,
                                                   "upscaled": scale if upscale and scale > 1 else None}, files=refs))
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    v = project.add_version(card_id, origin="run", inputs=inputs, params={"formats": formats, "quality": q}, items=items)
    shutil.rmtree(_work(project, card_id), ignore_errors=True)
    return v
