"""Installer: resumable verified download, own environment per module, licence gate, own endpoint."""
import asyncio
import hashlib
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from addmixer.core import Core
from addmixer.download import download
from addmixer.errors import AppError
from addmixer.gpu import Device

DATA = os.urandom(3_000_000)
SHA = hashlib.sha256(DATA).hexdigest()


class Files(BaseHTTPRequestHandler):
    cut_after = None  # bytes after which the connection is dropped once
    requests: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        start = int(rng.split("=")[1].rstrip("-")) if rng else 0
        Files.requests.append(start)
        body = DATA[start:]
        self.send_response(206 if rng else 200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if Files.cut_after is not None:
            n, Files.cut_after = Files.cut_after, None
            self.wfile.write(body[:n])
            self.wfile.flush()
            self.connection.close()
            return
        self.wfile.write(body)


@pytest.fixture()
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Files)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Files.requests, Files.cut_after = [], None
    yield f"http://127.0.0.1:{srv.server_address[1]}/w.bin"
    srv.shutdown()


def test_download_resumes_and_verifies(tmp_path: Path, server):
    dest = tmp_path / "w.bin"
    Files.cut_after = 1_200_000
    with pytest.raises(AppError) as e:
        asyncio.run(download(server, dest, sha256=SHA, size=len(DATA)))
    assert e.value.code == "download_interrupted" and not dest.exists()
    kept = (tmp_path / "w.bin.part").stat().st_size
    assert 0 < kept < len(DATA)
    asyncio.run(download(server, dest, sha256=SHA, size=len(DATA)))
    assert dest.read_bytes() == DATA and Files.requests == [0, kept]  # second request continued, not restarted
    asyncio.run(download(server, dest, sha256=SHA, size=len(DATA)))
    assert len(Files.requests) == 2  # already there and correct: nothing fetched


def test_download_rejects_wrong_checksum(tmp_path: Path, server):
    with pytest.raises(AppError) as e:
        asyncio.run(download(server, tmp_path / "w.bin", sha256="0" * 64, size=len(DATA)))
    assert e.value.code == "checksum_mismatch"
    assert not (tmp_path / "w.bin").exists() and not (tmp_path / "w.bin.part").exists()


MANIFEST = """
id: envtest
name: Environment test
roles: [image]
environment:
  python: "3.11"
  packages: ["iniconfig==2.0.0"]
weights:
  - {{url: "{url}", path: "sub/w.bin", size_bytes: {size}, sha256: "{sha}"}}
license: {{name: Test licence, file: LICENSE.txt, commercial_use: false}}
requirements: {{gpus: [9000, 5000]}}
start:
  command: ["{{python}}", "{{module_dir}}/server.py", "--port", "{{port}}", "--weights", "{{weights_dir}}"]
test: {{role: image, params: {{}}}}
"""

SERVER = '''
import argparse, json, sys, os, pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import iniconfig  # only exists in this module's own environment
from importlib.metadata import version
ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int); ap.add_argument("--weights"); a = ap.parse_args()
INFO = {"python": sys.version_info[:2], "iniconfig": version("iniconfig"), "cuda": os.environ.get("CUDA_VISIBLE_DEVICES"),
        "weights": (pathlib.Path(a.weights) / "sub/w.bin").stat().st_size}
class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def out(self, o):
        b = json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path == "/v1/status": return self.out({"loaded": True, "state": "ready"})
        if self.path == "/v1/capabilities": return self.out({"roles": ["image"], "capabilities": {"image": {"x": 1}}})
        self.out({"id": "j", "state": "done", "progress": 1, "message": "", "error": None,
                  "result": {"data": INFO, "files": [], "meta": INFO}})
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0)); self.out({"job_id": "j", "loaded": True})
    def do_DELETE(self): self.out({})
ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
'''


