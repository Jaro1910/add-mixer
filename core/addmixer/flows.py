"""Card flow: the dependency graph a preset declares (SPEC 10)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ROLES = ["llm", "vision", "transcription", "image", "background_removal", "video", "tts", "music", "upscale"]


class ForEach(BaseModel):
    """One result element per element of an earlier card (e.g. one image per scene)."""
    card: str
    path: str | None = None  # list inside that card's data; None = that card's own elements


class InputField(BaseModel):
    id: str
    type: Literal["text", "textarea", "select", "multiselect", "sources"] = "text"
    label: dict[str, str] = {}
    options_from: str | None = None   # a data list: sizes, industries, languages
    default: Any = None               # may refer to an approved earlier card, e.g. "{product.category}"
    required: bool = False


class CardDef(BaseModel):
    id: str
    title: dict[str, str] = {}
    kind: Literal["input", "job", "task", "editor", "export"] = "job"
    task: str | None = None  # for kind == "task": a text card that needs several model calls (see tasks.py)
    role: str | None = None
    function: str | None = None
    requires: list[str] = []
    foreach: ForEach | None = None
    params: dict[str, Any] = {}
    files: dict[str, str] = {}  # module input name -> earlier card id
    fields: list[InputField] = []  # for kind == "input"


class Flow(BaseModel):
    id: str
    name: dict[str, str] = {}
    cards: list[CardDef] = Field(default_factory=list)

    def card(self, card_id: str) -> CardDef:
        for c in self.cards:
            if c.id == card_id:
                return c
        raise KeyError(card_id)


def validate_flow(flow: Flow) -> list[dict]:
    """Return a list of problems; empty means the flow is valid.

    A flow is rejected when a card requires something from a later step,
    an unknown card, or itself (SPEC 10).
    """
    problems: list[dict] = []
    order = {}
    for i, c in enumerate(flow.cards):
        if c.id in order:
            problems.append({"code": "flow_duplicate_card", "card": c.id})
        order.setdefault(c.id, i)
    for i, c in enumerate(flow.cards):
        for dep in c.requires:
            if dep == c.id:
                problems.append({"code": "flow_self_dependency", "card": c.id})
            elif dep not in order:
                problems.append({"code": "flow_unknown_dependency", "card": c.id, "requires": dep})
            elif order[dep] > i:
                problems.append({"code": "flow_requires_later_card", "card": c.id, "requires": dep})
        if c.kind == "task":
            from .tasks import TASKS
            if c.task not in TASKS:
                problems.append({"code": "flow_unknown_task", "card": c.id, "task": c.task or ""})
        if c.kind == "job":
            if c.role not in ROLES:
                problems.append({"code": "flow_unknown_role", "card": c.id, "role": c.role or ""})
        refs = list(c.files.values()) + ([c.foreach.card] if c.foreach else [])
        for ref in refs:
            if ref not in c.requires:
                problems.append({"code": "flow_undeclared_dependency", "card": c.id, "requires": ref})
    return problems
