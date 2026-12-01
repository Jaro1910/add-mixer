"""add-mixer module: one role served by a model behind a provider's API.

The model manager makes an entry of this kind when the user switches a role to "API" and gives a provider, a model
name and a key (the providers are listed in api_providers.json). This process only translates the module contract
into the provider's format; it loads nothing. Chat models in the OpenAI format go through openai_server.py instead.
The API key comes in the ADDMIXER_API_KEY environment variable, never on the command line.

fal.ai and Replicate serve many models, each with its own input names: the input is filled from the model's own
published schema, by the names models commonly use for the same thing.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from align import align_words  # noqa: E402
from contract import Cancelled, JobError, Module, serve  # noqa: E402
from openai_server import parse_json  # noqa: E402

cfg: dict = {}
OPENAI_BASE = {"openai": "https://api.openai.com/v1", "groq": "https://api.groq.com/openai/v1"}
ELEVEN = "https://api.elevenlabs.io"
GOOGLE = "https://generativelanguage.googleapis.com/v1beta"
IMAGE, VIDEO, AUDIO = {".png", ".jpg", ".jpeg", ".webp"}, {".mp4", ".webm", ".mov"}, {".mp3", ".wav", ".flac", ".ogg", ".m4a"}


def auth() -> dict:
    key = cfg["key"]
    return {"anthropic": {"x-api-key": key, "anthropic-version": "2026-10-21"},
            "elevenlabs": {"xi-api-key": key},
            "google": {"x-goog-api-key": key, "Api-Revision": "2026-05-20"},
            "fal": {"Authorization": "Key " + key}}.get(cfg["provider"], {"Authorization": "Bearer " + key})


def request(method: str, url: str, data=None, form: list | None = None, headers: dict | None = None,
            timeout: float = 900, stream: bool = False):
    """One call to the provider. `data` goes as JSON, `form` as a multipart form (a Path is sent as a file)."""
    headers, body = dict(auth() if headers is None else headers), None
    if form is not None:
        boundary, parts = uuid.uuid4().hex, []
        for name, value in form:
            if isinstance(value, Path):
                mime = mimetypes.guess_type(value.name)[0] or "application/octet-stream"
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="file{value.suffix}"\r\n'
                             f"Content-Type: {mime}\r\n\r\n".encode() + value.read_bytes() + b"\r\n")
            else:
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        body = b"".join(parts) + f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
    elif data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    try:
        resp = urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers, method=method), timeout=timeout)
        if stream:
            return resp
        with resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:600]
        code = {401: "endpoint_unauthorized", 403: "endpoint_unauthorized", 404: "model_not_found"}.get(e.code, "module_error")
        err = JobError(code, f"{cfg['provider']} answered {e.code}: {detail}")
        err.status = e.code
        raise err from e
    except urllib.error.URLError as e:
        raise JobError("module_unreachable", f"{cfg['provider']} is not responding: {e.reason}") from e


def call(method: str, url: str, **kw) -> dict:
    return json.loads(request(method, url, **kw) or b"{}")


def data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()


def nearest_ratio(w: float, h: float, options: list[str]) -> str:
    def off(option: str) -> float:
        a, b = option.split(":")
        return abs(math.log((w / h) / (float(a) / float(b))))
    return min(options, key=off)


# ---- Anthropic (llm, vision)
def anthropic(task):
    p, schema = task.params, task.params.get("schema")
    if task.role == "vision":
        path = task.input("image")
        text = str(p.get("question") or "Describe the image.")
        picture = {"type": "image", "source": {"type": "base64", "data": base64.b64encode(path.read_bytes()).decode(),
                                               "media_type": mimetypes.guess_type(path.name)[0] or "image/png"}}
    else:
        picture = None
        text = str(p.get("instruction") or "")
        if p.get("data") is not None:
            text += "\n\nDATA:\n" + (p["data"] if isinstance(p["data"], str) else json.dumps(p["data"], ensure_ascii=False, indent=2))
    if schema:
        text += "\n\nAnswer with JSON only, matching this JSON Schema:\n" + json.dumps(schema, ensure_ascii=False)
    body = {"model": cfg["model"], "max_tokens": 32000, "stream": True,
            "messages": [{"role": "user", "content": [*([picture] if picture else []), {"type": "text", "text": text}]}]}
    parts, n, expected = [], 0, int(p.get("expected_tokens", 1500))
    with request("POST", "https://api.anthropic.com/v1/messages", data=body, stream=True) as resp:
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            event = json.loads(line[5:])
            if event.get("type") == "error":
                raise JobError("module_error", f"Anthropic: {event.get('error')}")
            delta = event.get("delta") or {}
            if delta.get("stop_reason") == "refusal":
                raise JobError("module_error", "The model declined this request.")
            if delta.get("type") == "text_delta":
                parts.append(delta.get("text") or "")
                n += 1
                task.progress(min(0.95, n / expected), f"{n} tokens")
    content = "".join(parts).strip()
    if not schema:
        return {"text": content}, [], {"endpoint_model": cfg["model"]}
    try:
        return parse_json(content), [], {"endpoint_model": cfg["model"]}
    except ValueError as e:
        raise JobError("invalid_response", f"The model did not return valid JSON: {content[:200]}") from e


# ---- OpenAI (image, tts) and the OpenAI audio format (transcription: OpenAI, Groq)
def openai_image(task):
    p, ref = task.params, task.input("reference", required=False)
    w, h = int(p["width"]), int(p["height"])
    standard = {"1:1": "1024x1024", "3:2": "1536x1024", "2:3": "1024x1536"}[nearest_ratio(w, h, ["1:1", "3:2", "2:3"])]
    sizes = list(dict.fromkeys([f"{w}x{h}", standard]))   # the exact size first; older models take only the three
    for i, size in enumerate(sizes):
        try:
            if ref:
                out = call("POST", OPENAI_BASE["openai"] + "/images/edits",
                           form=[("model", cfg["model"]), ("prompt", p["prompt"]), ("size", size), ("image[]", ref)])
            else:
                out = call("POST", OPENAI_BASE["openai"] + "/images/generations",
                           data={"model": cfg["model"], "prompt": p["prompt"], "size": size})
            break
        except JobError as e:
            if getattr(e, "status", None) != 400 or i == len(sizes) - 1:
                raise
    (task.out_dir / "image.png").write_bytes(base64.b64decode(out["data"][0]["b64_json"]))
    return {}, [("image.png", "image")], {"endpoint_model": cfg["model"], "size": size}


OPENAI_VOICES = ["alloy", "ash", "ballad", "coral", "echo", "fable", "onyx", "nova", "sage", "shimmer", "verse", "marin", "cedar"]


def openai_tts(task):
    p = task.params
    voice, _, manner = str(p.get("voice_description") or "").partition(":")   # "sage: calm, warm" (see the profile)
    voice = voice.strip().lower()
    body = {"model": cfg["model"], "input": p["text"], "voice": voice if voice in OPENAI_VOICES else "alloy",
            "response_format": "wav", "speed": min(4.0, max(0.25, float(p.get("tempo") or 1.0)))}
    how = ", ".join(x.strip() for x in (manner, str(p.get("style") or "")) if x.strip())
    if how and not cfg["model"].startswith("tts-1"):
        body["instructions"] = how
    (task.out_dir / "speech.wav").write_bytes(request("POST", OPENAI_BASE["openai"] + "/audio/speech", data=body))
    return {}, [("speech.wav", "audio")], {"endpoint_model": cfg["model"], "voice": body["voice"]}


def heard(task) -> dict:
    """Words with times, from the provider's recogniser."""
    p, audio = task.params, task.input("audio")
    if cfg["provider"] == "elevenlabs":
        form = [("model_id", cfg["model"]), ("timestamps_granularity", "word"), ("file", audio)]
        if p.get("language"):
            form.append(("language_code", p["language"]))
        out = call("POST", ELEVEN + "/v1/speech-to-text", form=form)
        words = [{"word": w["text"].strip(), "start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3)}
                 for w in out.get("words") or [] if w.get("type", "word") == "word"]
        language, duration = out.get("language_code"), out.get("audio_duration_secs")
    else:
        form = [("model", cfg["model"]), ("response_format", "verbose_json"), ("timestamp_granularities[]", "word"), ("file", audio)]
        if p.get("language"):
            form.append(("language", p["language"]))
        out = call("POST", OPENAI_BASE[cfg["provider"]] + "/audio/transcriptions", form=form)
        words = [{"word": str(w["word"]).strip(), "start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3)}
                 for w in out.get("words") or []]
        language, duration = out.get("language"), out.get("duration")
    return {"text": str(out.get("text") or "").strip(), "words": words, "language": language,
            "duration": round(float(duration or (words[-1]["end"] if words else 0)), 3)}


def transcription(task):
    data = heard(task)
    if task.function == "align":   # known text + audio -> the time of every word of that text
        return {"words": align_words(str(task.params.get("text") or ""), data["words"], data["duration"]),
                "duration": data["duration"], "language": data["language"]}, [], {"endpoint_model": cfg["model"]}
    return data, [], {"endpoint_model": cfg["model"]}


# ---- ElevenLabs (tts, music)
def eleven_voice(task) -> str:
    """The voice of the ad in the user's ElevenLabs account. A voice made here is kept there under a name made from
    what it was made of, so the same sample or description gives the same voice in every scene and every run."""
    p, sample = task.params, task.input("voice", required=False)
    described = str(p.get("voice_description") or "").strip()
    if not sample and not described:   # nothing chosen: the first voice of the account
        voices = call("GET", ELEVEN + "/v2/voices?page_size=1").get("voices") or []
        if not voices:
            raise JobError("module_error", "The ElevenLabs account has no voice; choose a voice in the brief.")
        return voices[0]["voice_id"]
    name = "add-mixer " + hashlib.sha1(sample.read_bytes() if sample else described.encode()).hexdigest()[:10]
    found = call("GET", ELEVEN + "/v2/voices?" + urllib.parse.urlencode({"search": name, "page_size": 10})).get("voices") or []
    for v in found:
        if v.get("name") == name:
            return v["voice_id"]
    if sample:
        return call("POST", ELEVEN + "/v1/voices/add", form=[("name", name), ("files", sample)])["voice_id"]
    preview = call("POST", ELEVEN + "/v1/text-to-voice/design", data={"voice_description": described, "auto_generate_text": True})
    return call("POST", ELEVEN + "/v1/text-to-voice", data={
        "voice_name": name, "voice_description": described,
        "generated_voice_id": preview["previews"][0]["generated_voice_id"]})["voice_id"]


def eleven_tts(task):
    p = task.params
    voice = eleven_voice(task)
    body = {"text": p["text"], "model_id": cfg["model"]}
    tempo = float(p.get("tempo") or 1.0)
    if abs(tempo - 1.0) > 0.001:
        body["voice_settings"] = {"speed": min(1.2, max(0.7, tempo))}
    audio = request("POST", f"{ELEVEN}/v1/text-to-speech/{voice}?output_format=mp3_44100_128", data=body)
    (task.out_dir / "speech.mp3").write_bytes(audio)
    return {}, [("speech.mp3", "audio")], {"endpoint_model": cfg["model"], "voice_id": voice}


def eleven_music(task):
    p = task.params
    body = {"prompt": p["description"], "model_id": cfg["model"],
            "music_length_ms": int(min(600000, max(3000, float(p.get("duration") or 15) * 1000)))}
    (task.out_dir / "music.mp3").write_bytes(request("POST", ELEVEN + "/v1/music?output_format=mp3_44100_128", data=body))
    return {}, [("music.mp3", "audio")], {"endpoint_model": cfg["model"]}


# ---- Google (image, video): the Interactions API
def google(task):
    p, kind = task.params, task.role
    w, h = int(p["width"]), int(p["height"])
    start = task.input("reference" if kind == "image" else "start_image", required=False)
    given = [{"type": "image", "mime_type": mimetypes.guess_type(start.name)[0] or "image/png",
              "data": base64.b64encode(start.read_bytes()).decode()}] if start else []
    if kind == "image":
        fmt = {"type": "image", "mime_type": "image/png", "image_size": "2K",
               "aspect_ratio": nearest_ratio(w, h, ["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"])}
    else:
        fmt = {"type": "video", "aspect_ratio": nearest_ratio(w, h, ["9:16", "16:9"]),
               "resolution": "1080p" if min(w, h) >= 1080 else "720p",
               "duration": f"{min(15, max(3, round(float(p.get('duration') or 5))))}s"}
    task.progress(0.05, cfg["model"])
    out = call("POST", GOOGLE + "/interactions", data={
        "model": cfg["model"], "input": [*given, {"type": "text", "text": p["prompt"]}], "response_format": fmt})
    block = next((c for step in out.get("steps") or [] if step.get("type") == "model_output"
                  for c in step.get("content") or [] if c.get("type") == kind), None)
    if block is None:
        raise JobError("module_error", f"Google returned no {kind}: {json.dumps(out)[:300]}")
    name = "image.png" if kind == "image" else "video.mp4"
    (task.out_dir / name).write_bytes(base64.b64decode(block["data"]) if block.get("data") else request("GET", block["uri"]))
    return {}, [(name, kind)], {"endpoint_model": cfg["model"], **{k: v for k, v in fmt.items() if k != "mime_type"}}


# ---- fal.ai and Replicate: any model, its input filled from its own schema
PICTURE_IN = ["image_url", "image", "input_image", "image_urls", "input_images", "image_input", "images",
              "start_image_url", "start_image", "first_frame_image", "first_frame_url"]
VIDEO_IN = ["video_url", "video", "input_video"]
LENGTH = ["duration", "duration_seconds", "seconds_total", "music_length_ms"]
SCALE = ["scale", "upscale_factor", "upscaling_factor", "factor"]


def model_schema() -> dict:
    """The model's input fields as the provider publishes them ({} when it publishes none)."""
    model = cfg["model"]
    try:
        if cfg["provider"] == "fal":
            spec = call("GET", "https://fal.ai/api/openapi/queue/openapi.json?endpoint_id=" + urllib.parse.quote(model, safe="/"), headers={})
            ref = spec["paths"]["/" + model]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
            return spec["components"]["schemas"][ref.rsplit("/", 1)[-1]].get("properties") or {}
        info = call("GET", "https://api.replicate.com/v1/models/" + model.split(":")[0])
        return info["latest_version"]["openapi_schema"]["components"]["schemas"]["Input"].get("properties") or {}
    except (JobError, KeyError, TypeError, ValueError):
        return {}


def put(inp: dict, props: dict, names: list[str], value) -> bool:
    """Set the first of these fields the model has (the first name when its fields are unknown)."""
    for name in names if props else names[:1]:
        if not props or name in props:
            inp[name] = [value] if props.get(name, {}).get("type") == "array" else value
            return True
    return False


def model_input(task, props: dict) -> dict:
    p, role, inp = task.params, task.role, {}
    text = p.get("prompt") or p.get("description")
    if text and (not props or "prompt" in props):
        inp["prompt"] = text
    if p.get("negative") and "negative_prompt" in props:
        inp["negative_prompt"] = p["negative"]
    if p.get("seed") is not None and "seed" in props:
        inp["seed"] = int(p["seed"]) % 2**31
    if p.get("width") and p.get("height"):
        w, h = int(p["width"]), int(p["height"])
        if "image_size" in props:
            inp["image_size"] = {"width": w, "height": h}
        elif "width" in props and "height" in props:
            inp["width"], inp["height"] = w, h
        elif "aspect_ratio" in props or not props:
            listed = [x for x in props.get("aspect_ratio", {}).get("enum") or [] if re.fullmatch(r"\d+:\d+", str(x))]
            inp["aspect_ratio"] = nearest_ratio(w, h, listed or ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"])
    file = {"image": "reference", "video": "start_image", "background_removal": "image", "upscale": "input"}.get(role)
    src = task.input(file, required=role != "image") if file else None
    if src is not None:
        moving = src.suffix.lower() in VIDEO
        if not put(inp, props, VIDEO_IN if moving else PICTURE_IN, data_uri(src)):
            raise JobError("image_edit_unsupported" if role == "image" else "module_error",
                           f"The model {cfg['model']} has no input for a {'video' if moving else 'picture'}.")
    seconds = p.get("duration")
    if seconds is not None:
        for name in LENGTH:
            if name in props:
                listed = props[name].get("enum")
                if name == "music_length_ms":
                    inp[name] = int(float(seconds) * 1000)
                elif listed:   # only some lengths: the nearest one that is not shorter, else the longest
                    longer = [x for x in listed if float(x) >= float(seconds)]
                    inp[name] = min(longer, key=float) if longer else max(listed, key=float)
                else:
                    inp[name] = str(math.ceil(float(seconds))) if props[name].get("type") == "string" else math.ceil(float(seconds))
                break
    if role == "upscale" and p.get("scale"):
        for name in SCALE:
            if name in props:
                inp[name] = float(p["scale"]) if props[name].get("type") == "number" else math.ceil(float(p["scale"]))
                break
    return inp


def run_model(task, inp: dict):
    """Start the job at the provider, wait for it, return its whole result."""
    def wait(check, cancel):
        started = time.time()
        while True:
            try:
                task.progress(min(0.95, (time.time() - started) / 300), cfg["model"])
            except Cancelled:
                try:
                    cancel()
                except JobError:
                    pass
                raise
            state = check()
            if state is not None:
                return state
            time.sleep(2)

    if cfg["provider"] == "fal":
        job = call("POST", "https://queue.fal.run/" + cfg["model"], data=inp)

        def check():
            status = call("GET", job["status_url"])
            if status.get("error"):
                raise JobError("module_error", f"fal.ai: {status['error']}")
            return call("GET", job["response_url"]) if status.get("status") == "COMPLETED" else None
        return wait(check, lambda: request("PUT", job["cancel_url"]))
    model, _, version = cfg["model"].partition(":")
    if version:
        job = call("POST", "https://api.replicate.com/v1/predictions", data={"version": cfg["model"], "input": inp})
    else:
        job = call("POST", f"https://api.replicate.com/v1/models/{model}/predictions", data={"input": inp})

    def check():
        now = call("GET", job["urls"]["get"])
        if now.get("status") in ("failed", "canceled"):
            raise JobError("module_error", f"Replicate: {now.get('error') or now.get('status')}")
        return {"output": now.get("output")} if now.get("status") == "succeeded" else None
    return wait(check, lambda: request("POST", f"https://api.replicate.com/v1/predictions/{job['id']}/cancel"))


def links(value) -> list[str]:
    if isinstance(value, str):
        return [value] if value.startswith("http") else []
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [u for item in items for u in links(item)]


def any_model(task):
    role = task.role
    result = run_model(task, model_input(task, model_schema()))
    src = task.input("input", required=False)
    kind = {"image": "image", "background_removal": "image", "video": "video", "music": "audio"}.get(role) \
        or ("video" if src and src.suffix.lower() in VIDEO else "image")
    wanted = {"image": IMAGE, "video": VIDEO, "audio": AUDIO}[kind]
    found = links(result)
    url = next((u for u in found if Path(urllib.parse.urlparse(u).path).suffix.lower() in wanted), found[0] if found else None)
    if url is None:
        raise JobError("module_error", f"The model returned no file: {json.dumps(result)[:300]}")
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    name = {"background_removal": "cutout", "upscale": "upscaled"}.get(role, kind) + \
        (suffix if suffix in wanted else {"image": ".png", "video": ".mp4", "audio": ".mp3"}[kind])
    # Replicate's files need the key; fal.ai's are public links
    (task.out_dir / name).write_bytes(request("GET", url, headers=auth() if cfg["provider"] == "replicate" else {}))
    return {}, [(name, kind)], {"endpoint_model": cfg["model"]}


RUN = {("anthropic", "llm"): anthropic, ("anthropic", "vision"): anthropic,
       ("openai", "image"): openai_image, ("openai", "tts"): openai_tts,
       ("openai", "transcription"): transcription, ("groq", "transcription"): transcription,
       ("elevenlabs", "transcription"): transcription, ("elevenlabs", "tts"): eleven_tts,
       ("elevenlabs", "music"): eleven_music, ("google", "image"): google, ("google", "video"): google}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--provider", required=True)
    ap.add_argument("--role", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--capabilities", default="{}")
    a = ap.parse_args()
    cfg.update(provider=a.provider, role=a.role, model=a.model, key=os.environ.get("ADDMIXER_API_KEY", ""))
    run = RUN.get((a.provider, a.role)) or (any_model if a.provider in ("fal", "replicate") else None)
    if run is None:
        sys.exit(f"{a.provider} does not serve the role {a.role}")
    nothing = lambda: None  # noqa: E731  the provider manages its own memory
    serve(Module(a.id, "1.0.0", a.model, [a.role], {a.role: json.loads(a.capabilities)}, nothing, nothing, run), a.port)


if __name__ == "__main__":
    main()