def test_install_own_environment_weights_licence_multi_gpu(tmp_path: Path, server):
    mod = tmp_path / "mods" / "envtest"
    mod.mkdir(parents=True)
    (mod / "manifest.yaml").write_text(MANIFEST.format(url=server, size=len(DATA), sha=SHA))
    (mod / "server.py").write_text(SERVER)
    (mod / "LICENSE.txt").write_text("Research only.")

    async def go():
        core = Core(home=tmp_path / "home", module_dirs=[tmp_path / "mods"],
                    devices=[Device(0, "small", 6000), Device(1, "big", 12000)])
        try:
            assert core.registry.problems == []
            info = core.registry.modules["envtest"]
            plan = core.installer.plan(info)
            assert plan["license_text"] == "Research only." and plan["installed"] is False
            with pytest.raises(AppError) as e:
                core.module_for("image")  # not installed -> cannot be active
            assert e.value.code == "no_module_for_role"

            job = core.install_module("envtest", accept_license=False, weights_path=None, verify_existing=True)
            await job.task
            assert job.state == "failed" and job.error["code"] == "license_not_accepted"

            job = core.install_module("envtest", accept_license=True, weights_path=None, verify_existing=True)
            await job.task
            assert job.state == "done", job.error
            st = core.installer.state(info)
            assert st["weights_source"] == "download" and st["license"]["name"] == "Test licence"
            assert Path(st["python"]).is_file() and "envs" in st["python"]

            job = core.test_module("envtest")
            await job.task
            assert job.state == "done", job.error
            meta = job.result["meta"]
            assert meta["python"] == [3, 11] and meta["iniconfig"] == "2.0.0" and meta["weights"] == len(DATA)
            assert meta["cuda"] == "1,0"  # bigger part on the bigger card, in the order of the declared parts
            assert core.gpu.devices[0].loaded == {"envtest": 5000} and core.gpu.devices[1].loaded == {"envtest": 9000}

            # "I already have the weights": wrong folder is refused, right folder is checked and used in place
            await core.uninstall_module("envtest", delete_weights=False)
            job = core.install_module("envtest", True, str(tmp_path), True)
            await job.task
            assert job.error["code"] == "weights_missing"
            job = core.install_module("envtest", True, st["weights_dir"], True)
            await job.task
            assert job.state == "done" and core.installer.state(info)["weights_source"] == "existing"
            await core.uninstall_module("envtest", delete_weights=True)
            assert Path(st["weights_dir"], "sub/w.bin").is_file()  # the user's own weights are never deleted

            # own HTTP endpoint: the same server, registered by address only
            job = core.install_module("envtest", True, st["weights_dir"], False)
            await job.task
            await (j := core.test_module("envtest")).task
            port = core.runner.running("envtest").port
            entry = await core.add_endpoint("My server", f"http://127.0.0.1:{port}")
            assert entry["roles"] == ["image"]
            core.set_active("image", entry["id"])
            assert core.module_for("image").endpoint.endswith(str(port))
            core.save_profile("fast")
            core.set_active("image", "envtest")
            core.apply_profile("fast")
            assert core.module_for("image").manifest.id == entry["id"]
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_openai_and_ollama_endpoints(tmp_path):
    """Own endpoint in the OpenAI and the Ollama format: a local translator module serves the role LLM."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = {}

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body: bytes, ctype="application/json", status=200):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/v1/models":
                if self.headers.get("Authorization") != "Bearer secret":
                    return self._send(b"{}", status=401)
                return self._send(json.dumps({"data": [{"id": "m-one"}]}).encode())
            if self.path == "/api/tags":
                return self._send(json.dumps({"models": [{"name": "o-one"}, {"name": "o-two"}]}).encode())
            self._send(b"{}", status=404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/v1/chat/completions":
                seen["openai"] = body
                if body.get("response_format", {}).get("type") == "json_schema":
                    return self._send(b'{"error":"json_schema is not supported"}', status=400)
                text = 'Sure:\n```json\n{"name": "bike"}\n```'
                out = "".join(f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in (text[:9], text[9:]))
                return self._send((out + "data: [DONE]\n\n").encode(), "text/event-stream")
            if self.path == "/api/show":
                return self._send(json.dumps({"capabilities": ["completion", "vision"]}).encode())
            if self.path == "/api/generate":
                return self._send(b"{}")
            if self.path == "/api/chat":
                seen["ollama"] = body
                lines = [{"message": {"content": '{"name": '}}, {"message": {"content": '"bike"}'}, "done": True}]
                return self._send("".join(json.dumps(x) + "\n" for x in lines).encode(), "application/x-ndjson")
            self._send(b"{}", status=404)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}

    async def go():
        from addmixer.errors import AppError
        core = Core(home=tmp_path / "home")
        try:
            with pytest.raises(AppError) as bad:
                await core.add_endpoint("x", base, kind="openai", model="m-one", api_key="wrong")
            assert bad.value.code == "endpoint_unauthorized"
            with pytest.raises(AppError) as bad:
                await core.add_endpoint("x", base, kind="ollama")  # two models: the user has to choose
            assert bad.value.code == "endpoint_model_required"

            oa = await core.add_endpoint("Cloud", base, kind="openai", api_key="secret")  # only model, /v1 found
            assert oa["url"] == base + "/v1" and oa["model"] == "m-one" and oa["roles"] == ["llm"] and "api_key" not in oa
            ol = await core.add_endpoint("", base, kind="ollama", model="o-two")
            assert ol["roles"] == ["llm", "vision"] and ol["name"] == "o-two"  # vision read from the server

            for entry, key in ((oa, "openai"), (ol, "ollama")):
                mp = await core.runner.start(core.registry.modules[entry["id"]], [])
                assert (await mp.http.post("/v1/load", timeout=30)).status_code == 200
                r = await mp.http.post("/v1/jobs", json={"role": "llm", "function": "generate", "files": {},
                                                         "params": {"instruction": "Name it", "schema": schema, "seed": 1}})
                job_id = r.json()["job_id"]
                for _ in range(100):
                    st = (await mp.http.get(f"/v1/jobs/{job_id}")).json()
                    if st["state"] in ("done", "failed"):
                        break
                    await asyncio.sleep(0.05)
                assert st["state"] == "done", st
                assert st["result"]["data"] == {"name": "bike"}
                assert seen[key]["model"] == entry["model"]
            assert seen["openai"]["response_format"] == {"type": "json_object"}  # fell back from json_schema
            assert seen["ollama"]["format"] == schema
            assert "secret" not in " ".join(core.runner.running(oa["id"]).proc.args)  # key goes through the environment

            await core.uninstall_module(oa["id"], delete_weights=False)
            assert oa["id"] not in core.registry.modules and core.runner.running(oa["id"]) is None
        finally:
            await core.shutdown()
            server.shutdown()
    asyncio.run(go())


def test_variants_keep_their_own_cards(tmp_path, monkeypatch):
    """An engine with several configurations: one entry per file, each on the cards named in the file."""
    import json
    folder = tmp_path / "engine"
    folder.mkdir()
    (folder / "strata-a.json").write_text(json.dumps({"model_name": "model-a", "gpu": 0}))
    (folder / "strata-b.json").write_text(json.dumps({"model_name": "model-b", "gpu": [0, 1]}))
    (folder / "strata-b.shared-settings.json").write_text("{}")

    async def go():
        core = Core(home=tmp_path / "home", devices=[Device(i, f"gpu{i}", mb) for i, mb in enumerate((24000, 20000, 12000))])
        try:
            core.update_settings({"module_folders": {"strata": str(folder)}})
            core.registry.scan()
            ids = sorted(m for m in core.registry.modules if m.startswith("strata"))
            assert ids == ["strata_strata_a", "strata_strata_b"]
            a, b = (core.registry.modules[i] for i in ids)
            assert a.manifest.name == "Strata: model-a" and str(folder / "strata-a.json") in a.manifest.start.command
            assert [(d.index, need) for d, need in core.gpu.choose(a)] == [(0, 24000)]
            assert [(d.index, need) for d, need in core.gpu.choose(b)] == [(0, 24000), (1, 20000)]
            assert core.installer.installed(a)  # the engine's own setup installed it; nothing to do here
            core.set_active("llm", "strata_strata_b")
            core.set_active("vision", "strata_strata_a")
            # the user's choice of cards wins over the file; the first chosen card is the main one
            await core.set_module_gpus("strata_strata_a", [2, 1])
            a = core.registry.modules["strata_strata_a"]
            assert [(d.index, need) for d, need in core.gpu.choose(a)] == [(2, 12000), (1, 20000)]
            with pytest.raises(AppError):
                await core.set_module_gpus("strata_strata_a", [7])
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_ace_step_module_against_its_api(tmp_path):
    """The ACE-Step module starts ACE-Step's own server on load, sends a task through its documented API,
    fetches the audio, and stops the server on unload. ACE-Step itself is replaced by a small stand-in."""
    import json
    import sys
    import wave
    folder = tmp_path / "ACE-Step"
    (folder / "acestep").mkdir(parents=True)
    (folder / ".venv" / "bin").mkdir(parents=True)
    (folder / ".venv" / "bin" / "python").symlink_to(sys.executable)
    with wave.open(str(folder / "out.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\0\0" * 8000)
    (folder / "acestep" / "api_server.py").write_text('''
import argparse, json, os
from http.server import BaseHTTPRequestHandler, HTTPServer
ap = argparse.ArgumentParser(); ap.add_argument("--host"); ap.add_argument("--port", type=int); a = ap.parse_args()
open("pid", "w").write(str(os.getpid()))
class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def send(self, body, kind="application/json"):
        self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path == "/health": return self.send(json.dumps({"data": {"status": "ok"}}).encode())
        if self.path.startswith("/v1/audio"): return self.send(open("out.wav", "rb").read(), "audio/wav")
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/release_task":
            open("seen.json", "w").write(json.dumps({**body, "init_llm": os.environ.get("ACESTEP_INIT_LLM")}))
            return self.send(json.dumps({"data": {"task_id": "t1", "status": "queued"}}).encode())
        result = json.dumps([{"file": "/v1/audio?path=x.wav", "status": 1, "metas": {"bpm": 96, "keyscale": "C major"}, "dit_model": "turbo"}])
        self.send(json.dumps({"data": [{"task_id": "t1", "status": 1, "result": result}]}).encode())
HTTPServer((a.host, a.port), H).serve_forever()
''')

    async def go():
        core = Core(home=tmp_path / "home")
        try:
            job = core.install_module("ace_step", True, None, False, {"acestep_dir": str(folder), "steps": "8"})
            await job.task
            assert job.state == "done", job.error
            job = core.test_module("ace_step")
            await job.task
            assert job.state == "done", job.error
            seen = json.loads((folder / "seen.json").read_text())
            assert seen["lyrics"] == "[Instrumental]" and seen["audio_duration"] == 10 and seen["thinking"] is False
            assert seen["inference_steps"] == 8 and seen["init_llm"] == "false" and seen["use_random_seed"] is False
            pid = int((folder / "pid").read_text())
            os.kill(pid, 0)                          # the stand-in server is running while the model is loaded
            await core.gpu.unload("ace_step")       # frees the card: ACE-Step's server is stopped
            await asyncio.sleep(1.0)
            try:
                os.kill(pid, 0)
                raise AssertionError("ACE-Step's server is still running after the card was freed")
            except ProcessLookupError:
                pass
        finally:
            await core.shutdown()
    asyncio.run(go())
