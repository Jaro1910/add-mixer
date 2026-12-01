"""Prompts are put together from layers kept in data files (SPEC 9); the user does not write them.

    1. thematic pack   the industry: vocabulary, arguments, tone, visual style, forbidden promises
    2. preset          scene structure and the recipe for each slot
    3. model profile   how to write for the model that will receive the text (comes with the module)
    4. brand kit       tone, colours, fonts (stage 4)

Each layer is returned separately as well, so the interface can show where every part came from.
"""
from __future__ import annotations

import json
from typing import Any

from . import config
from .storage import read_json


def data_list(name: str) -> list[dict]:
    return read_json(config.DATA_DIR / f"{name}.json", [])


def pack(industry: str | None) -> dict:
    ids = {x["id"] for x in data_list("industries")}
    chosen = industry if industry in ids else "general"
    return read_json(config.DATA_DIR / "packs" / f"{chosen}.json") or read_json(config.DATA_DIR / "packs" / "general.json")


def language_name(value: str | None) -> str:
    """The language exactly as written in the brief."""
    return (value or "").strip() or "the language of the sources"


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {x}" for x in items)


def pack_layer(p: dict) -> str:
    parts = [f"Tone: {p['tone']}"]
    if p.get("arguments"):
        parts.append("Arguments that work in this industry (use only those the product card supports):\n" + _bullets(p["arguments"]))
    if p.get("vocabulary"):
        parts.append("Typical vocabulary: " + ", ".join(p["vocabulary"]))
    if p.get("calls_to_action"):
        parts.append("Examples of a call to action (adapt to the ad's language): " + "; ".join(p["calls_to_action"]))
    if p.get("visual_style"):
        parts.append(f"Visual style for image descriptions: {p['visual_style']}")
    if p.get("forbidden_promises"):
        parts.append("Never write:\n" + _bullets(p["forbidden_promises"]))
    if p.get("examples"):
        parts.append("Examples of the way of writing (for the manner only: never copy their wording or facts):\n" + _bullets(p["examples"]))
    return "\n".join(parts)


def structure_layer(structure: dict) -> str:
    lo, hi = structure.get("voiceover_words_per_scene", [6, 22])
    lines = []
    for i, s in enumerate(structure["scenes"]):
        kind = s.get("kind") or {}
        about = f" Kind of scene: {kind['name']['en']}. {kind['script_hint']}" if kind else ""
        lines.append(f"Scene {i + 1} ({s['block']}): {s['recipe']}{about}")
    return (f"Write exactly {len(structure['scenes'])} scenes, in this order:\n" + "\n".join(lines) +
            f"\nVoice-over of one scene: {lo} to {hi} words. On-screen text: at most "
            f"{structure.get('on_screen_text_max_chars', 60)} characters, not a copy of the voice-over. "
            "Its first line is the headline; a second line, if there is one, is a short subline. Wrap the one word or "
            "number that matters most in asterisks, like *-30%*.")


def profile_layer(profile: dict | None) -> str:
    """How to write the image description, so it suits the image model that will get it."""
    p = profile or {}
    style = {"tags": "comma-separated tags", "description": "a plain descriptive sentence or two"}.get(p.get("style"), "a plain descriptive sentence or two")
    out = [f"Write every image description in {language_name(p.get('language') or 'en')}, as {style}."]
    if p.get("max_words"):
        out.append(f"At most {p['max_words']} words each.")
    out.append("Describe only what should be visible: subject, setting, light, framing. No text in the image, "
               "no brand names other than the product's own.")
    return " ".join(out)


def brand_layer(brand: dict | None) -> str:
    if not brand:
        return ""
    tone = next((t["prompt"] for t in data_list("tones") if t["id"] == brand.get("tone")), brand.get("tone"))
    brand = {**brand, "tone": tone}
    keys = [("tone", "Brand tone"), ("colors", "Brand colours"), ("fonts", "Brand fonts")]
    return "\n".join(f"{label}: {brand[k] if isinstance(brand[k], str) else ', '.join(map(str, brand[k]))}"
                     for k, label in keys if brand.get(k))


FACTS_RULE = ("Use only facts from the PRODUCT CARD below. Do not add features, numbers, prices, awards, opinions, "
              "dates or promises that are not in it. If the card has no price, do not mention a price.")


