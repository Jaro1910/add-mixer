"""A role served by a provider's API: the entry the model manager makes, and what the translator sends to each
provider. The providers themselves are not called: their answers are given here in the documented shapes."""
import asyncio
import base64
import json
import stat
import sys
import threading
from pathlib import Path

import pytest

from addmixer import config
from addmixer.core import Core
from addmixer.errors import AppError

sys.path.insert(0, str(config.BUILTIN_MODULES_DIR / "_common"))
import api_server  # noqa: E402
from contract import Task  # noqa: E402


def test_api_switch_for_a_role(tmp_path):
    async def go():
        core = Core(home=tmp_path / "home")
        try:
            before = core.module_for("image").manifest.id
            with pytest.raises(AppError) as bad:
                await core.set_api("image", "openai", "gpt-image-2", "")
            assert bad.value.code == "api_incomplete"
            with pytest.raises(AppError) as bad:
                await core.set_api("image", "elevenlabs", "x", "k")   # not a provider of pictures
            assert bad.value.code == "api_provider_unknown"

            await core.set_api("image", "openai", "gpt-image-2", "secret-key")
            info = core.module_for("image")
            assert info.manifest.id == "api_image" and info.endpoint_kind == "api"
            assert info.manifest.capabilities["image_edit"] and info.manifest.prompt_profile["edit_rules"]
            assert info.manifest.start.env == {"ADDMIXER_API_KEY": "secret-key"}
            assert "secret-key" not in " ".join(info.manifest.start.command)
            assert stat.S_IMODE((core.home / "endpoints.json").stat().st_mode) == 0o600
            assert core.api_view()["chosen"] == {"image": {"provider": "openai", "model": "gpt-image-2"}}
            assert "secret-key" not in json.dumps(core.api_view()) + json.dumps(core.modules_view())

            await core.set_api("image", "openai", "gpt-image-1.5", "")   # another model, the key stays
            assert core.module_for("image").manifest.start.env == {"ADDMIXER_API_KEY": "secret-key"}
            mp = await core.runner.start(core.module_for("image"), [])   # the translator starts and speaks the contract
            caps = (await mp.http.get("/v1/capabilities")).json()
            assert caps["roles"] == ["image"] and caps["capabilities"]["image"]["image_edit"]

            await core.set_api("llm", "groq", "some-model", "k2")    # chat providers go through the OpenAI translator
            assert "openai_server.py" in " ".join(core.module_for("llm").manifest.start.command)
            assert core.module_for("tts").manifest.id != "api_tts"

            await core.clear_api("image")
            assert core.module_for("image").manifest.id == before and "image" not in core.api_view()["chosen"]
        finally:
            await core.shutdown()
    asyncio.run(go())


def task(tmp_path, role, params, files=None, function=None):
    out = tmp_path / f"out_{role}"
    out.mkdir(exist_ok=True)
    return Task(role, function, {"seed": 1, **params}, files or {}, out, {"cancel": threading.Event()})


@pytest.fixture
def provider(monkeypatch):
    """Answers of a provider by address; every call made is kept."""
    calls, answers = [], {}

    def request(method, url, data=None, form=None, headers=None, timeout=900, stream=False):
        calls.append({"method": method, "url": url, "data": data, "form": form})
        for part, answer in answers.items():
            if part in url:
                out = answer(calls[-1]) if callable(answer) else answer
                return out if isinstance(out, bytes) else json.dumps(out).encode()
        raise AssertionError(f"unexpected call {method} {url}")
    monkeypatch.setattr(api_server, "request", request)

    def use(name, model, **given):
        api_server.cfg.update(provider=name, model=model, key="k", role="")
        answers.clear()
        answers.update(given)
        calls.clear()
        return calls
    return use, answers


PNG = base64.b64encode(b"\x89PNG picture").decode()


