"""The timeline of a video ad and its render (SPEC 3, 10-12).

Scenes follow one another; a scene lasts as long as its voice-over. Chromium draws every frame of everything
that is not a video clip (pictures with their movement, texts, subtitles, effects) with transparency where a
clip shows through; FFmpeg puts those frames over the clips and adds the mixed sound. Preview = result.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from . import audio, prompts
from .errors import AppError
from .project import FileRef, Item, Project
from .subtitles import to_srt

GAP = 0.25                  # pause between scenes with a voice-over
DEFAULT_SECONDS = 4.0       # a scene without a voice-over
QUALITY = {"preview": {"scale": 0.5, "fps": 12}, "final": {"scale": 1.0, "fps": 30}}
VIDEO_FORMATS = ("mp4", "webm", "gif")


def _items(project: Project, made_from: dict[str, int], card: str) -> dict[str, Item]:
    return {it.id: it for it in project.version(card, made_from[card]).items} if card in made_from else {}


def build(project: Project, editor_version: int) -> dict:
    """Everything the renderer and FFmpeg need: the document, when every scene starts, clips, subtitles."""
    editor = project.version("editor", editor_version)
    return build_from(project, editor.items[0].data, editor.inputs)


def build_from(project: Project, doc: dict, made_from: dict[str, int]) -> dict:
    """The same for any document, e.g. the editor's working copy while it is being edited."""
    voice, videos, subs = (_items(project, made_from, c) for c in ("voice", "videos", "subtitles"))
    scenes, t = [], 0.0
    for page in doc["pages"]:
        sid = str(page["id"])
        spoken = float(voice[sid].data.get("duration") or 0) if sid in voice else 0.0
        duration = round(spoken + GAP if spoken else float(page.get("duration") or DEFAULT_SECONDS), 3)
        clips = {it.data["size"]: it.files[0].path for it in videos.values() if it.data["scene"] == sid and it.files}
        if page.get("ownClip"):   # the user's own recording put on this scene in the editing card
            clips = {size: page["ownClip"] for size in doc["sizes"]}
        scenes.append({"id": sid, "start": round(t, 3), "duration": duration, "clips": clips,
                       "voice": voice[sid].files[0].path if sid in voice and voice[sid].files else None, "spoken": spoken})
        t += duration
    lines: dict[str, list[dict]] = {size: [] for size in doc["sizes"]}
    for sc in scenes:
        item = subs.get(sc["id"])
        for size in doc["sizes"]:
            for line in ((item.data.get("lines") or {}).get(size) or []) if item else []:
                words = (item.data.get("words") or [])[line.get("first", 0):line.get("last", -1) + 1] if "first" in line else []
                lines[size].append({"start": round(sc["start"] + line["start"], 3), "end": round(sc["start"] + line["end"], 3),
                                    "text": line["text"],
                                    "words": [{"word": w["word"], "start": round(sc["start"] + w["start"], 3),
                                               "end": round(sc["start"] + w["end"], 3)} for w in words]})
    music = _items(project, made_from, "music").get("main")
    return {"doc": doc, "scenes": scenes, "duration": round(t, 3), "subtitles": lines,
            "music": music.files[0].path if music and music.files else None}


async def proxies(project: Project, tl: dict, ffmpeg) -> dict[str, str]:
    """Light copies of the clips for smooth playback in the editor (SPEC 3): {clip path: proxy path}."""
    import hashlib
    folder = project.card_dir("editor") / "work" / "proxy"
    out: dict[str, str] = {}
    for sc in tl["scenes"]:
        for clip in set(sc["clips"].values()):
            src = project.root / clip
            name = hashlib.sha1(f"{clip}:{src.stat().st_mtime_ns}".encode()).hexdigest()[:16] + ".mp4"
            dest = folder / name
            if not dest.is_file():
                folder.mkdir(parents=True, exist_ok=True)
                if not await ffmpeg(["-i", str(src), "-vf", "scale=-2:480", "-an", "-c:v", "libx264", "-preset", "veryfast",
                                     "-crf", "30", "-g", "6", str(dest)]):
                    continue
            out[clip] = dest.relative_to(project.root).as_posix()
    return out