def spoken_layer(tts_profile: dict | None) -> str:
    """How to write the text the TTS model reads, as its module asks (numbers, units, abbreviations in words)."""
    p = tts_profile or {}
    if not p.get("spoken_text"):
        return ""
    return ("For every scene also write `voiceover_spoken`: the voice-over exactly as it is to be read aloud by the "
            "speech model. The `voiceover` itself keeps digits and abbreviations; it is what the viewer reads.\n"
            + _bullets(p.get("spoken_rules") or []))


def voice_layer(tts_profile: dict | None) -> str:
    """For a speech model that makes a voice from a description: the voice of the ad and the way every scene is spoken."""
    p = tts_profile or {}
    if not p.get("voice_design"):
        return ""
    return "The speech model makes the voice from a description.\n" + _bullets(p.get("voice_rules") or [])


# A photo of the product without a background is only the model of the product: the scene around it is written here.
CUT_OUT = (" [The product alone, without a background. It is never shown like this: for a scene with it, the image "
           "description is the place and the light the product is put into, not a plain background.]")


def materials_layer(materials: list[dict] | None) -> str:
    """The user's own pictures and frames, so the scenes are written for what is really available."""
    if not materials:
        return ""
    return ("The user gave these pictures. Write the scenes so that they can be shown with them; the image "
            "description of a scene says what the picture for that scene should show.\n"
            + "\n".join(f"- M{i + 1}: {m['shows']}" + (CUT_OUT if m.get("cutout") else "") for i, m in enumerate(materials)))


def scenery_layer(image_profile: dict | None) -> str:
    """How the picture made from a reference is written: what it is about comes from the product card and the
    scene, the way of writing from the image module's profile."""
    p = image_profile or {}
    out = ["For every scene with a material also write `scenery` (empty when no material fits): the text the image "
           "model gets together with the best material when that material is the reference of a new picture. The "
           "new picture shows exactly what the material shows, in a scenery. The PRODUCT CARD says what that thing "
           "is and what it is used for; the scene's voice-over is what the viewer hears at that moment. Put the thing "
           "where and how it is really used, in a place and a situation that fit those words. The background of the "
           f"material itself is never part of it. Write it in {language_name(p.get('language') or 'en')}"
           + (f", at most {p['max_words']} words." if p.get("max_words") else ".")]
    if p.get("edit_rules"):
        out.append("How to write for this image model:\n" + _bullets(p["edit_rules"]))
    return "\n".join(out)


def effects_layer(effects: list[dict] | None) -> str:
    """Overlaid effects the model may propose for a scene; the user decides about them in the editing card."""
    if not effects:
        return ""
    return ("For every scene also set `effect`: one overlaid animation from this list that fits what the scene shows "
            "and says, or \"none\". Most scenes need none: propose an effect only where it clearly adds to the scene. "
            "In `effect_why` give the reason in one short sentence (empty for none).\n"
            + ", ".join(f"{e['id']} ({e['name'].get('en', e['id'])})" for e in effects))


def script_layers(brief: dict, structure: dict, image_profile: dict | None, brand: dict | None = None,
                  tts_profile: dict | None = None, materials: list[dict] | None = None,
                  effects: list[dict] | None = None) -> list[dict]:
    lang = language_name(brief.get("language"))
    layers = [
        {"id": "task", "title": "Task", "text":
            f"You write the script of an advertisement. Voice-over and on-screen text are in {lang}. {FACTS_RULE}"},
        {"id": "pack", "title": "Thematic pack", "text": pack_layer(pack(brief.get("industry")))},
        {"id": "preset", "title": "Preset", "text": structure_layer(structure)},
        {"id": "model_profile", "title": "Model profile", "text": profile_layer(image_profile)},
    ]
    own = materials_layer(materials)
    if own:
        layers.append({"id": "materials", "title": "Materials", "text": own})
    fx = effects_layer(effects)
    if fx:
        layers.append({"id": "effects", "title": "Effects", "text": fx})
    spoken = "\n\n".join(x for x in (spoken_layer(tts_profile), voice_layer(tts_profile)) if x)
    if spoken:
        layers.append({"id": "voice_profile", "title": "Voice model profile", "text": spoken})
    b = brand_layer(brand)
    if b:
        layers.append({"id": "brand", "title": "Brand kit", "text": b})
    return layers


def join(layers: list[dict]) -> str:
    return "\n\n".join(f"## {layer['title']}\n{layer['text']}" for layer in layers if layer["text"])


def with_data(prompt: str, **blocks: Any) -> str:
    out = [prompt]
    for name, value in blocks.items():
        body = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)
        out.append(f"## {name.upper().replace('_', ' ')}\n{body}")
    return "\n\n".join(out)
