"""Card engine: states, dependency graph, staleness (SPEC 10).

Stored per card: which version is shown (`current`) and which is approved.
Everything else is derived, never stored:

    locked    an earlier required card has no usable approved result
    ready     can be run, has no result yet
    review    has a result waiting for approval
    approved  approved result, made from the currently approved earlier results
    stale     its result was made from earlier results that are no longer the approved ones

Because staleness is derived from "which earlier versions was this made from",
going back to a previous version of an earlier card makes later cards valid
again without recomputing anything. The program never recomputes on its own.
"""
from __future__ import annotations

import re
from typing import Any

from .errors import AppError
from .flows import CardDef
from .project import Item, Project, Version


_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_.]+)\}")


class CardView(dict):
    """state, runnable, can_approve, usable (version later cards may use), current_fresh"""


def compute_states(project: Project) -> dict[str, dict]:
    usable: dict[str, int | None] = {}
    out: dict[str, dict] = {}
    for c in project.data.flow.cards:
        rec = project.data.cards[c.id]
        upstream = {dep: usable.get(dep) for dep in c.requires}
        deps_ok = all(v is not None for v in upstream.values())

        def fresh(n: int | None) -> bool:
            return n is not None and deps_ok and project.version(c.id, n).inputs == upstream

        current_fresh = fresh(rec.current)
        if fresh(rec.approved):
            usable[c.id] = rec.approved
            state = "approved" if rec.current == rec.approved else "review"
        else:
            usable[c.id] = None
            if rec.current is None:
                state = "ready" if deps_ok else "locked"
            elif current_fresh:
                state = "review"
            else:
                state = "stale"
        out[c.id] = {
            "state": state,
            "runnable": deps_ok,
            "can_approve": current_fresh and rec.current != usable[c.id],
            "usable": usable[c.id],
            "current_fresh": current_fresh,
            "inputs_now": upstream if deps_ok else None,
            "blocked_by": [d for d, v in upstream.items() if v is None],
        }
    return out


def require_runnable(project: Project, card_id: str) -> dict[str, int]:
    st = compute_states(project)[card_id]
    if not st["runnable"]:
        raise AppError("card_locked", card_id, blocked_by=st["blocked_by"])
    return dict(st["inputs_now"])


def approve(project: Project, card_id: str) -> None:
    st = compute_states(project)[card_id]
    rec = project.data.cards[card_id]
    if rec.current is None:
        raise AppError("card_no_result", card_id)
    if not st["current_fresh"]:
        raise AppError("card_result_stale", card_id)
    rec.approved = rec.current
    project.save()


def unapprove(project: Project, card_id: str) -> None:
    project.data.cards[card_id].approved = None
    project.save()


def select_version(project: Project, card_id: str, n: int) -> None:
    rec = project.data.cards[card_id]
    if n not in rec.versions:
        raise AppError("version_not_found", f"{card_id} v{n}", status=404)
    rec.current = n
    project.save()


def submit_input(project: Project, card_id: str, data: dict) -> Version:
    card = project.data.flow.card(card_id)
    if card.kind != "input":
        raise AppError("card_not_input", card_id)
    inputs = require_runnable(project, card_id)
    return project.add_version(card_id, origin="manual", inputs=inputs, params={},
                               items=[Item(id="main", data=data)])


def edit_current(project: Project, card_id: str, data: Any, item_id: str | None = None) -> Version:
    """The user's correction of a result: a new version made from the same earlier results (SPEC 8)."""
    rec = project.data.cards[card_id]
    if rec.current is None:
        raise AppError("card_no_result", card_id)
    base = project.version(card_id, rec.current)
    target = item_id or (base.items[0].id if base.items else None)
    if base.item(target or "") is None:
        raise AppError("item_not_found", str(target), status=404)
    items = [it.model_copy(update={"data": data, "meta": {**it.meta, "edited": True}}) if it.id == target else it
             for it in base.items]
    return project.add_version(card_id, origin="edit", inputs=dict(base.inputs), params=base.params, items=items)


def input_defaults(project: Project, card_id: str) -> dict:
    """Default values of an input card; "{card.path}" is read from the approved result of an earlier card."""
    card = project.data.flow.card(card_id)
    usable = {cid: st["usable"] for cid, st in compute_states(project).items()}
    context = {}
    for dep in card.requires:
        if usable.get(dep) is not None:
            v = project.version(dep, usable[dep])
            context[dep] = v.items[0].data if v.items else None
    out = {}
    for f in card.fields:
        whole = _PLACEHOLDER.fullmatch(f.default) if isinstance(f.default, str) else None
        out[f.id] = _dig(context, whole.group(1)) if whole else f.default
    return out


# ---------------------------------------------------------------- job planning

def item_plan(project: Project, card: CardDef, inputs: dict[str, int]) -> list[tuple[str, Any]]:
    """Which elements this card produces: [(item id, source element)]."""
    if card.foreach is None:
        return [("main", None)]
    src = project.version(card.foreach.card, inputs[card.foreach.card])
    if card.foreach.path is None:
        return [(it.id, it.data) for it in src.items]
    main = src.items[0].data if src.items else None
    elements = _dig(main, card.foreach.path)
    if not isinstance(elements, list):
        raise AppError("flow_foreach_not_list", f"{card.foreach.card}.{card.foreach.path}")
    plan = []
    for i, el in enumerate(elements):
        item_id = str(el.get("id")) if isinstance(el, dict) and el.get("id") is not None else f"item{i + 1}"
        plan.append((item_id, el))
    return plan


def _dig(value: Any, path: str) -> Any:
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def _dep_item(version: Version, item_id: str) -> Item | None:
    return version.item(item_id) or (version.items[0] if len(version.items) == 1 else None)




def build_request(project: Project, card: CardDef, inputs: dict[str, int], item_id: str, element: Any,
                  user_params: dict) -> tuple[dict, dict[str, Any]]:
    """Fill the card's parameter template for one element.

    Returns (params, files) where files maps a module input name to a FileRef.
    """
    context: dict[str, Any] = {"item": element}
    for dep, n in inputs.items():
        v = project.version(dep, n)
        it = _dep_item(v, item_id)
        context[dep] = it.data if it is not None else [i.data for i in v.items]

    def fill(value: Any) -> Any:
        if isinstance(value, str):
            whole = _PLACEHOLDER.fullmatch(value)
            if whole:
                return _dig(context, whole.group(1))
            return _PLACEHOLDER.sub(lambda m: str(_dig(context, m.group(1)) or ""), value)
        if isinstance(value, dict):
            return {k: fill(x) for k, x in value.items()}
        if isinstance(value, list):
            return [fill(x) for x in value]
        return value

    params = fill(card.params)
    params.update(user_params or {})
    files = {}
    for name, dep in card.files.items():
        it = _dep_item(project.version(dep, inputs[dep]), item_id)
        if it is None or not it.files:
            raise AppError("card_missing_input_file", f"{card.id}: {name} from {dep}")
        files[name] = it.files[0]
    return params, files
