"""Project on disk: a folder with project.json plus versioned card results.

Layout:
    project.json
    cards/<card>/versions/0001.json
    cards/<card>/files/<name>
    sources/
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .errors import AppError
from .flows import Flow, validate_flow
from .storage import read_json, write_json

FORMAT_VERSION = 1


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class FileRef(BaseModel):
    path: str  # relative to the project folder, forward slashes
    name: str
    kind: str = "other"  # image | audio | video | other


class Item(BaseModel):
    """One element of a result: one scene, one sentence of the voice-over, ..."""
    id: str
    data: Any = None
    files: list[FileRef] = []
    meta: dict[str, Any] = {}  # "metryczka": module, model, version, seed, params


class Version(BaseModel):
    n: int
    created: str
    origin: str = "run"  # run | regenerate | manual
    regenerated_item: str | None = None
    inputs: dict[str, int] = {}  # earlier card id -> version number this result was made from
    params: dict[str, Any] = {}
    items: list[Item] = []

    def item(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)


class CardRecord(BaseModel):
    current: int | None = None   # version shown / waiting for review
    approved: int | None = None  # version later cards are allowed to use
    versions: list[int] = []
    last_error: dict | None = None


class ProjectFile(BaseModel):
    format_version: int = FORMAT_VERSION
    id: str
    name: str
    created: str
    modified: str
    settings: dict[str, Any] = {}
    flow: Flow
    cards: dict[str, CardRecord] = Field(default_factory=dict)


def safe_folder_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned or "project"


class Project:
    def __init__(self, root: Path, data: ProjectFile):
        self.root = root
        self.data = data
        self._versions: dict[tuple[str, int], Version] = {}

    # ---- create / load / save
    @classmethod
    def create(cls, parent: Path, name: str, flow: Flow) -> "Project":
        name = name.strip()
        if not name:
            raise AppError("project_name_empty")
        problems = validate_flow(flow)
        if problems:
            raise AppError("flow_invalid", problems=problems)
        root = parent / safe_folder_name(name)
        if root.exists() and any(root.iterdir()):
            raise AppError("project_folder_exists", str(root), path=str(root))
        root.mkdir(parents=True, exist_ok=True)
        (root / "sources").mkdir(exist_ok=True)
        stamp = now()
        data = ProjectFile(id=uuid.uuid4().hex, name=name, created=stamp, modified=stamp, flow=flow,
                           cards={c.id: CardRecord() for c in flow.cards})
        project = cls(root, data)
        project.save()
        return project

    @classmethod
    def load(cls, root: Path) -> "Project":
        raw = read_json(root / "project.json")
        if raw is None:
            raise AppError("project_not_found", str(root), status=404, path=str(root))
        if raw.get("format_version", 0) > FORMAT_VERSION:
            raise AppError("project_too_new", str(root), path=str(root))
        try:
            data = ProjectFile.model_validate(raw)
        except Exception as e:  # noqa: BLE001
            raise AppError("project_damaged", str(e), path=str(root)) from e
        for c in data.flow.cards:
            data.cards.setdefault(c.id, CardRecord())
        return cls(root, data)

    def save(self) -> None:
        self.data.modified = now()
        write_json(self.root / "project.json", self.data.model_dump())

    # ---- versions
    def card_dir(self, card_id: str) -> Path:
        return self.root / "cards" / card_id

    def version(self, card_id: str, n: int) -> Version:
        key = (card_id, n)
        if key not in self._versions:
            raw = read_json(self.card_dir(card_id) / "versions" / f"{n:04d}.json")
            if raw is None:
                raise AppError("version_not_found", f"{card_id} v{n}", status=404)
            self._versions[key] = Version.model_validate(raw)
        return self._versions[key]

    def add_version(self, card_id: str, *, origin: str, inputs: dict[str, int], params: dict, items: list[Item],
                    regenerated_item: str | None = None) -> Version:
        rec = self.data.cards[card_id]
        n = (max(rec.versions) + 1) if rec.versions else 1
        v = Version(n=n, created=now(), origin=origin, inputs=inputs, params=params, items=items,
                    regenerated_item=regenerated_item)
        write_json(self.card_dir(card_id) / "versions" / f"{n:04d}.json", v.model_dump())
        self._versions[(card_id, n)] = v
        rec.versions.append(n)
        rec.current = n
        rec.last_error = None
        self.save()
        return v

    def new_file_path(self, card_id: str, name: str) -> tuple[Path, str]:
        """Reserve a unique place for a result file; returns (absolute, project-relative)."""
        folder = self.card_dir(card_id) / "files"
        folder.mkdir(parents=True, exist_ok=True)
        safe = safe_folder_name(Path(name).name)
        rel = f"cards/{card_id}/files/{uuid.uuid4().hex[:8]}_{safe}"
        return self.root / rel, rel

    def resolve_file(self, rel: str) -> Path:
        path = (self.root / rel).resolve()
        if not path.is_relative_to(self.root.resolve()) or not path.is_file():
            raise AppError("file_not_found", rel, status=404)
        return path
