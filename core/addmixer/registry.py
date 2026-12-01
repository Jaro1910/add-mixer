"""Module registry: every folder with a manifest.yaml is a module (SPEC 4)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import yaml
from pydantic import BaseModel, ValidationError

from .flows import ROLES


class Torch(BaseModel):
    packages: list[str]            # e.g. ["torch==2.11.0", "torchvision==0.26.0"]
    index_url: str | None = None   # CUDA variant, e.g. https://download.pytorch.org/whl/cu128


class Environment(BaseModel):
    python: str | None = None
    torch: Torch | None = None
    packages: list[str] = []

    @property
    def needed(self) -> bool:
        return bool(self.torch or self.packages)


class Weight(BaseModel):
    url: str                       # official source only
    path: str                      # file name inside the module's weights folder
    size_bytes: int | None = None
    sha256: str | None = None


class License(BaseModel):
    name: str
    url: str | None = None
    file: str | None = None        # text shown for acceptance, relative to the module folder
    commercial_use: bool | None = None
    note: dict[str, str] = {}      # what the licence covers, shown next to it (e.g. weights only, not the results)


class Requirements(BaseModel):
    vram_mb: int = 0
    gpus: list[int] | None = None  # model split over several cards: MB needed on each
    whole_gpus: list[int] | None = None  # cards (numbered like nvidia-smi) the model's own configuration
    #                                      puts it on; it takes each of them entirely
    disk_mb: int = 0

    @property
    def parts(self) -> list[int]:
        return list(self.gpus) if self.gpus else [self.vram_mb]


class Start(BaseModel):
    command: list[str]
    env: dict[str, str] = {}
    startup_timeout_s: float = 60


class Variants(BaseModel):
    """One module entry per configuration file of an external engine (the engine's own setup made them).
    `{variant}` and `{variant_folder}` in the start command are replaced with the file and the folder."""
    folder: str                    # default place; the user can point it elsewhere (setting module_folders)
    pattern: str
    exclude: list[str] = []
    name_key: str | None = None    # key in the JSON file with the model's name
    gpus_key: str | None = None    # key in the JSON file with the card number(s) the configuration uses


class Prepare(BaseModel):
    """Extra install step run after the environment is ready, e.g. fetching a model with an external tool.
    It prints "PROGRESS <0..1> <text>" lines and must do nothing when there is nothing to do."""
    command: list[str]


class Manifest(BaseModel):
    id: str
    name: str
    version: str = "0.0.0"
    roles: list[str]
    environment: Environment = Environment()
    weights: list[Weight] = []
    license: License | None = None
    requirements: Requirements = Requirements()
    questions: list[dict[str, Any]] = []
    prepare: Prepare | None = None
    variants: Variants | None = None
    start: Start
    test: dict[str, Any] | None = None
    capabilities: dict[str, Any] = {}
    prompt_profile: dict[str, Any] = {}

    @property
    def needs_install(self) -> bool:
        return self.environment.needed or bool(self.weights) or self.license is not None or self.prepare is not None


class ModuleInfo(BaseModel):
    manifest: Manifest
    dir: str
    endpoint: str | None = None  # set for "own HTTP endpoint": the model itself is run by the user, not by us
    endpoint_kind: str = "addmixer"   # addmixer (speaks the contract itself) | openai | ollama | api (a provider's API)
    endpoint_model: str | None = None
    gpu_choice: bool = False          # the user picks the cards for this model (requirements.whole_gpus)


BRIDGES = Path(__file__).resolve().parents[2] / "modules" / "_common"


def api_providers() -> dict:
    """Providers whose API can serve a role, with what the program knows about writing for them."""
    import json
    return json.loads((BRIDGES / "api_providers.json").read_text(encoding="utf-8"))


class Registry:
    def __init__(self, dirs: list[Path], endpoints_file: Path | None = None,
                 folders: Callable[[], dict[str, str]] | None = None,
                 gpus: Callable[[], dict[str, list[int]]] | None = None):
        self.dirs = dirs
        self.folders = folders or (lambda: {})
        self.gpus = gpus or (lambda: {})  # the user's choice of cards per entry; default: the configuration file's
        self.endpoints_file = endpoints_file
        self.modules: dict[str, ModuleInfo] = {}
        self.problems: list[dict] = []
        self.scan()

    def scan(self) -> None:
        self.modules, self.problems = {}, []
        for base in self.dirs:
            if not base.is_dir():
                continue
            for path in sorted(base.glob("*/manifest.yaml")):
                try:
                    manifest = Manifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
                    unknown = [r for r in manifest.roles if r not in ROLES]
                    if unknown:
                        raise ValueError(f"unknown roles: {unknown}")
                    if manifest.id in self.modules:
                        raise ValueError(f"duplicate module id '{manifest.id}'")
                except (ValidationError, ValueError, yaml.YAMLError) as e:
                    self.problems.append({"path": str(path), "detail": str(e)})
                    continue
                if manifest.variants:
                    for variant in self._variants(manifest):
                        self.modules[variant.id] = ModuleInfo(manifest=variant, dir=str(path.parent), gpu_choice=True)
                    continue
                self.modules[manifest.id] = ModuleInfo(manifest=manifest, dir=str(path.parent))

        if self.endpoints_file and self.endpoints_file.is_file():
            import json
            bridges = BRIDGES
            for e in json.loads(self.endpoints_file.read_text(encoding="utf-8")):
                kind = e.get("kind", "addmixer")
                if kind == "api":
                    self._api_entry(e)
                    continue
                # A server in the OpenAI or Ollama format gets a small local translator that speaks the contract.
                if kind == "openai":
                    start = Start(command=["{python}", str(bridges / "openai_server.py"), "--port", "{port}",
                                           "--id", e["id"], "--url", e["url"], "--model", e["model"],
                                           "--roles", ",".join(e["roles"])],
                                  env={"ADDMIXER_API_KEY": e.get("api_key", "")})
                elif kind == "ollama":
                    start = Start(command=["{python}", str(bridges / "ollama_server.py"), "--port", "{port}",
                                           "--id", e["id"], "--external-url", e["url"], "--model", e["model"],
                                           "--roles", ",".join(e["roles"])])
                else:
                    start = Start(command=[])
                manifest = Manifest(id=e["id"], name=e["name"], roles=e["roles"], start=start,
                                    requirements=Requirements(vram_mb=e.get("vram_mb", 0)),
                                    capabilities=e.get("capabilities", {}),
                                    test={"role": "llm", "params": {
                                        "instruction": "Reply with one short sentence: what is a bicycle?",
                                        "expected_tokens": 40}} if start.command else None)
                self.modules[manifest.id] = ModuleInfo(manifest=manifest, dir=str(bridges) if start.command else "",
                                                       endpoint=e["url"], endpoint_kind=kind, endpoint_model=e.get("model"))

    def _api_entry(self, e: dict) -> None:
        """A role served by a provider's API: a small local translator speaks the contract for it."""
        import json
        role = e["roles"][0]
        spec = api_providers().get(role) or {}
        provider = next((x for x in spec.get("providers") or [] if x["id"] == e["provider"]), None)
        if provider is None:
            self.problems.append({"path": str(self.endpoints_file), "detail": f"unknown provider '{e['provider']}' for {role}"})
            return
        capabilities = {**(spec.get("capabilities") or {}), **(provider.get("capabilities") or {})}
        if provider.get("url"):   # chat in the OpenAI format
            command = ["{python}", str(BRIDGES / "openai_server.py"), "--port", "{port}", "--id", e["id"], "--url",
                       provider["url"], "--model", e["model"], "--roles", role, "--hosted"]
        else:
            command = ["{python}", str(BRIDGES / "api_server.py"), "--port", "{port}", "--id", e["id"], "--provider",
                       provider["id"], "--role", role, "--model", e["model"], "--capabilities",
                       json.dumps(capabilities).replace("{", "{{").replace("}", "}}")]   # the runner fills {names} in
        manifest = Manifest(
            id=e["id"], name=f"{provider['name']}: {e['model']}", roles=[role], capabilities=capabilities,
            start=Start(command=command, env={"ADDMIXER_API_KEY": e.get("api_key", "")}),
            prompt_profile={**(spec.get("prompt_profile") or {}), **(provider.get("prompt_profile") or {})},
            test={"role": "llm", "params": {"instruction": "Reply with one short sentence: what is a bicycle?",
                                            "expected_tokens": 40}} if role == "llm" else None)
        self.modules[manifest.id] = ModuleInfo(manifest=manifest, dir=str(BRIDGES), endpoint=provider["name"],
                                               endpoint_kind="api", endpoint_model=e["model"])

    def _variants(self, base: Manifest) -> list[Manifest]:
        import fnmatch
        import json
        import re
        v = base.variants
        folder = Path(self.folders().get(base.id) or v.folder).expanduser()
        out = []
        for file in sorted(folder.glob(v.pattern)) if folder.is_dir() else []:
            if any(fnmatch.fnmatch(file.name, x) for x in v.exclude):
                continue
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                self.problems.append({"path": str(file), "detail": str(e)})
                continue
            gpus = data.get(v.gpus_key) if v.gpus_key else None
            gpus = [gpus] if isinstance(gpus, int) else gpus if isinstance(gpus, list) else None
            new_id = f"{base.id}_" + re.sub(r"[^a-z0-9]+", "_", file.stem.lower()).strip("_")
            gpus = self.gpus().get(new_id) or gpus or [0]
            fill = lambda text: text.replace("{variant}", str(file)).replace("{variant_folder}", str(folder))  # noqa: E731
            out.append(base.model_copy(update={
                "id": new_id,
                "name": f"{base.name}: {data.get(v.name_key) if v.name_key and data.get(v.name_key) else file.stem}",
                "variants": None,
                "requirements": base.requirements.model_copy(update={"whole_gpus": gpus}),
                "start": base.start.model_copy(update={"command": [fill(c) for c in base.start.command]}),
            }))
        return out

    def for_role(self, role: str) -> list[ModuleInfo]:
        return [m for m in self.modules.values() if role in m.manifest.roles]