def test_openai_pictures_speech_and_words(tmp_path, provider):
    use, answers = provider
    photo = tmp_path / "tube.png"
    photo.write_bytes(b"png")

    calls = use("openai", "gpt-image-2", **{"/images/": {"data": [{"b64_json": PNG}]}})
    _, files, meta = api_server.openai_image(task(tmp_path, "image", {"prompt": "a tube", "width": 1088, "height": 1920}))
    assert calls[0]["data"] == {"model": "gpt-image-2", "prompt": "a tube", "size": "1088x1920"}
    assert files == [("image.png", "image")] and (tmp_path / "out_image" / "image.png").read_bytes().startswith(b"\x89PNG")
    # a picture from a reference goes to the edits address, the reference as a file
    calls = use("openai", "gpt-image-2", **{"/images/": {"data": [{"b64_json": PNG}]}})
    api_server.openai_image(task(tmp_path, "image", {"prompt": "by a fire", "width": 1024, "height": 1024}, {"reference": photo}))
    assert calls[0]["url"].endswith("/images/edits") and ("image[]", photo) in calls[0]["form"]
    # a model that takes only the three standard sizes: asked again with the nearest one
    def sized(call):
        if call["data"]["size"] == "1088x1920":
            err = api_server.JobError("module_error", "bad size")
            err.status = 400
            raise err
        return {"data": [{"b64_json": PNG}]}
    calls = use("openai", "gpt-image-1.5", **{"/images/": sized})
    assert api_server.openai_image(task(tmp_path, "image", {"prompt": "x", "width": 1088, "height": 1920}))[2]["size"] == "1024x1536"

    calls = use("openai", "gpt-4o-mini-tts", **{"/audio/speech": b"RIFFwav"})
    _, files, meta = api_server.openai_tts(task(tmp_path, "tts", {"text": "Hello", "tempo": 1.0, "style": "warm",
                                                                 "voice_description": "Sage: calm, unhurried"}))
    assert calls[0]["data"] == {"model": "gpt-4o-mini-tts", "input": "Hello", "voice": "sage", "response_format": "wav",
                                "speed": 1.0, "instructions": "calm, unhurried, warm"}
    assert files == [("speech.wav", "audio")]

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    words = [{"word": "Hello", "start": 0.0, "end": 0.4}, {"word": "world", "start": 0.5, "end": 0.9}]
    calls = use("groq", "whisper-large-v3-turbo", **{"/audio/transcriptions": {"text": "Hello world", "language": "en", "duration": 1.0, "words": words}})
    data, _, _ = api_server.transcription(task(tmp_path, "transcription", {}, {"audio": audio}))
    assert calls[0]["url"].startswith("https://api.groq.com/") and ("timestamp_granularities[]", "word") in calls[0]["form"]
    assert data["words"] == words and data["language"] == "en"
    data, _, _ = api_server.transcription(task(tmp_path, "transcription", {"text": "Hello, world!"}, {"audio": audio}, "align"))
    assert [w["word"] for w in data["words"]] == ["Hello,", "world!"] and data["words"][1]["start"] == 0.5


def test_elevenlabs_voice_from_a_description_words_and_music(tmp_path, provider):
    use, answers = provider
    made = []

    def create(call):
        made.append(call["data"])
        return {"voice_id": "v-new"}
    calls = use("elevenlabs", "eleven_multilingual_v2", **{
        "/v2/voices": lambda call: {"voices": [{"voice_id": "v-new", "name": made[0]["voice_name"]}] if made else []},
        "/v1/text-to-voice/design": {"previews": [{"generated_voice_id": "g1"}]},
        "/v1/text-to-voice": create, "/v1/text-to-speech/": b"ID3mp3"})
    params = {"text": "Hello", "tempo": 0.5, "voice_description": "A warm adult woman, calm pace."}
    _, files, meta = api_server.eleven_tts(task(tmp_path, "tts", params))
    assert made == [{"voice_name": made[0]["voice_name"], "voice_description": params["voice_description"], "generated_voice_id": "g1"}]
    assert calls[-1]["url"].startswith("https://api.elevenlabs.io/v1/text-to-speech/v-new")
    assert calls[-1]["data"] == {"text": "Hello", "model_id": "eleven_multilingual_v2", "voice_settings": {"speed": 0.7}}
    assert files == [("speech.mp3", "audio")]
    api_server.eleven_tts(task(tmp_path, "tts", params))   # the next scene: the same voice, nothing made again
    assert len(made) == 1

    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"mp3")
    use("elevenlabs", "scribe_v2", **{"/v1/speech-to-text": {"text": "Hi there", "language_code": "en", "words": [
        {"text": "Hi", "type": "word", "start": 0.1, "end": 0.3}, {"text": " ", "type": "spacing", "start": 0.3, "end": 0.35},
        {"text": "there", "type": "word", "start": 0.35, "end": 0.8}]}})
    data, _, _ = api_server.transcription(task(tmp_path, "transcription", {"language": "en"}, {"audio": audio}))
    assert [w["word"] for w in data["words"]] == ["Hi", "there"] and data["duration"] == 0.8

    calls = use("elevenlabs", "music_v1", **{"/v1/music": b"ID3music"})
    _, files, _ = api_server.eleven_music(task(tmp_path, "music", {"description": "calm guitar", "duration": 21.5}))
    assert calls[0]["data"] == {"prompt": "calm guitar", "model_id": "music_v1", "music_length_ms": 21500}
    assert files == [("music.mp3", "audio")]


