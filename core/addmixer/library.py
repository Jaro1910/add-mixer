"""The user's libraries kept outside projects: brand kits (SPEC 9) and LoRA files (SPEC 6)."""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from .errors import AppError
from .project import Project, safe_folder_name
from .storage import read_json, write_json

KIT_FIELDS = ("name", "colors", "fonts", "tone", "logo_opacity", "loras", "voice")


class Library:
    def __init__(self, home: Path):
        self.home = home

    # ---- brand kits: logo, colours, fonts, tone (product photos, LoRA and voice are chosen from their libraries)
    def _kit_dir(self, kit_id: str) -> Path:
        if not kit_id or safe_folder_name(kit_id) != kit_id:
            raise AppError("brand_not_found", kit_id, status=404)
        return self.home / "brand_kits" / kit_id

    def kits(self) -> list[dict]:
        out = []
        for path in sorted((self.home / "brand_kits").glob("*/kit.json")):
            kit = read_json(path)
            if kit:
                out.append(kit)
        return out

    def kit(self, kit_id: str) -> dict:
        kit = read_json(self._kit_dir(kit_id) / "kit.json")
        if kit is None:
            raise AppError("brand_not_found", kit_id, status=404)
        return kit

    def save_kit(self, kit_id: str | None, data: dict) -> dict:
        kit = self.kit(kit_id) if kit_id else {"id": uuid.uuid4().hex[:8], "logo": None}
        kit.update({k: data[k] for k in KIT_FIELDS if k in data})
        if not str(kit.get("name") or "").strip():
            raise AppError("brand_name_empty")
        write_json(self._kit_dir(kit["id"]) / "kit.json", kit)
        return kit

    def set_logo(self, kit_id: str, name: str, data: bytes) -> dict:
        kit = self.kit(kit_id)
        suffix = Path(name).suffix.lower()
        if suffix not in (".png", ".webp", ".svg", ".jpg", ".jpeg"):
            raise AppError("source_unsupported", name, name=name)
        folder = self._kit_dir(kit_id)
        for old in folder.glob("logo.*"):
            old.unlink()
        (folder / f"logo{suffix}").write_bytes(data)
        kit["logo"] = f"logo{suffix}"
        write_json(folder / "kit.json", kit)
        return kit

    def logo_file(self, kit_id: str) -> Path:
        kit = self.kit(kit_id)
        path = self._kit_dir(kit_id) / str(kit.get("logo") or "")
        if not kit.get("logo") or not path.is_file():
            raise AppError("file_not_found", kit_id, status=404)
        return path

    def delete_kit(self, kit_id: str) -> None:
        shutil.rmtree(self._kit_dir(kit_id), ignore_errors=True)

    def for_project(self, project: Project, kit_id: str | None) -> dict | None:
        """The kit as a project uses it: the logo is copied into the project, so the project stays complete."""
        if not kit_id:
            return None
        try:
            kit = self.kit(kit_id)
        except AppError:
            return None
        out = {k: kit.get(k) for k in ("name", "colors", "fonts", "tone", "logo_opacity") if kit.get(k) not in (None, "", [])}
        if kit.get("logo"):
            src = self.logo_file(kit_id)
            rel = f"assets/brand_{kit_id}_{src.name}"
            dest = project.root / rel
            if not dest.is_file() or dest.stat().st_mtime < src.stat().st_mtime:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
            out["logo"] = rel
        return out

    # ---- voices: a sample with its transcript and language, not data of one TTS model,
    #      so a voice survives a change of the TTS module (SPEC 6)
    def _voices_path(self) -> Path:
        return self.home / "voices" / "voices.json"

    def voices(self) -> list[dict]:
        return [v for v in read_json(self._voices_path(), []) if Path(v["sample"]).is_file()]

    def voice(self, voice_id: str | None) -> dict | None:
        return next((v for v in self.voices() if v["id"] == voice_id), None) if voice_id else None

    def save_voice(self, voice_id: str | None, data: dict, sample_name: str | None = None,
                   sample: bytes | None = None) -> dict:
        items = read_json(self._voices_path(), [])
        entry = next((x for x in items if x["id"] == voice_id), None)
        if entry is None:
            if not sample:
                raise AppError("voice_sample_missing")
            entry = {"id": uuid.uuid4().hex[:8]}
            items.append(entry)
        for key in ("name", "transcript", "language"):
            if key in data:
                entry[key] = data[key]
        if sample:
            suffix = Path(sample_name or "sample.wav").suffix.lower()
            if suffix not in (".wav", ".mp3", ".flac", ".m4a", ".ogg"):
                raise AppError("source_unsupported", sample_name or "", name=sample_name or "")
            dest = self.home / "voices" / f"{entry['id']}{suffix}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(sample)
            entry["sample"] = str(dest)
        if not str(entry.get("name") or "").strip():
            raise AppError("voice_name_empty")
        write_json(self._voices_path(), items)
        return entry

    def delete_voice(self, voice_id: str) -> None:
        items = read_json(self._voices_path(), [])
        for v in items:
            if v["id"] == voice_id:
                Path(v.get("sample", "")).unlink(missing_ok=True)
        write_json(self._voices_path(), [v for v in items if v["id"] != voice_id])

    # ---- LoRA: ready files only, each tied to the family of its base model
    def _loras_path(self) -> Path:
        return self.home / "loras.json"

    def loras(self) -> list[dict]:
        items = read_json(self._loras_path(), [])
        for it in items:
            it["exists"] = Path(it["path"]).is_file()
        return items

    def save_lora(self, lora_id: str | None, data: dict) -> dict:
        items = read_json(self._loras_path(), [])
        entry = next((x for x in items if x["id"] == lora_id), None)
        if entry is None:
            entry = {"id": uuid.uuid4().hex[:8]}
            items.append(entry)
        for key in ("name", "path", "family", "trigger_words", "strength", "preview"):
            if key in data:
                entry[key] = data[key]
        path = Path(str(entry.get("path") or "")).expanduser()
        if not path.is_file():
            raise AppError("lora_file_missing", str(path), path=str(path))
        if not str(entry.get("family") or "").strip():
            raise AppError("lora_family_empty")
        entry["path"], entry["name"] = str(path), str(entry.get("name") or path.stem)
        entry.setdefault("strength", 1.0)
        entry.setdefault("trigger_words", "")
        write_json(self._loras_path(), [{k: v for k, v in x.items() if k != "exists"} for x in items])
        return entry

    def delete_lora(self, lora_id: str) -> None:
        """Removes the entry only; the file is the user's and stays where it is."""
        write_json(self._loras_path(), [x for x in read_json(self._loras_path(), []) if x["id"] != lora_id])

    def resolve_loras(self, chosen: list[dict], capabilities: dict) -> tuple[list[dict], str]:
        """Checks the chosen LoRAs against the image model. Returns (what the module gets, trigger words)."""
        if not chosen:
            return [], ""
        known = {x["id"]: x for x in self.loras()}
        out, words = [], []
        for c in chosen:
            lora = known.get(c.get("id"))
            if lora is None or not lora["exists"]:
                raise AppError("lora_file_missing", str(c.get("id")), path=(lora or {}).get("path", ""))
            if not capabilities.get("lora") or capabilities.get("lora_family") != lora["family"]:
                # SPEC 6: a LoRA cannot be attached to a model it was not made for.
                raise AppError("lora_incompatible", lora["name"], name=lora["name"], family=lora["family"],
                               model_family=str(capabilities.get("lora_family") or "—"))
            out.append({"path": lora["path"], "strength": float(c.get("strength") or lora.get("strength") or 1.0)})
            if lora.get("trigger_words"):
                words.append(lora["trigger_words"])
        return out, ", ".join(words)