def _work(project: Project, card_id: str) -> Path:
    return project.card_dir(card_id) / "work" / "render"


def output_size(size_id: str, scale: float) -> tuple[int, int]:
    w, h = (int(x) for x in size_id.split("x"))
    even = lambda v: max(2, int(round(v * scale / 2)) * 2)   # noqa: E731  H.264 needs even sides
    return even(w), even(h)


async def start(project: Project, card_id: str, editor_version: int, quality: str, ffmpeg) -> dict:
    """Prepare a render: the timeline, the mixed sound, and where the frames of every size go."""
    q = QUALITY.get(quality) or QUALITY["final"]
    tl = build(project, editor_version)
    if tl["duration"] <= 0:
        raise AppError("card_nothing_to_do", card_id)
    work = _work(project, card_id)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    sound = None
    clips = [(project.root / sc["voice"], sc["spoken"]) for sc in tl["scenes"] if sc["voice"]]
    if clips:
        sound = work / "sound.wav"
        await audio.mix(clips, project.root / tl["music"] if tl["music"] else None, sound, ffmpeg, gap=GAP)
    elif tl["music"]:
        sound = project.root / tl["music"]
    frames = max(1, round(tl["duration"] * q["fps"]))
    sizes = []
    for size in tl["doc"]["sizes"]:
        w, h = output_size(size, q["scale"])
        folder = work / size
        folder.mkdir()
        sizes.append({"id": size, "width": w, "height": h, "frames_dir": str(folder)})
    plan = {"quality": quality, "fps": q["fps"], "scale": q["scale"], "frames": frames, "sizes": sizes,
            "editor_version": editor_version, "sound": str(sound) if sound else None, "timeline": tl}
    from .storage import write_json
    write_json(work / "plan.json", plan)
    return plan


def frame_state(tl: dict, t: float) -> dict[str, Any]:
    """Which scene is on screen at time t and how far into it (0..1)."""
    for sc in tl["scenes"]:
        if t < sc["start"] + sc["duration"] or sc is tl["scenes"][-1]:
            return {"scene": sc["id"], "progress": min(1.0, max(0.0, (t - sc["start"]) / sc["duration"]))}
    return {"scene": tl["scenes"][-1]["id"], "progress": 1.0}