def test_anthropic_answers_in_the_schema(tmp_path, monkeypatch):
    class Stream(list):
        __enter__ = lambda self: self          # noqa: E731
        __exit__ = lambda self, *a: None       # noqa: E731
    sent = {}

    def request(method, url, data=None, stream=False, **kw):
        sent.update(url=url, data=data)
        events = [{"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "hm"}},
                  {"type": "content_block_delta", "delta": {"type": "text_delta", "text": '```json\n{"name": '}},
                  {"type": "content_block_delta", "delta": {"type": "text_delta", "text": '"Tube"}\n```'}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}]
        return Stream(b"event: x\n" if e is None else f"data: {json.dumps(e)}\n".encode() for e in [None, *events])
    monkeypatch.setattr(api_server, "request", request)
    api_server.cfg.update(provider="anthropic", model="claude-opus-5-5", key="k")
    photo = tmp_path / "tube.png"
    photo.write_bytes(b"png")
    schema = {"type": "object", "properties": {"name": {"type": "string"}}}
    data, _, _ = api_server.anthropic(task(tmp_path, "vision", {"question": "What is it?", "schema": schema}, {"image": photo}))
    assert data == {"name": "Tube"} and sent["url"] == "https://api.anthropic.com/v1/messages"
    content = sent["data"]["messages"][0]["content"]
    assert content[0]["source"]["media_type"] == "image/png" and "JSON Schema" in content[1]["text"]
    assert "temperature" not in sent["data"] and sent["data"]["model"] == "claude-opus-5-5"


def test_google_picture_and_video(tmp_path, provider):
    use, answers = provider
    photo = tmp_path / "tube.png"
    photo.write_bytes(b"png")
    answer = lambda kind: {"status": "completed", "steps": [{"type": "model_output", "content": [   # noqa: E731
        {"type": kind, "mime_type": "x", "data": base64.b64encode(b"bytes").decode()}]}]}
    calls = use("google", "gemini-3.1-flash-image", **{"/interactions": answer("image")})
    _, files, _ = api_server.google(task(tmp_path, "image", {"prompt": "by a fire", "width": 1088, "height": 1920}, {"reference": photo}))
    sent = calls[0]["data"]
    assert sent["response_format"] == {"type": "image", "mime_type": "image/png", "image_size": "2K", "aspect_ratio": "9:16"}
    assert [x["type"] for x in sent["input"]] == ["image", "text"] and files == [("image.png", "image")]
    calls = use("google", "gemini-omni-1.2-flash", **{"/interactions": answer("video")})
    _, files, _ = api_server.google(task(tmp_path, "video", {"prompt": "sparks fly", "width": 1080, "height": 1920, "duration": 4.2},
                                         {"start_image": photo}))
    assert calls[0]["data"]["response_format"] == {"type": "video", "aspect_ratio": "9:16", "resolution": "1080p", "duration": "4s"}
    assert files == [("video.mp4", "video")]


def test_fal_and_replicate_fill_the_models_own_input(tmp_path, provider):
    use, answers = provider
    photo = tmp_path / "tube.png"
    photo.write_bytes(b"png")
    spec = lambda props: {"paths": {"/fal-ai/some/edit": {"post": {"requestBody": {"content": {"application/json": {   # noqa: E731
        "schema": {"$ref": "#/components/schemas/In"}}}}}}}, "components": {"schemas": {"In": {"properties": props}}}}
    queue = {"queue.fal.run/fal-ai/some/edit": {"status_url": "https://queue.fal.run/x/status", "response_url": "https://queue.fal.run/x/result"},
             "/x/status": {"status": "COMPLETED"}, "/x/result": {"images": [{"url": "https://cdn.example/out.jpg"}], "prompt": "p"},
             "cdn.example": b"jpeg"}
    calls = use("fal", "fal-ai/some/edit", **{"openapi.json": spec({"prompt": {}, "image_urls": {"type": "array"}, "image_size": {}, "seed": {}}), **queue})
    _, files, _ = api_server.any_model(task(tmp_path, "image", {"prompt": "by a fire", "width": 1088, "height": 1920, "negative": "blur"},
                                            {"reference": photo}))
    sent = next(c["data"] for c in calls if c["method"] == "POST")
    assert sent["prompt"] == "by a fire" and sent["image_size"] == {"width": 1088, "height": 1920} and sent["seed"] == 1
    assert sent["image_urls"][0].startswith("data:image/png;base64,") and "negative_prompt" not in sent
    assert files == [("image.jpg", "image")]
    # a model without an input for a picture cannot make one from a reference
    use("fal", "fal-ai/some/edit", **{"openapi.json": spec({"prompt": {}}), **queue})
    with pytest.raises(api_server.JobError) as bad:
        api_server.any_model(task(tmp_path, "image", {"prompt": "x", "width": 64, "height": 64}, {"reference": photo}))
    assert bad.value.code == "image_edit_unsupported"

    props = {"prompt": {}, "start_image": {"type": "string"}, "aspect_ratio": {"enum": ["16:9", "9:16", "1:1"]}, "duration": {"enum": [5, 10]}}
    calls = use("replicate", "maker/video-model", **{
        "/v1/models/maker/video-model/predictions": {"id": "p1", "urls": {"get": "https://api.replicate.com/v1/predictions/p1"}},
        "/v1/models/maker/video-model": {"latest_version": {"openapi_schema": {"components": {"schemas": {"Input": {"properties": props}}}}}},
        "/v1/predictions/p1": {"status": "succeeded", "output": ["https://replicate.delivery/a/out.mp4"]},
        "replicate.delivery": b"mp4"})
    _, files, _ = api_server.any_model(task(tmp_path, "video", {"prompt": "sparks", "width": 1080, "height": 1920, "duration": 6.3, "fps": 24},
                                            {"start_image": photo}))
    sent = next(c["data"] for c in calls if c["method"] == "POST")["input"]
    assert sent["aspect_ratio"] == "9:16" and sent["duration"] == 10 and sent["start_image"].startswith("data:image/png")
    assert files == [("video.mp4", "video")]
