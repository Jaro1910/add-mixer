"""End-to-end on real dummy module processes (separate processes, real HTTP contract)."""
import asyncio
import json
import os
import re
from pathlib import Path

import pytest

from addmixer import cards
from addmixer.core import Core
from addmixer.gpu import Device
from addmixer.flows import Flow
from addmixer.project import Project
from addmixer.storage import read_json
from conftest import FIXTURES, SIMULATE

os.environ["ADDMIXER_DUMMY_DELAY"] = "0.15"


def run(coro):
    return asyncio.run(coro)


async def finish(core, job):
    await job.task
    return job


async def make(tmp_path, gpus=(24000, 12000)):
    core = Core(home=tmp_path / "home", devices=[Device(i, f"gpu{i}", mb) for i, mb in enumerate(gpus)])
    project = Project.create(tmp_path / "projects", "Demo", Flow.model_validate(read_json(FIXTURES / "demo_flow.json")))
    core.projects[project.data.id] = project
    cards.submit_input(project, "sources", {"text": "A red bicycle", "url": ""})
    cards.approve(project, "sources")
    return core, project


async def run_ok(core, project, card, **kw):
    job = await finish(core, core.run_card(project, card, **kw))
    assert job.state == "done", job.error
    return job


def state(project, card):
    return cards.compute_states(project)[card]["state"]


def test_full_demo_flow_all_roles(tmp_path: Path):
    async def go():
        core, p = await make(tmp_path)
        try:
            for card in [c.id for c in p.data.flow.cards][1:]:
                assert state(p, card) == "ready", card
                await run_ok(core, p, card)
                assert state(p, card) == "review"
                cards.approve(p, card)
            assert all(s["state"] == "approved" for s in cards.compute_states(p).values())

            v = p.version("images", 1)
            assert [i.id for i in v.items] == ["s1", "s2", "s3"]
            meta = v.items[0].meta
            assert meta["module"] == "dummy_image" and "seed" in meta and meta["params"]["width"] == 544
            assert (p.root / v.items[0].files[0].path).read_bytes()[:4] == b"\x89PNG"
            assert len(p.version("subtitles", 1).items[0].data["words"]) > 0
            assert (p.root / p.version("final", 1).items[0].files[0].path).stat().st_size > 1000
            assert len(p.version("cutout", 1).items[0].files) == 2

            # regenerate one scene: the others stay byte-for-byte the same objects
            await run_ok(core, p, "images", item_id="s2")
            v2 = p.version("images", 2)
            assert v2.items[0] == v.items[0] and v2.items[2] == v.items[2] and v2.items[1] != v.items[1]
            assert v2.regenerated_item == "s2" and p.data.cards["images"].approved == 1
            assert state(p, "images") == "review" and state(p, "video") == "approved"
            cards.approve(p, "images")
            assert state(p, "video") == "stale" and state(p, "final") == "stale" and state(p, "voice") == "approved"

            # reopening the project gives the same state
            again = Project.load(p.root)
            assert cards.compute_states(again) == cards.compute_states(p)
        finally:
            await core.shutdown()
    run(go())


def test_card_taken_by_another_program_is_passed_over(tmp_path: Path, monkeypatch):
    """A model that fits on two cards goes to the one another program has not filled; a card too small is never used."""
    from addmixer import gpu
    core = Core(home=tmp_path / "home", devices=[Device(0, "big", 24000), Device(1, "middle", 20000), Device(2, "small", 12000)])
    info = core.registry.modules["dummy_image"]   # declares 14000 MB
    monkeypatch.setattr(gpu, "real_usage", lambda: {})
    assert core.gpu.choose(info)[0][0].index == 1          # the smallest card that fits
    monkeypatch.setattr(gpu, "real_usage", lambda: {1: 9000})
    assert core.gpu.choose(info)[0][0].index == 0          # the middle card is taken by another program
    monkeypatch.setattr(gpu, "real_usage", lambda: {0: 23000, 1: 9000})
    assert core.gpu.choose(info)[0][0].index in (0, 1)     # nowhere free: still never the small card
    asyncio.run(core.shutdown())



@pytest.mark.parametrize("simulate,code", [("error", "module_error"), ("oom", "out_of_vram"), ("crash", "module_crashed")])
def test_failures_keep_approved_results(tmp_path: Path, simulate, code):
    async def go():
        core, p = await make(tmp_path)
        try:
            await run_ok(core, p, "product")
            cards.approve(p, "product")
            SIMULATE.write_text(simulate)
            job = await finish(core, core.run_card(p, "product"))
            assert job.state == "failed" and job.error["code"] == code
            rec = p.data.cards["product"]
            assert rec.approved == 1 and rec.versions == [1] and state(p, "product") == "approved"
            assert rec.last_error["code"] == code
            # a card with no result goes back to "ready"
            job = await finish(core, core.run_card(p, "script"))
            assert job.state == "failed" and state(p, "script") == "ready"
            assert not list((p.root / "cards" / "script").glob("files/*"))
            # and the module works again afterwards (restarted after a crash)
            SIMULATE.unlink()
            await run_ok(core, p, "script")
        finally:
            await core.shutdown()
    run(go())


def test_model_too_big_for_any_gpu(tmp_path: Path):
    async def go():
        core, p = await make(tmp_path, gpus=(4000,))
        try:
            job = await finish(core, core.run_card(p, "product"))  # dummy_text declares 6000 MB
            assert job.state == "failed" and job.error["code"] == "out_of_vram"
            assert state(p, "product") == "ready"
        finally:
            await core.shutdown()
    run(go())


def test_gpu_manager_evicts_and_serialises(tmp_path: Path):
    async def go():
        core, p = await make(tmp_path, gpus=(24000,))
        try:
            await run_ok(core, p, "product"); cards.approve(p, "product")
            await run_ok(core, p, "script"); cards.approve(p, "script")
            # image (14000) and voice (4000) queued together on one GPU: both finish, one after another
            a, b = core.run_card(p, "images"), core.run_card(p, "voice")
            await asyncio.gather(a.task, b.task)
            assert a.state == b.state == "done"
            dev = core.gpu.devices[0]
            assert set(dev.loaded) == {"dummy_text", "dummy_image", "dummy_tts"} and dev.used_mb == 24000
            cards.approve(p, "images"); cards.approve(p, "voice")
            # video needs 20000: the least recently used modules are unloaded until it fits (tts, 4000, may stay)
            await run_ok(core, p, "video")
            assert list(dev.loaded) == ["dummy_tts", "dummy_video"] and dev.used_mb == 24000
            st = (await core.runner.call(core.runner.running("dummy_image"), "GET", "/v1/status")).json()
            assert st["loaded"] is False
        finally:
            await core.shutdown()
    run(go())


def test_cancel(tmp_path: Path):
    async def go():
        os.environ["ADDMIXER_DUMMY_DELAY"] = "3"
        try:
            core, p = await make(tmp_path)
            try:
                job = core.run_card(p, "product")
                await asyncio.sleep(1.0)
                core.queue.cancel(job.id)
                await job.task
                assert job.state == "cancelled" and state(p, "product") == "ready"
                assert p.data.cards["product"].last_error is None
            finally:
                await core.shutdown()
        finally:
            os.environ["ADDMIXER_DUMMY_DELAY"] = "0.15"
    run(go())