async def commit(project: Project, card_id: str, inputs: dict[str, int], formats: list[str], ffmpeg,
                 upscale=None, scale: float = 0) -> Any:
    """Frames drawn by Chromium + clips + sound -> the video files of every size, and the subtitles as SRT."""
    from .storage import read_json
    work = _work(project, card_id)
    plan = read_json(work / "plan.json")
    if plan is None:
        raise AppError("card_nothing_to_do", card_id)
    formats = [f for f in formats if f in VIDEO_FORMATS] or ["mp4"]
    tl, fps = plan["timeline"], plan["fps"]
    items, written = [], []
    try:
        for size in plan["sizes"]:
            folder = Path(size["frames_dir"])
            have = len(list(folder.glob("*.png")))
            if have < plan["frames"]:
                raise AppError("export_frames_missing", f"{size['id']}: {have}/{plan['frames']}", size=size["id"])
            w, h = size["width"], size["height"]
            args = ["-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r={fps}:d={tl['duration']}"]
            chain, last, n = [], "[0:v]", 1
            for sc in tl["scenes"]:
                clip = sc["clips"].get(size["id"])
                if not clip:
                    continue
                args += ["-i", str(project.root / clip)]
                end = sc["start"] + sc["duration"]
                # the clip fills the frame from the start of its scene; its last picture holds if it is shorter
                chain.append(f"[{n}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps},"
                             f"tpad=stop_mode=clone:stop_duration={sc['duration']},setpts=PTS-STARTPTS+{sc['start']}/TB[c{n}]")
                chain.append(f"{last}[c{n}]overlay=enable='between(t,{sc['start']},{end})':eof_action=pass[b{n}]")
                last, n = f"[b{n}]", n + 1
            args += ["-framerate", str(fps), "-i", str(folder / "%05d.png")]
            chain.append(f"{last}[{n}:v]overlay=format=auto,format=yuv420p[out]")
            sound_index = None
            if plan["sound"]:
                args += ["-i", plan["sound"]]
                sound_index = n + 1
            master, rel = project.new_file_path(card_id, f"{project.data.name}_{size['id']}.mp4")
            written.append(master)
            cmd = [*args, "-filter_complex", ";".join(chain), "-map", "[out]"]
            if sound_index is not None:
                cmd += ["-map", f"{sound_index}:a", "-c:a", "aac", "-b:a", "192k"]
            cmd += ["-t", str(tl["duration"]), "-c:v", "libx264", "-preset", "medium", "-crf", "18" if plan["quality"] == "final" else "26",
                    "-movflags", "+faststart", str(master)]
            if not await ffmpeg(cmd):
                raise AppError("export_failed", f"{size['id']} -> mp4", format="mp4")
            if upscale and scale > 1:   # the upscale step of the Final card; the sound is kept as it is
                up = await upscale(master, work / "up", scale)
                merged = work / "up" / f"{size['id']}_final.mp4"
                with_sound = ["-i", str(up), "-i", str(master), "-map", "0:v", "-map", "1:a?", "-c:v", "libx264", "-preset", "medium",
                              "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(merged)]
                if not await ffmpeg(with_sound):
                    raise AppError("export_failed", f"{size['id']} -> upscale", format="mp4")
                shutil.move(str(merged), str(master))
                w, h = round(w * scale), round(h * scale)
            refs = [FileRef(path=rel, name=master.name, kind="video")] if "mp4" in formats else []
            if "webm" in formats:
                dest, r = project.new_file_path(card_id, f"{project.data.name}_{size['id']}.webm")
                written.append(dest)
                if not await ffmpeg(["-i", str(master), "-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-c:a", "libopus", str(dest)]):
                    raise AppError("export_failed", f"{size['id']} -> webm", format="webm")
                refs.append(FileRef(path=r, name=dest.name, kind="video"))
            if "gif" in formats:
                dest, r = project.new_file_path(card_id, f"{project.data.name}_{size['id']}.gif")
                written.append(dest)
                if not await ffmpeg(["-i", str(master), "-filter_complex",
                                     f"fps=12,scale={min(w, 480)}:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse", str(dest)]):
                    raise AppError("export_failed", f"{size['id']} -> gif", format="gif")
                refs.append(FileRef(path=r, name=dest.name, kind="image"))
            if "mp4" not in formats:
                master.unlink(missing_ok=True)
            if tl["subtitles"].get(size["id"]):   # the subtitles also as a separate file (SPEC 11)
                dest, r = project.new_file_path(card_id, f"{project.data.name}_{size['id']}.srt")
                written.append(dest)
                dest.write_text(to_srt(tl["subtitles"][size["id"]]), encoding="utf-8")
                refs.append(FileRef(path=r, name=dest.name, kind="other"))
            items.append(Item(id=size["id"], data={"size": size["id"], "width": w, "height": h, "duration": tl["duration"],
                                                   "fps": fps, "quality": plan["quality"], "formats": formats}, files=refs))
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    v = project.add_version(card_id, origin="run", inputs=inputs, params={"formats": formats, "quality": plan["quality"]}, items=items)
    shutil.rmtree(work, ignore_errors=True)
    return v


def sizes_list() -> dict[str, dict]:
    return {x["id"]: x for x in prompts.data_list("sizes")}
