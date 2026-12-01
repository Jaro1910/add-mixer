from pathlib import Path

import pytest

from addmixer import cards
from addmixer.errors import AppError
from addmixer.flows import CardDef, Flow, validate_flow
from addmixer.project import Item, Project


def flow(*defs) -> Flow:
    return Flow(id="t", cards=[CardDef(**d) for d in defs])


CHAIN = flow({"id": "a", "kind": "input"}, {"id": "b", "kind": "input", "requires": ["a"]},
             {"id": "c", "kind": "input", "requires": ["b"]})


def codes(f):
    return [p["code"] for p in validate_flow(f)]


def test_valid_flow():
    assert validate_flow(CHAIN) == []


def test_flow_rejects_later_dependency():
    f = flow({"id": "a", "kind": "input", "requires": ["b"]}, {"id": "b", "kind": "input"})
    assert codes(f) == ["flow_requires_later_card"]


def test_flow_rejects_unknown_self_duplicate_role():
    assert codes(flow({"id": "a", "kind": "input", "requires": ["x"]})) == ["flow_unknown_dependency"]
    assert codes(flow({"id": "a", "kind": "input", "requires": ["a"]})) == ["flow_self_dependency"]
    assert "flow_duplicate_card" in codes(flow({"id": "a", "kind": "input"}, {"id": "a", "kind": "input"}))
    assert codes(flow({"id": "a", "role": "nonsense"})) == ["flow_unknown_role"]
    f = flow({"id": "a", "kind": "input"}, {"id": "b", "role": "image", "files": {"x": "a"}})
    assert codes(f) == ["flow_undeclared_dependency"]


def test_project_rejects_invalid_flow(tmp_path):
    bad = flow({"id": "a", "kind": "input", "requires": ["b"]}, {"id": "b", "kind": "input"})
    with pytest.raises(AppError) as e:
        Project.create(tmp_path, "x", bad)
    assert e.value.code == "flow_invalid"


def states(p):
    return {k: v["state"] for k, v in cards.compute_states(p).items()}


def test_states_and_staleness(tmp_path: Path):
    p = Project.create(tmp_path, "Test: project?", CHAIN)
    assert states(p) == {"a": "ready", "b": "locked", "c": "locked"}
    with pytest.raises(AppError):
        cards.submit_input(p, "b", {"x": 1})  # locked

    cards.submit_input(p, "a", {"x": 1})
    assert states(p) == {"a": "review", "b": "locked", "c": "locked"}  # only approved results go further
    cards.approve(p, "a")
    cards.submit_input(p, "b", {"x": 1}); cards.approve(p, "b")
    cards.submit_input(p, "c", {"x": 1}); cards.approve(p, "c")
    assert states(p) == {"a": "approved", "b": "approved", "c": "approved"}

    # go back to the first card and change it
    cards.submit_input(p, "a", {"x": 2})
    assert states(p) == {"a": "review", "b": "approved", "c": "approved"}  # nothing changes until approval
    cards.approve(p, "a")
    assert states(p) == {"a": "approved", "b": "stale", "c": "stale"}
    assert p.data.cards["b"].approved == 1  # nothing was deleted or recomputed

    # stale result cannot be approved again; a stale card can be re-run
    with pytest.raises(AppError):
        cards.approve(p, "b")
    cards.submit_input(p, "b", {"x": 2})
    assert states(p) == {"a": "approved", "b": "review", "c": "stale"}
    cards.approve(p, "b")
    assert states(p)["c"] == "stale"

    # returning to the previous versions makes the old later results valid again
    cards.select_version(p, "a", 1); cards.approve(p, "a")
    cards.select_version(p, "b", 1); cards.approve(p, "b")
    assert states(p) == {"a": "approved", "b": "approved", "c": "approved"}


def test_reload_keeps_state(tmp_path: Path):
    p = Project.create(tmp_path, "persist", CHAIN)
    cards.submit_input(p, "a", {"x": 1}); cards.approve(p, "a")
    cards.submit_input(p, "b", {"y": 1})
    before = cards.compute_states(p)
    q = Project.load(p.root)
    assert cards.compute_states(q) == before
    assert q.data.id == p.data.id and q.version("a", 1).items[0].data == {"x": 1}


def test_unapprove_locks_later(tmp_path: Path):
    p = Project.create(tmp_path, "u", CHAIN)
    cards.submit_input(p, "a", {}); cards.approve(p, "a")
    cards.submit_input(p, "b", {}); cards.approve(p, "b")
    cards.unapprove(p, "a")
    assert states(p) == {"a": "review", "b": "stale", "c": "locked"}


def test_template_and_foreach(tmp_path: Path):
    f = flow({"id": "s", "kind": "input"},
             {"id": "img", "role": "image", "requires": ["s"], "foreach": {"card": "s", "path": "scenes"},
              "params": {"prompt": "A {item.what} for {s.brand}", "n": "{item.n}"}})
    p = Project.create(tmp_path, "t", f)
    cards.submit_input(p, "s", {"brand": "ACME", "scenes": [{"id": "k1", "what": "cat", "n": 7}, {"what": "dog"}]})
    cards.approve(p, "s")
    inputs = cards.require_runnable(p, "img")
    plan = cards.item_plan(p, f.card("img"), inputs)
    assert [i for i, _ in plan] == ["k1", "item2"]
    params, files = cards.build_request(p, f.card("img"), inputs, "k1", plan[0][1], {"seed": 5})
    assert params == {"prompt": "A cat for ACME", "n": 7, "seed": 5} and files == {}


def test_every_shipped_manifest_loads(tmp_path):
    """A module whose manifest cannot be read disappears from the program, so none may be broken."""
    from addmixer import config
    from addmixer.registry import Registry
    registry = Registry([config.BUILTIN_MODULES_DIR])
    assert registry.problems == []
    for expected in ("qwen_image_21", "gemma4_ollama", "whisper_large_v3", "birefnet", "voxcpm2", "ace_step", "wan22_local", "seedvr2_local"):
        assert expected in registry.modules
