"""add-mixer module: a language model behind an OpenAI-compatible server (roles: llm, optionally vision).

Used by "own HTTP endpoint" when the user points the program at a server that speaks the
OpenAI chat format (llama.cpp server, vLLM, LM Studio, a hosted API). This process only translates
the module contract into that format; it starts nothing and loads no model.
The API key comes in the ADDMIXER_API_KEY environment variable, never on the command line.
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contract import JobError, Module, serve  # noqa: E402

state: dict = {}


def call(path: str, body: dict | None = None, timeout: float = 600):
    headers = {"Content-Type": "application/json"}
    if state.get("key"):
        headers["Authorization"] = "Bearer " + state["key"]
    req = urllib.request.Request(state["base"] + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:400]
        code = {401: "endpoint_unauthorized", 403: "endpoint_unauthorized", 404: "model_not_found"}.get(e.code, "module_error")
        err = JobError(code, f"Server answered {e.code}: {detail}")
        err.status = e.code
        raise err from e
    except urllib.error.URLError as e:
        raise JobError("module_unreachable", f"The server is not responding: {e.reason}") from e


def parse_json(content: str):
    """Servers without structured output often wrap JSON in a code fence or add a sentence around it."""
    text = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def run(task):
    p = task.params
    schema = p.get("schema")
    if task.role == "vision":
        path = task.input("image")
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        url = f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()
        text = str(p.get("question") or "Describe the image.")
        content = [{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": url}}]
    else:
        text = str(p.get("instruction") or "")
        if p.get("data") is not None:
            text += "\n\nDATA:\n" + (p["data"] if isinstance(p["data"], str) else json.dumps(p["data"], ensure_ascii=False, indent=2))
        content = text
    if schema:
        suffix = "\n\nAnswer with JSON only, matching this JSON Schema:\n" + json.dumps(schema, ensure_ascii=False)
        if isinstance(content, str):
            content += suffix
        else:
            content[0]["text"] += suffix
    body = {"model": state["model"], "messages": [{"role": "user", "content": content}], "stream": True}
    if not state["hosted"]:   # providers' APIs differ in the extra fields they accept
        body["seed"] = int(p["seed"]) % 2**31
    if p.get("temperature") is not None:
        body["temperature"] = float(p["temperature"])
    # Structured output differs between servers: try the strict form first, then weaker ones.
    formats = [{"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}},
               {"type": "json_object"}, None] if schema else [None]
    resp = None
    for i, fmt in enumerate(formats):
        attempt = {**body, **({"response_format": fmt} if fmt else {})}
        try:
            resp = call("/chat/completions", attempt)
            break
        except JobError as e:
            if getattr(e, "status", None) not in (400, 422) or i == len(formats) - 1:
                raise
    parts, n = [], 0
    expected = int(p.get("expected_tokens", 1500))
    with resp:
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            chunk = json.loads(payload)
            if chunk.get("error"):
                raise JobError("module_error", f"Server: {chunk['error']}")
            for choice in chunk.get("choices") or []:
                parts.append((choice.get("delta") or {}).get("content") or "")
            n += 1
            task.progress(min(0.95, n / expected), f"{n} tokens")  # raises when cancelled -> connection closes
    content = "".join(parts).strip()
    if schema:
        try:
            data = parse_json(content)
        except ValueError as e:
            raise JobError("invalid_response", f"The model did not return valid JSON: {content[:200]}") from e
    else:
        data = {"text": re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()}
    return data, [], {"endpoint_model": state["model"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--url", required=True, help="base address, the one that has /chat/completions under it")
    ap.add_argument("--model", required=True)
    ap.add_argument("--roles", default="llm")
    ap.add_argument("--hosted", action="store_true", help="a provider's API, not the user's own server")
    a = ap.parse_args()
    state.update(base=a.url.rstrip("/"), model=a.model, key=os.environ.get("ADDMIXER_API_KEY", ""), hosted=a.hosted)
    roles = a.roles.split(",")
    caps = {"llm": {"schema": True}, "vision": {"video_frames": False}}
    nothing = lambda: None  # noqa: E731  the server manages its own memory
    serve(Module(a.id, "1.0.0", a.model, roles, {r: caps.get(r, {}) for r in roles}, nothing, nothing, run), a.port)


if __name__ == "__main__":
    main()