def test_two_modules_per_role_switch_without_restart(tmp_path: Path):
    async def go():
        core, p = await make(tmp_path)
        try:
            assert core.module_for("llm").manifest.id == "dummy_text"
            core.update_settings({"active_modules": {"llm": "nope"}})
            assert core.module_for("llm").manifest.id == "dummy_text"  # unknown choice falls back
            job = await finish(core, core.test_module("dummy_tts"))
            assert job.state == "done" and job.result["files"] == ["voice.wav"]
        finally:
            await core.shutdown()
    run(go())


def _preset_project(core, tmp_path, name="Ad", sound="silent", scenes=("hook", "product", "benefits", "cta")):
    """A project is made from a preset: the preset declares the scenes and the card graph (SPEC 10, 13)."""
    preset = core.presets.save({"name": {"en": f"Test {name}"}, "category": "product_banner", "sound": sound,
                                "scenes": [{"block": b, "layout": "text_bottom"} for b in scenes]})
    return core.create_project(name, str(tmp_path / "projects"), preset_id=preset.id, theme_id="modern_clean")


def test_text_cards_from_sources_to_script(tmp_path):
    """Stage 3 on test modules: sources -> product card (corrected by the user) -> brief -> script."""
    import asyncio
    from addmixer import cards, tasks
    from addmixer.core import Core
    from addmixer.errors import AppError

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            p = _preset_project(core, tmp_path, "Text")
            photo = tmp_path / "photo.png"
            import struct, zlib
            raw = b"".join(b"\x00" + b"\xff\x00\x00" * 8 for _ in range(8))
            chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
            photo.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
                              + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
            img = core.add_source_file(p, "photo.png", [photo.read_bytes()])
            framed = (await core.crop_source(p, img["path"], 0.5, 0, 0.5, 1))["path"]   # the right half of the 8x8 photo
            assert struct.unpack(">II", (p.root / framed).read_bytes()[16:24]) == (4, 8)
            srt = core.add_source_file(p, "napisy.srt", ["1\n00:00:01,000 --> 00:00:02,000\nRama z aluminium\n".encode()])
            assert img["kind"] == "image" and srt["kind"] == "srt" and (p.root / img["path"]).is_file()
            import io, zipfile
            from addmixer import documents
            word = io.BytesIO()
            with zipfile.ZipFile(word, "w") as z:
                z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                           '<w:p><w:r><w:t>Rama z </w:t></w:r><w:r><w:t>aluminium</w:t></w:r></w:p><w:p><w:r><w:t>Waga 12 kg</w:t></w:r></w:p></w:body></w:document>')
            doc = core.add_source_file(p, "opis.docx", [word.getvalue()])
            assert doc["kind"] == "docx" and documents.read_document(p.root / doc["path"], "docx") == "Rama z aluminium\nWaga 12 kg"
            try:
                core.add_source_file(p, "virus.exe", [b"x"])
                raise AssertionError("an unsupported file was accepted")
            except AppError as e:
                assert e.code == "source_unsupported"
            import wave
            clip = tmp_path / "muzyka.wav"
            with wave.open(str(clip), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\x10\x00" * 16000)
            silent = {**core.add_source_file(p, "muzyka.wav", [clip.read_bytes()]), "transcribe": False}   # no speech in it
            cards.submit_input(p, "sources", {"text": "Rower CityRide 7, cena 1999 zł", "entries": [img, srt, silent]})
            cards.approve(p, "sources")

            job = core.run_card(p, "product")
            await job.task
            assert job.state == "done", job.error
            v = p.version("product", 1)
            data, meta = v.items[0].data, v.items[0].meta
            assert set(tasks.product_schema()["required"]) <= set(data) and data["photos"][0]["file"] == img["path"]
            assert [s["kind"] for s in meta["sources_used"]] == ["text", "srt"] and meta["warnings"] == []

            # the user corrects the card: a new version from the same sources, and that one is approved
            fixed = {**data, "name": "CityRide 7", "price": "1999 zł", "features": ["7 biegów", "14 kg"], "category": "sport"}
            cards.edit_current(p, "product", fixed)
            assert p.version("product", 2).origin == "edit" and p.version("product", 2).inputs == v.inputs
            cards.approve(p, "product")

            assert cards.input_defaults(p, "brief")["industry"] == "sport"   # proposed from the product card
            cards.submit_input(p, "brief", {"sizes": ["1080x1920", "1080x1080"], "language": "pl", "industry": "sport"})
            cards.approve(p, "brief")

            shown = core.card_prompt(p, "script")
            # the layers of the prompt; the user's own picture is listed so the scenes are written for it
            assert [x["id"] for x in shown["layers"]] == ["task", "pack", "preset", "model_profile", "materials", "effects"]
            assert "Examples of the way of writing" in next(x["text"] for x in shown["layers"] if x["id"] == "pack")
            # every industry has its whole pack (SPEC 9); the general one has no vocabulary of its own
            from addmixer import prompts
            assert all(all(prompts.pack(x["id"]).get(part) for part in (*(["vocabulary"] if x["id"] != "general" else []), "arguments", "tone", "visual_style", "calls_to_action", "forbidden_promises", "examples"))
                       and prompts.pack(x["id"])["id"] == x["id"] for x in prompts.data_list("industries"))
            assert "- M1: " in shown["prompt"]
            assert "are in pl." in shown["prompt"] and "energetic" in shown["prompt"]   # the language as written in the brief

            job = core.run_card(p, "script")
            await job.task
            assert job.state == "done", job.error
            scenes = p.version("script", 1).items[0].data["scenes"]
            assert [s["id"] for s in scenes] == ["1", "2", "3", "4"]      # numbered by the program
            job = core.run_card(p, "script", {"seed": 5}, item_id="2")
            await job.task
            assert job.state == "done", job.error
            again = p.version("script", 2).items[0].data["scenes"]
            assert [s["id"] for s in again] == ["1", "2", "3", "4"] and again[0] == scenes[0] and again[3] == scenes[3]
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_llm_answer_is_checked_and_asked_again():
    """An answer that does not match the schema is sent back with the reason and asked for again (SPEC 4.2)."""
    import asyncio
    from addmixer import tasks
    from addmixer.errors import AppError

    answers = [{"scenes": "wrong"}, {"voiceover": 5}, {"voiceover": "7 biegów", "on_screen_text": "a", "image_description": "b"}]
    asked = []

    async def role(name, params, files=None, function=None):
        asked.append(params["instruction"])
        return {"data": answers[len(asked) - 1], "meta": {}}

    ctx = tasks.TaskContext(None, None, {}, {}, None, role, lambda r: True, lambda p, m: None, lambda r: {})
    data, meta = asyncio.run(tasks.llm_json(ctx, "Write", tasks.SCENE))
    assert data["voiceover"] == "7 biegów" and meta["attempts"] == 3 and "REJECTED" in asked[1]
    asked.clear()
    answers[:] = [{"x": 1}] * 3
    try:
        asyncio.run(tasks.llm_json(ctx, "Write", tasks.SCENE))
        raise AssertionError("a wrong answer was accepted")
    except AppError as e:
        assert e.code == "invalid_response" and len(asked) == 3


def _approved_script(core, tmp_path, sound="silent"):
    from addmixer import cards
    p = _preset_project(core, tmp_path, "Static", sound)
    cards.submit_input(p, "sources", {"text": "Rower CityRide, cena 1999 zł", "entries": []})
    cards.approve(p, "sources")
    return p


def test_scene_images_one_per_scene_and_size(tmp_path):
    """Scene images: generated separately for every size, fitted to the exact size, one element can be redone."""
    import asyncio
    from addmixer import cards, tasks
    from addmixer.core import Core

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            p = _approved_script(core, tmp_path)
            for card, data in (("product", None), ("brief", {"sizes": ["1080x1920", "728x90"], "language": "pl", "industry": "sport"}),
                               ("script", None), ("materials", None)):
                if data is None:
                    job = core.run_card(p, card); await job.task
                    assert job.state == "done", job.error
                else:
                    cards.submit_input(p, card, data)
                cards.approve(p, card)
            plan = core.card_prompt(p, "images")["items"]
            assert len(plan) == 8 and plan[0]["id"] == "1@1080x1920" and (plan[0]["gen_width"], plan[0]["gen_height"]) == (1024, 1792) and (plan[1]["gen_width"], plan[1]["gen_height"]) == (1792, 512)
            job = core.run_card(p, "images", {"prompts": {"1@728x90": "a red bicycle, wide shot"}}); await job.task
            assert job.state == "done", job.error
            v = p.version("images", 1)
            assert [it.id for it in v.items][:2] == ["1@1080x1920", "1@728x90"] and len(v.items) == 8
            for it in v.items[:2]:
                w, h = await tasks.image_size(p.root / it.files[0].path)
                assert f"{w}x{h}" == it.data["size"]                       # exactly the ad size
            assert v.items[1].data["prompt"] == "a red bicycle, wide shot" and v.items[1].meta["fitted"] == "reduced and cut"
            # smaller than the ad: enlarged by the Upscale role, then cut to the exact size
            assert v.items[0].meta["fitted"] == "enlarged and cut" and v.items[0].meta["upscaled_by"] == "dummy_upscale"
            assert len(list((p.root / "cards/images/files").iterdir())) == 8   # no leftovers of the generated sizes
            job = core.run_card(p, "images", {"seed": 9}, item_id="2@1080x1920"); await job.task
            assert job.state == "done", job.error
            v2 = p.version("images", 2)
            assert v2.items[0].files == v.items[0].files and v2.items[2].files != v.items[2].files
            assert v2.params["prompts"] == {"1@728x90": "a red bicycle, wide shot"}  # the user's prompt is kept
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_editor_document_and_export(tmp_path):
    """Editor: a document per scene with a place per size; export keeps exact sizes in PNG, JPG and WebP."""
    import asyncio, struct, zlib
    from addmixer import cards, scene, tasks
    from addmixer.core import Core
    from addmixer.errors import AppError

    def png(w, h):
        raw = b"".join(b"\x00" + b"\x20\x80\xff\x80" * w for _ in range(h))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            p = _approved_script(core, tmp_path)
            for card, data in (("product", None), ("brief", {"sizes": ["1080x1080", "728x90"], "language": "pl", "industry": "sport"}),
                               ("script", None), ("materials", None), ("images", None)):
                if data is None:
                    job = core.run_card(p, card); await job.task
                    assert job.state == "done", job.error
                else:
                    cards.submit_input(p, card, data)
                cards.approve(p, card)
            inputs = cards.require_runnable(p, "editor")
            draft = scene.get_draft(p, "editor", inputs)
            doc = draft["doc"]
            assert doc["sizes"] == ["1080x1080", "728x90"] and len(doc["pages"]) == 4 and not draft["outdated"]
            bg, text = doc["pages"][0]["layers"]
            assert set(bg["srcBySize"]) == set(doc["sizes"]) and (p.root / bg["srcBySize"]["728x90"]).is_file()
            assert text["box"]["728x90"]["x"] > 728 * 0.4 and text["box"]["1080x1080"]["y"] > 540   # laid out per size
            text["text"] = "Moje hasło"
            scene.put_draft(p, "editor", doc)
            assert scene.get_draft(p, "editor", inputs)["doc"]["pages"][0]["layers"][1]["text"] == "Moje hasło"  # kept
            scene.snapshot(p, "editor", inputs)
            cards.approve(p, "editor")

            einputs = cards.require_runnable(p, "final")
            scene.start_export(p, "final")
            try:
                scene.add_frame(p, "final", "1", "1080x1080", png(100, 100))
                raise AssertionError("a frame of the wrong size was accepted")
            except AppError as e:
                assert e.code == "export_frame_invalid"
            scene.add_frame(p, "final", "1", "728x90", png(728, 90))
            scene.add_frame(p, "final", "2", "728x90", png(728, 90))
            v = await scene.commit_export(p, "final", einputs, ["png", "jpg", "webp"], 90, tasks._ffmpeg)
            assert [it.id for it in v.items] == ["1@728x90", "2@728x90"] and [f.name.rsplit(".", 1)[1] for f in v.items[0].files] == ["png", "jpg", "webp"]
            for f in v.items[0].files:
                assert await tasks.image_size(p.root / f.path) == (728, 90)

            # a new script makes the editor's working copy out of date; nothing is rebuilt on its own
            job = core.run_card(p, "script"); await job.task
            cards.approve(p, "script")
            assert cards.compute_states(p)["editor"]["state"] == "stale"
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_brand_kit_and_lora_library(tmp_path):
    """Brand kit: its logo, colours and font reach the editor's first layout and its tone the script prompt.
    LoRA: only for the model family it was made for."""
    import asyncio
    from addmixer import cards, scene
    from addmixer.core import Core
    from addmixer.errors import AppError

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            kit = core.library.save_kit(None, {"name": "Vento", "colors": ["#cc0000", "#101010"], "fonts": ["DejaVu Serif"], "tone": "calm"})   # the tone is chosen from a list
            kit = core.library.set_logo(kit["id"], "logo.png", b"\x89PNG fake")
            assert core.library.kits()[0]["logo"] == "logo.png"
            weights = tmp_path / "style.safetensors"; weights.write_bytes(b"x")
            good = core.library.save_lora(None, {"path": str(weights), "family": "dummy", "trigger_words": "vntstyle", "strength": 0.8})
            bad = core.library.save_lora(None, {"path": str(weights), "family": "other-model", "name": "Other"})

            p = _approved_script(core, tmp_path)
            job = core.run_card(p, "product"); await job.task; cards.approve(p, "product")
            cards.submit_input(p, "brief", {"sizes": ["1080x1080"], "language": "pl", "industry": "sport", "brand": kit["id"]})
            cards.approve(p, "brief")
            assert "Brand tone: calm and reassuring" in core.card_prompt(p, "script")["prompt"]
            job = core.run_card(p, "script"); await job.task; cards.approve(p, "script")
            job = core.run_card(p, "materials"); await job.task; cards.approve(p, "materials")

            job = core.run_card(p, "images", {"loras": [{"id": bad["id"]}]}); await job.task
            assert job.state == "failed" and job.error["code"] == "lora_incompatible"
            job = core.run_card(p, "images", {"loras": [{"id": good["id"]}]}); await job.task
            assert job.state == "done", job.error
            meta = p.version("images", 1).items[0].meta
            assert meta["params"]["loras"] == [{"path": str(weights), "strength": 0.8}] and meta["params"]["prompt"].startswith("vntstyle, ")
            cards.approve(p, "images")

            doc = scene.get_draft(p, "editor", cards.require_runnable(p, "editor"), core.brand_for(p))["doc"]
            layers = {l["id"]: l for l in doc["pages"][0]["layers"]}
            assert layers["logo"]["watermark"] and (p.root / layers["logo"]["src"]).is_file()      # copied into the project
            assert layers["text"]["style"]["fontFamily"] == "DejaVu Serif" and layers["text"]["style"]["mark"]["color"] == "#cc0000"
            core.library.delete_lora(bad["id"])
            assert weights.is_file() and len(core.library.loras()) == 1   # the user's file is never deleted
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_presets_blocks_validation_export_import(tmp_path):
    """Presets: built from blocks, refused with a reason when the card graph is wrong, moved between
    installations as one file, and an ad made from a preset follows its scenes, layouts and theme."""
    import asyncio
    from addmixer import cards, presets, scene
    from addmixer.core import Core
    from addmixer.errors import AppError

    async def go():
        core, other = Core(home=tmp_path / "home"), Core(home=tmp_path / "second")
        try:
            lib = presets.blocks()
            assert len(lib["scene"]) == 8 and all(lib[k] for k in presets.KINDS)
            assert len(presets.categories()) == 15

            mine = core.presets.save({"name": {"en": "My banner", "pl": "Mój baner"}, "category": "promotion",
                                      "scenes": [{"block": "hook", "layout": "text_top"}, {"block": "price", "layout": "text_center", "recipe": "Say the price loudly."}]})
            assert mine.id.startswith("user_")
            # kinds of scene are part of the preset; effects are not (they are chosen in the editing card)
            assert len(presets.scene_kinds()) == 9 and len(presets.effects()) >= 20
            cat = core.presets.add_category("Moje kampanie")
            fx = core.presets.add_effect("Mój dym", "dym.webm", b"x")
            typed = core.presets.save({"name": {"en": "Kinds"}, "category": cat["id"],
                                       "scenes": [{"block": "hook", "kind": "photo_zoom"}, {"block": "product", "kind": "video"},
                                                  {"block": "cta", "kind": "plain_card"}]})
            resolved = presets.resolve(typed)
            assert [x["kind"]["id"] for x in resolved["scenes"]] == ["photo_zoom", "video", "plain_card"]
            assert all("effect" not in x for x in resolved["scenes"]) and fx["id"] in [e["id"] for e in presets.effects(core.home)]
            from addmixer import prompts
            text = prompts.structure_layer({"scenes": resolved["scenes"]})
            assert "Kind of scene: Video." in text and "Leave the image description empty" in text
            try:
                core.presets.save({"name": {"en": "X"}, "category": "promotion", "scenes": [{"block": "hook", "kind": "hologram"}]})
                raise AssertionError("a preset with an unknown kind of scene was saved")
            except AppError as e:
                assert e.params["problems"][0]["block"] == "hologram"
            core.presets.delete(typed.id)
            assert [c.id for c in mine.cards] == ["sources", "product", "brief", "script", "materials", "images", "editor", "final"]
            assert [c["id"] for c in presets.cards_for("voice_music")][4:9] == ["voice", "subtitles", "materials", "images", "music"]
            assert "music" in [c["id"] for c in presets.cards_for("music_only")] and "voice" not in [c["id"] for c in presets.cards_for("music_only")]
            # a preset of text cards only has no picture to choose or to make
            only_text = [c["id"] for c in presets.cards_for("silent", [{"kind": "plain_card"}, {"kind": "plain_card"}])]
            assert only_text == ["sources", "product", "brief", "script", "editor", "final"]
            # the starting presets: 15 categories with 12 each, all valid
            shipped = [x for x in core.presets.list() if x.builtin]
            by_category = {c["id"]: [x for x in shipped if x.category == c["id"]] for c in presets.categories()}
            assert all(len(v) == 12 for v in by_category.values()) and len(shipped) == 180
            assert all(presets.validate(x) == [] for x in shipped)
            look = presets.resolve_theme("modern_clean")
            assert all(len(scene.sample_document(presets.resolve(x), "1080x1920", look, x.category)["pages"]) == len(x.scenes) for x in shipped)
            every = read_json(FIXTURES / "test_default.json")   # a preset with a voice-over, music and a video scene has every card
            assert [c["id"] for c in presets.cards_for(every["sound"], every["scenes"], "video")] == ["sources", "product", "brief", "script", "voice", "subtitles", "materials", "images", "videos", "music", "editor", "preview", "final"]

            bad = mine.model_dump(exclude={"builtin"})
            bad["id"] = ""
            bad["cards"] = [dict(c) for c in bad["cards"]]
            bad["cards"][1]["requires"] = ["script"]          # the product card would need the later script
            try:
                core.presets.save(bad)
                raise AssertionError("a preset with a wrong card graph was saved")
            except AppError as e:
                assert e.code == "preset_invalid" and e.params["problems"][0]["code"] == "flow_requires_later_card"
            try:
                core.presets.save({"name": {"en": "X"}, "category": "promotion", "scenes": [{"block": "no_such_block"}]})
                raise AssertionError("a preset with an unknown block was saved")
            except AppError as e:
                assert e.params["problems"][0] == {"code": "preset_unknown_block", "kind": "scene", "block": "no_such_block"}

            packed = core.presets.export(mine.id)
            got = other.presets.import_file(packed)                # the second installation
            assert got.name["pl"] == "Mój baner"
            sample = scene.sample_document(presets.resolve(got), "1080x1350")
            assert len(sample["pages"]) == 2 and sample["pages"][1]["layers"][-1]["text"] == scene.SAMPLE_TEXT["price"]
            copy = other.presets.duplicate(got.id)
            assert copy.id != got.id and copy.scenes == got.scenes
            v = presets.view(got, lambda role: role != "image")
            assert v["missing_roles"] == ["image"] and "llm" in v["requires"]   # greyed out: needs the image module

            try:
                other.create_project("No theme", str(tmp_path / "projects"), preset_id=got.id)
                raise AssertionError("a project was made without a theme")
            except AppError as e:
                assert e.code == "theme_required"
            # the theme library: 8 visual categories, a theme in each to start with, and the user's own
            all_themes = presets.themes(other.home)
            assert len(all_themes) == 90 and len(presets.theme_categories()) == 18
            assert all(any(t["category"] == c["id"] for t in all_themes) for c in presets.theme_categories())
            for t in all_themes:   # every theme draws its strip of scenes, with every name filled in
                strip = scene.theme_sample(presets.resolve_theme(t["id"]))
                assert len(strip["pages"]) == 5 and all(pg["layers"] for pg in strip["pages"]) and not re.search(r"\{\w+\}", json.dumps(strip))
            # a theme gives every scene its own look: the price is bigger than the hook, a card without a picture has no shade
            strip = [{l["id"]: l for l in pg["layers"]} for pg in scene.theme_sample(presets.resolve_theme("modern_clean"))["pages"]]
            assert strip[3]["text"]["box"]["1080x1920"]["fontSize"] > strip[0]["text"]["box"]["1080x1920"]["fontSize"]
            assert "shade" not in strip[2]["text"]["style"] and "background" not in strip[2] and all("scrim" not in pg for pg in strip)
            # the picture is shaded only behind the text, towards the edge the text stands at
            assert strip[0]["text"]["style"]["shade"]["side"] == "bottom" and strip[1]["text"]["style"]["shade"]["side"] == "top"
            assert strip[4]["text"]["style"].get("shade") is None
            assert strip[4]["text"]["style"]["plate"]["fill"] == "#4f7cff" and "plate" not in strip[0]["text"]["style"]
            assert strip[2]["text"]["style"]["sub"] is None and strip[0]["text"]["style"]["sub"]["fontFamily"] == "Inter Variable"
            # a brand kit puts its colours and typeface in the theme's place
            kit = scene._document([{"id": "1", "on_screen_text": "A"}], {}, scene._sizes(["1080x1920"]),
                                  {"colors": ["#ffee00", "#101010"], "fonts": ["Brand Sans"]}, None, presets.resolve_theme("modern_clean"))
            kit_text = kit["pages"][0]["layers"][0]["style"]
            assert kit_text["fontFamily"] == "Brand Sans" and kit_text["mark"]["color"] == "#ffee00" and "#101010" in kit["pages"][0]["background"]
            # a kit without colours of its own leaves the theme's colours as they are
            bare = scene._document([{"id": "1", "on_screen_text": "A"}], {}, scene._sizes(["1080x1920"]), {"colors": []}, None,
                                   presets.resolve_theme("modern_clean"))
            assert bare["pages"][0]["layers"][0]["style"]["mark"]["color"] == "#4f7cff" and "#0e0f12" in bare["pages"][0]["background"]
            mine_theme = presets.save_theme(other.home, {**all_themes[0], "name": {"pl": "Mój motyw"}, "category": "neon",
                                                         "colors": {**all_themes[0]["colors"], "accent": "#00ffcc"}})
            assert mine_theme["id"].startswith("user_") and len(presets.themes(other.home)) == 91   # a starting theme is never overwritten
            again = presets.save_theme(other.home, {**mine_theme, "name": {"pl": "Mój motyw 2"}})
            assert again["id"] == mine_theme["id"] and len(presets.themes(other.home)) == 91
            copy = presets.save_theme(other.home, {**all_themes[1], "name": {"pl": "Kopia"}})
            presets.delete_theme(other.home, copy["id"])
            own_look = other.create_project("Own look", str(tmp_path / "projects"), preset_id=got.id, theme_id=mine_theme["id"])
            assert own_look.data.settings["theme"]["colors"]["accent"] == "#00ffcc"
            # the look is chosen separately: the same preset with two themes gives two different looks
            plain = other.create_project("Plain look", str(tmp_path / "projects"), preset_id=got.id, theme_id="muted_paper")
            assert plain.data.settings["theme"]["id"] == "muted_paper" and "theme" not in plain.data.settings["preset"]
            assert plain.data.settings["theme"]["colors"]["ink"] == "#2b2622"
            p = other.create_project("From preset", str(tmp_path / "projects"), preset_id=got.id, theme_id="muted_paper")
            cards.submit_input(p, "sources", {"text": "Rower CityRide", "entries": []}); cards.approve(p, "sources")
            job = other.run_card(p, "product"); await job.task; cards.approve(p, "product")
            cards.submit_input(p, "brief", {"sizes": ["1080x1920", "728x90"], "language": "pl", "industry": "sport"}); cards.approve(p, "brief")
            prompt = other.card_prompt(p, "script")["prompt"]
            assert "Write exactly 2 scenes" in prompt and "Say the price loudly." in prompt
            job = other.run_card(p, "script"); await job.task; assert job.state == "done", job.error; cards.approve(p, "script")
            job = other.run_card(p, "materials"); await job.task; cards.approve(p, "materials")
            job = other.run_card(p, "images"); await job.task; cards.approve(p, "images")
            doc = scene.get_draft(p, "editor", cards.require_runnable(p, "editor"))["doc"]
            first = {l["id"]: l for l in doc["pages"][0]["layers"]}
            assert first["text"]["box"]["1080x1920"]["y"] < 400 and first["text"]["style"]["plate"]["full"]   # text at the top, on a plate
            assert first["text"]["style"]["fontFamily"] == "Fraunces Variable" and first["text"]["style"]["fontWeight"] == 600
            assert doc["pages"][1]["layers"][-1]["box"]["1080x1920"]["y"] > 500               # second scene: centred
        finally:
            await core.shutdown(); await other.shutdown()
    asyncio.run(go())


def test_voice_from_a_description(tmp_path):
    """A speech model that makes voices from a description: the script names one voice for the ad and a tone for
    every scene; the first recording is made from the description, the others take it as their sample."""
    import asyncio
    from addmixer import cards
    from addmixer.core import Core

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            core.update_settings({"active_modules": {"tts": "dummy_tts_voices"}})
            p = _preset_project(core, tmp_path, "Voices", "voice_music")
            cards.submit_input(p, "sources", {"text": "Rower CityRide", "entries": []}); cards.approve(p, "sources")
            job = core.run_card(p, "product"); await job.task; cards.approve(p, "product")
            cards.submit_input(p, "brief", {"sizes": ["1080x1920"], "language": "pl", "industry": "sport"}); cards.approve(p, "brief")
            assert "makes the voice from a description" in core.card_prompt(p, "script")["prompt"]
            job = core.run_card(p, "script"); await job.task; assert job.state == "done", job.error
            written = p.version("script", 1).items[0].data
            assert written["voice"] and all(sc["voice_style"] for sc in written["scenes"])
            job = core.run_card(p, "script", item_id="2"); await job.task     # one scene again: the voice of the ad stays
            assert p.version("script", 2).items[0].data["voice"] == written["voice"]
            cards.approve(p, "script")
            job = core.run_card(p, "voice"); await job.task; assert job.state == "done", job.error
            sent = [it.meta["params"] for it in p.version("voice", 1).items]
            assert sent[0]["voice_description"] == written["voice"] and all("voice_description" not in x for x in sent[1:])
            assert all(x["style"] for x in sent) and p.version("voice", 1).items[0].meta["voice"] == written["voice"]
            job = core.run_card(p, "voice", item_id="1"); await job.task      # the first scene again: it follows the others
            assert "voice_description" not in p.version("voice", 2).items[0].meta["params"]
            # the voice that came out can be kept in the library and used again as a sample
            kept = core.keep_voice(p, "voice", "Głos z reklamy")
            assert kept["name"] == "Głos z reklamy" and Path(kept["sample"]).is_file() and kept["transcript"]
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_voice_subtitles_music(tmp_path):
    """Stage 6 on test modules: a recording per scene with word times, lines per size, one scene recorded
    again without touching the others, hand corrections kept, music for the known length, the sound mix."""
    import asyncio
    from addmixer import cards, subtitles as sub, tasks
    from addmixer.core import Core

    words = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, w in enumerate("Rower miejski do pracy i na uczelnię jest gotowy".split())]
    tall, wide = sub.break_lines(words, sub.chars_per_line("1080x1920")), sub.break_lines(words, sub.chars_per_line("1920x1080"))
    assert len(tall) > len(wide) and all(len(x["text"]) <= 22 for x in tall)
    assert not any(x["text"].split()[-1] in ("do", "i", "na") for x in tall[:-1])      # no cut inside an expression
    assert tall[0]["start"] == 0.0 and "00:00:00,000 --> " in sub.to_srt(tall)

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            p = _preset_project(core, tmp_path, "Audio", "voice_music")
            assert [c.id for c in p.data.flow.cards] == ["sources", "product", "brief", "script", "voice", "subtitles", "materials", "images", "music", "editor", "final"]
            cards.submit_input(p, "sources", {"text": "Rower CityRide", "entries": []}); cards.approve(p, "sources")
            job = core.run_card(p, "product"); await job.task; cards.approve(p, "product")
            cards.submit_input(p, "brief", {"sizes": ["1080x1920", "1920x1080"], "language": "pl", "industry": "sport"}); cards.approve(p, "brief")
            job = core.run_card(p, "script"); await job.task; cards.approve(p, "script")

            # the script of a project with a voice-over also has the text the speech model reads
            prompt = core.card_prompt(p, "script")
            assert prompt["layers"][-1]["id"] == "voice_profile" and "ce pe ka" in prompt["prompt"]
            scene1 = p.version("script", 1).items[0].data["scenes"][0]
            assert scene1["voiceover_spoken"] and scene1["voiceover"]
            assert tasks.spoken_check([{"voiceover_spoken": "tylko 14 złotych"}]) and not tasks.spoken_check([{"voiceover_spoken": "czternaście złotych"}])
            spoken = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, w in enumerate("Pasta za czternaście dziewięćdziesiąt dziewięć w ce pe ka".split())]
            shown = sub.shown_words("Pasta za 14.99 w CPK", spoken)
            assert [w["word"] for w in shown] == ["Pasta", "za", "14.99", "w", "CPK"]
            near = lambda x, y: abs(x - y) < 0.002   # noqa: E731
            assert near(shown[2]["start"], spoken[2]["start"]) and near(shown[2]["end"], spoken[4]["end"])   # "14.99" = its three spoken words
            assert near(shown[4]["start"], spoken[6]["start"]) and near(shown[4]["end"], spoken[8]["end"])   # "CPK" = "ce pe ka"

            job = core.run_card(p, "voice"); await job.task
            assert job.state == "done", job.error
            v1 = p.version("voice", 1)
            assert len(v1.items) == 4 and v1.items[0].data["duration"] > 0 and len(v1.items[0].data["words"]) >= 2
            cards.approve(p, "voice")
            job = core.run_card(p, "subtitles"); await job.task
            assert job.state == "done", job.error
            s1 = p.version("subtitles", 1)
            assert set(s1.items[0].data["lines"]) == {"1080x1920", "1920x1080"}
            fixed = {**s1.items[1].data, "text": "Poprawione ręcznie"}
            cards.edit_current(p, "subtitles", fixed, item_id="2")          # a hand correction of scene 2

            # one sentence again: only that scene changes, in the voice-over and in the subtitles
            job = core.run_card(p, "voice", {"texts": {"3": "Nowe zdanie dla sceny trzeciej."}}, item_id="3"); await job.task
            assert job.state == "done", job.error
            v2 = p.version("voice", 2)
            assert [a.files == b.files for a, b in zip(v1.items, v2.items)] == [True, True, False, True]
            # the changed text is what the model reads; the text shown on screen stays the script's
            assert v2.items[2].data["spoken"] == "Nowe zdanie dla sceny trzeciej." and v2.items[2].data["text"] == v1.items[2].data["text"]
            cards.approve(p, "voice")
            assert cards.compute_states(p)["subtitles"]["state"] == "stale"
            job = core.run_card(p, "subtitles"); await job.task
            s3 = p.version("subtitles", 3)
            assert s3.items[0].data["lines"] == s1.items[0].data["lines"]            # untouched scene: same subtitles
            assert s3.items[1].data["text"] == "Poprawione ręcznie" and s3.items[1].meta.get("edited")   # correction kept
            assert s3.items[2].data["audio"] != s1.items[2].data["audio"] and s3.items[2].data["text"] == s1.items[2].data["text"]
            cards.approve(p, "subtitles")

            job = core.run_card(p, "music"); await job.task
            assert job.state == "done", job.error
            total = sum(it.data["duration"] for it in v2.items)
            assert abs(p.version("music", 1).items[0].data["duration"] - (total + 1.5)) < 0.3   # made for the known length
            cards.approve(p, "music")
            from addmixer import audio
            clips = [(p.root / it.files[0].path, it.data["duration"]) for it in v2.items]
            out = await audio.mix(clips, p.root / p.version("music", 1).items[0].files[0].path, tmp_path / "mix.wav", tasks._ffmpeg)
            assert out["music"] and out["starts"][0] == 0 and len(out["starts"]) == 4
            assert abs(await tasks.audio_seconds(tmp_path / "mix.wav") - (total + 3 * 0.25 + 0.5)) < 0.2

            srt = tmp_path / "ready.srt"; srt.write_text("1\n00:00:00,500 --> 00:00:02,000\nGotowy napis\n", encoding="utf-8")
            ctx = core._task_context(p, p.data.flow.card("subtitles"), cards.require_runnable(p, "subtitles"), {}, None)
            ready = tasks.subtitles_from_srt(ctx, srt)[0].data
            assert ready["lines"]["1080x1920"] == ready["lines"]["1920x1080"] == [{"start": 0.5, "end": 2.0, "text": "Gotowy napis"}]
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_scene_materials_are_the_users_choice(tmp_path):
    """Stage 6A: with the user's own pictures nothing is generated blindly. The model proposes materials for
    every scene, the user decides, and the images card does exactly what was chosen."""
    import asyncio, struct, zlib
    from addmixer import cards, scene, tasks
    from addmixer.core import Core

    def png(w, h, rgb):
        raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
        return (bytes([0x89]) + b"PNG\r\n" + bytes([0x1a]) + b"\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            preset = core.presets.save({"name": {"en": "Kinds"}, "category": "product_banner", "scenes": [
                {"block": "hook", "kind": "photo_zoom"}, {"block": "product", "kind": "photo_camera"},
                {"block": "price", "kind": "plain_card"}, {"block": "cta", "kind": "product_photo"}]})
            p = core.create_project("Own", str(tmp_path / "projects"), preset_id=preset.id, theme_id="modern_clean")
            a = core.add_source_file(p, "front.png", [png(600, 600, (200, 30, 30))])
            b = core.add_source_file(p, "side.png", [png(1200, 1200, (30, 30, 200))])
            cards.submit_input(p, "sources", {"text": "Rower CityRide", "entries": [a, b]}); cards.approve(p, "sources")
            job = core.run_card(p, "product"); await job.task; cards.approve(p, "product")
            cards.submit_input(p, "brief", {"sizes": ["1080x1080"], "language": "pl", "industry": "sport"}); cards.approve(p, "brief")
            job = core.run_card(p, "script"); await job.task; cards.approve(p, "script")

            job = core.run_card(p, "materials"); await job.task
            assert job.state == "done", job.error
            m = p.version("materials", 1).items[0].data
            assert [x["file"] for x in m["materials"]] == [a["path"], b["path"]]
            assert [x["kind"] for x in m["scenes"]] == ["photo_zoom", "photo_camera", "plain_card", "product_photo"]
            assert m["scenes"][2]["mode"] == "none" and m["scenes"][3]["mode"] == "own" and m["scenes"][0]["candidates"]
            # the user's decision: scene 1 their second picture as it is, scene 2 a generated picture
            # that keeps the product from a reference, scene 4 stays their own photo
            m["scenes"][0].update(mode="own", file=b["path"])
            m["scenes"][1].update(mode="reference", file=a["path"])
            cards.edit_current(p, "materials", m); cards.approve(p, "materials")

            job = core.run_card(p, "images"); await job.task
            assert job.state == "done", job.error
            items = {it.id: it for it in p.version("images", 1).items}
            assert sorted(items) == ["1@1080x1080", "2@1080x1080", "4@1080x1080"]        # the text card has no picture
            assert items["1@1080x1080"].meta["mode"] == "own" and "module" not in items["1@1080x1080"].meta   # nothing generated
            assert items["1@1080x1080"].meta["material"] == b["path"] and items["1@1080x1080"].meta["original"] == "1200x1200"
            assert items["2@1080x1080"].meta["mode"] == "reference" and items["2@1080x1080"].meta["module"] == "dummy_image"
            # a picture made from a reference gets the scenery written for it in the materials card, not the script's
            assert m["scenes"][1]["scenery"] and items["2@1080x1080"].data["prompt"] == m["scenes"][1]["scenery"]
            assert items["4@1080x1080"].meta["mode"] == "own" and m["scenes"][2]["scenery"] == ""
            assert items["4@1080x1080"].meta["upscaled_by"] == "dummy_upscale"     # a 600 px photo enlarged for the ad
            for it in items.values():
                assert await tasks.image_size(p.root / it.data["chosen"]) == (1080, 1080)
            assert (p.root / a["path"]).is_file() and (p.root / b["path"]).is_file()      # the user's files are untouched

            # another candidate for one element; the user then goes back to the first one
            first = items["2@1080x1080"].data["chosen"]
            job = core.run_card(p, "images", {"seed": 3}, item_id="2@1080x1080"); await job.task
            again = p.version("images", 2).item("2@1080x1080")
            assert len(again.files) == 2 and again.data["chosen"] != first and again.files[1].path == first
            cards.edit_current(p, "images", {**again.data, "chosen": first}, item_id="2@1080x1080"); cards.approve(p, "images")
            doc = scene.get_draft(p, "editor", cards.require_runnable(p, "editor"))["doc"]
            assert doc["pages"][1]["layers"][0]["srcBySize"]["1080x1080"] == first
            assert [l["id"] for l in doc["pages"][2]["layers"]] == ["text"]            # text card: text on the page background
            # photos of the product without a background are never shown as they are: only as a reference
            q = core.create_project("Cut out", str(tmp_path / "projects"), preset_id=preset.id, theme_id="modern_clean")
            c = {**core.add_source_file(q, "cut.png", [png(600, 600, (255, 255, 255))]), "cutout": True}
            cards.submit_input(q, "sources", {"text": "Rower CityRide", "entries": [c]}); cards.approve(q, "sources")
            job = core.run_card(q, "product"); await job.task; cards.approve(q, "product")
            cards.submit_input(q, "brief", {"sizes": ["1080x1080"], "language": "pl", "industry": "sport"}); cards.approve(q, "brief")
            assert "The product alone, without a background" in core.card_prompt(q, "script")["prompt"]   # the script writes its scene
            job = core.run_card(q, "script"); await job.task; cards.approve(q, "script")
            job = core.run_card(q, "materials"); await job.task
            cut = q.version("materials", 1).items[0].data
            assert cut["materials"][0]["cutout"] and [x["mode"] for x in cut["scenes"]] == ["reference", "reference", "none", "reference"]
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_video_ad_from_script_to_exported_video(tmp_path):
    """Stage 7 on test modules: a clip only for the scene whose kind needs the video model, the timeline from the
    voice-over, and the render: frames + clip + mixed sound -> MP4, WebM, GIF and the subtitles as SRT."""
    import asyncio, struct, zlib
    from addmixer import cards, presets, scene, tasks, timeline
    from addmixer.core import Core

    def frame(w, h):
        raw = b"".join(b"\x00" + b"\x00\x00\x00\x00" * w for _ in range(h))      # fully transparent
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
        return (bytes([0x89]) + b"PNG\r\n" + bytes([0x1a]) + b"\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            preset = core.presets.save({"name": {"en": "Video"}, "category": "voiceover_video", "ad_type": "video",
                                        "sound": "voice_music", "scenes": [{"block": "hook", "kind": "photo_zoom"},
                                                                          {"block": "product", "kind": "video"}]})
            assert [c.id for c in preset.cards] == ["sources", "product", "brief", "script", "voice", "subtitles", "materials",
                                                    "images", "videos", "music", "editor", "preview", "final"]
            still = core.presets.save({"name": {"en": "Still"}, "category": "product_banner",
                                       "scenes": [{"block": "hook", "kind": "photo_zoom"}]})
            assert "videos" not in [c.id for c in still.cards] and "preview" not in [c.id for c in still.cards]   # no video model needed

            p = core.create_project("Video", str(tmp_path / "projects"), preset_id=preset.id, theme_id="modern_clean")
            cards.submit_input(p, "sources", {"text": "Rower CityRide", "entries": []}); cards.approve(p, "sources")
            for card, data in (("product", None), ("brief", {"sizes": ["1080x1920", "1080x1080"], "language": "pl", "industry": "sport"}),
                               ("script", None), ("voice", None), ("subtitles", None), ("materials", None), ("images", None),
                               ("videos", None), ("music", None)):
                if data is None:
                    job = core.run_card(p, card); await job.task
                    assert job.state == "done", (card, job.error)
                else:
                    cards.submit_input(p, card, data)
                cards.approve(p, card)
            clips = p.version("videos", 1).items
            voice = {it.id: it.data["duration"] for it in p.version("voice", 1).items}
            assert [it.id for it in clips] == ["2@1080x1920", "2@1080x1080"]            # only the scene of the kind "video"
            assert clips[0].data["duration"] == round(voice["2"], 2)                       # as long as its voice-over

            # the effect of a scene is proposed in the script; the editing card starts with that proposal
            pages = scene.get_draft(p, "editor", cards.require_runnable(p, "editor"))["doc"]["pages"]
            written = p.version("script", 1).items[0].data["scenes"]
            assert all(sc["effect"] == "none" or sc["effect"] in [e["id"] for e in presets.effects()] for sc in written)
            assert [pg["effect"] for pg in pages] == [None if sc["effect"] == "none" else sc["effect"] for sc in written]
            assert "effects" in [x["id"] for x in core.card_prompt(p, "script")["layers"]]
            doc = scene._document([{**written[0], "effect": "snow", "effect_why": "winter"}, {**written[1], "effect": "hologram"}],
                                  {}, scene._sizes(["1080x1920"]), None, p.data.settings["preset"], p.data.settings["theme"])
            assert [(pg["effect"], pg["effectWhy"]) for pg in doc["pages"]] == [("snow", "winter"), (None, "")]   # unknown effect: none
            scene.snapshot(p, "editor", cards.require_runnable(p, "editor")); cards.approve(p, "editor")
            tl = timeline.build(p, 1)
            assert [s["id"] for s in tl["scenes"]] == ["1", "2"] and tl["scenes"][1]["start"] == tl["scenes"][0]["duration"]
            assert abs(tl["duration"] - (voice["1"] + voice["2"] + 2 * timeline.GAP)) < 0.01
            assert tl["scenes"][0]["clips"] == {} and set(tl["scenes"][1]["clips"]) == {"1080x1920", "1080x1080"}
            first = tl["subtitles"]["1080x1920"]
            assert first and first[-1]["start"] >= tl["scenes"][1]["start"] and first[0]["words"]   # times on the ad's clock
            assert timeline.frame_state(tl, tl["scenes"][1]["start"] + 0.01)["scene"] == "2"
            # the user's own recording on a scene (loaded in the editing card) is that scene's clip in every size
            own = scene.add_asset(p, "moje.mp4", b"x")
            doc = p.version("editor", 1).items[0].data
            with_own = timeline.build_from(p, {**doc, "pages": [{**doc["pages"][0], "ownClip": own["path"]}, doc["pages"][1]]}, p.version("editor", 1).inputs)
            assert with_own["scenes"][0]["clips"] == {"1080x1920": own["path"], "1080x1080": own["path"]}
            assert doc["transition"] == "cut" and doc["pages"][1]["motion"] == "model_i2v" and doc["pages"][0]["motion"] == "zoom"

            plan = await timeline.start(p, "preview", 1, "preview", tasks._ffmpeg)
            assert plan["fps"] == 12 and [(s["width"], s["height"]) for s in plan["sizes"]] == [(540, 960), (540, 540)]
            for size in plan["sizes"]:                                # the frames Chromium would draw
                png = frame(size["width"], size["height"])
                for n in range(plan["frames"]):
                    (tmp_path / "x").write_bytes(png) if False else open(f"{size['frames_dir']}/{n + 1:05d}.png", "wb").write(png)
            v = await timeline.commit(p, "preview", cards.require_runnable(p, "preview"), ["mp4", "webm", "gif"], tasks._ffmpeg)
            item = v.items[0]
            kinds = [f.name.rsplit(".", 1)[1] for f in item.files]
            assert kinds == ["mp4", "webm", "gif", "srt"] and item.data["quality"] == "preview"
            assert await tasks.image_size(p.root / item.files[0].path) == (540, 960)
            assert abs(await tasks.audio_seconds(p.root / item.files[0].path) - tl["duration"]) < 0.3     # sound and picture
            assert "-->" in (p.root / item.files[3].path).read_text(encoding="utf-8")
            cards.approve(p, "preview")
            assert cards.compute_states(p)["final"]["state"] == "ready"        # the final render follows the approved preview
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_upscale_in_final_and_as_a_tool(tmp_path):
    """Stage 8 on the test module: the upscale step of the Final card and the separate tool, for a picture and
    a video; a failure of the module ends with its cause and changes nothing."""
    import asyncio, struct, zlib
    from addmixer import cards, scene, tasks
    from addmixer.core import Core
    from addmixer.errors import AppError

    def png(w, h):
        raw = b"".join(b"\x00" + b"\x20\x80\xff\x80" * w for _ in range(h))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
        return (bytes([0x89]) + b"PNG\r\n" + bytes([0x1a]) + b"\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            # the tool: a picture and a video, outside of any project
            job = core.upscale_tool("foto.png", png(100, 60), 2.0); await job.task
            assert job.state == "done", job.error
            assert await tasks.image_size(tmp_path / "home/tools/upscale" / job.result["file"]) == (200, 120)
            clip = tmp_path / "clip.mp4"
            assert await tasks._ffmpeg(["-f", "lavfi", "-i", "color=c=red:s=64x48:d=1:r=10", "-pix_fmt", "yuv420p", str(clip)])
            job = core.upscale_tool("clip.mp4", clip.read_bytes(), 2.0); await job.task
            assert job.state == "done" and job.result["file"].endswith(".mp4")
            assert await tasks.image_size(tmp_path / "home/tools/upscale" / job.result["file"]) == (128, 96)

            # the step in Final: the exported files are twice the ad size
            p = _approved_script(core, tmp_path)
            for card, data in (("product", None), ("brief", {"sizes": ["728x90"], "language": "pl", "industry": "sport"}),
                               ("script", None), ("materials", None), ("images", None)):
                if data is None:
                    job = core.run_card(p, card); await job.task
                else:
                    cards.submit_input(p, card, data)
                cards.approve(p, card)
            inputs = cards.require_runnable(p, "editor")
            scene.get_draft(p, "editor", inputs); scene.snapshot(p, "editor", inputs); cards.approve(p, "editor")
            scene.start_export(p, "final")
            scene.add_frame(p, "final", "1", "728x90", png(728, 90))
            v = await scene.commit_export(p, "final", cards.require_runnable(p, "final"), ["png", "jpg"], 90, tasks._ffmpeg,
                                          core.upscale_file, 2.0)
            assert v.items[0].data["upscaled"] == 2.0
            for f in v.items[0].files:
                assert await tasks.image_size(p.root / f.path) == (1456, 180)

            # a failing upscale: the cause is reported, no new version appears, the approved one stays
            scene.start_export(p, "final")
            scene.add_frame(p, "final", "1", "728x90", png(728, 90))

            async def out_of_memory(src, dest, scale):
                raise AppError("out_of_vram", "simulated", module="dummy_upscale")
            try:
                await scene.commit_export(p, "final", cards.require_runnable(p, "final"), ["png"], 90, tasks._ffmpeg, out_of_memory, 2.0)
                raise AssertionError("the failure was swallowed")
            except AppError as e:
                assert e.code == "out_of_vram"
            assert p.data.cards["final"].versions == [1]
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_library_addresses_of_the_api(tmp_path, monkeypatch):
    """The interface reaches the libraries through these addresses; none of them may go missing."""
    import warnings
    monkeypatch.setenv("ADDMIXER_HOME", str(tmp_path / "home"))
    from fastapi.testclient import TestClient
    from addmixer.api import create_app
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with TestClient(create_app()) as c:
            themes = c.get("/api/themes").json()
            assert len(themes["themes"]) == 90 and len(themes["categories"]) == 18 and len(themes["themes"][0]["sample"]["pages"]) == 5
            assert c.post("/api/themes/preview", json={**themes["themes"][0], "colors": {"accent": "#ff0000"}}).json()["doc"]["pages"]
            own = c.post("/api/themes", json={**themes["themes"][0], "name": {"en": "Mine"}, "category": "neon"}).json()
            assert c.delete(f"/api/themes/{own['id']}").status_code == 200
            listed = c.get("/api/presets", params={"theme": "muted_paper"}).json()
            assert len(listed["presets"]) == 180 and len(listed["presets"][0]["sample"]["pages"]) == len(listed["presets"][0]["scenes"])
            assert listed["effects"] and listed["scene_kinds"] and len(listed["categories"]) == 15
            assert c.post("/api/preset-categories", json={"name": "Moje"}).json()["id"].startswith("user_")
            fx = c.post("/api/effects", params={"name": "Mój", "file": "fx.webm"}, content=b"x").json()
            assert c.get(f"/api/effects/{fx['id']}/file").status_code == 200
            made = c.post("/api/projects", json={"name": "P", "preset": "product_banner_01", "theme": "neon_night"}).json()
            assert made["settings"]["theme"]["id"] == "neon_night" and len(made["cards"]) == 8
            for path in ("/api/lists", "/api/brand-kits", "/api/voices", "/api/loras", "/api/modules", "/api/gpu", "/api/jobs"):
                assert c.get(path).status_code == 200, path
