# Writing a module

A module connects one model to add-mixer. It is a folder with a `manifest.yaml` and a small server that speaks the
module contract over HTTP. The program never calls a model directly and knows no model by name: it only knows
roles (`llm`, `vision`, `transcription`, `image`, `background_removal`, `video`, `tts`, `music`, `upscale`) and the
capabilities a module reports. Replacing a model means adding a module; no code of the program changes.

Put the folder in `modules/` of the program or in `modules/` of the user data folder. It shows up in the model
manager after a restart. The manifest is checked against the schema in `core/addmixer/registry.py`.

## The manifest

```yaml
id: my_image_model              # letters, digits, underscore; unique
name: My image model
version: 1.0.0
roles: [image]                  # one module may serve several roles
environment:
  python: "3.11"                # the installer makes a separate environment for every module
  torch:
    packages: [torch==2.11.0]
    index_url: https://download.pytorch.org/whl/cu128
  packages: [diffusers==0.31.0] # pinned versions
weights:                        # official sources only; every file with its size and SHA-256
  - url: https://…/model.safetensors
    path: model.safetensors
    size_bytes: 123
    sha256: …
license:                        # shown for acceptance before anything is downloaded
  name: Apache-2.0
  url: https://…
  commercial_use: true
requirements:
  vram_mb: 16000                # or `gpus: [20000, 12000]` for a model that needs several cards
  disk_mb: 40000
questions: []                   # what the installer asks the user before installing
start:
  command: ["{python}", "{module_dir}/server.py", "--port", "{port}", "--weights", "{weights_dir}"]
  startup_timeout_s: 120
test:                           # the job the installer runs to check the installation
  role: image
  params: {prompt: "test", width: 512, height: 512}
capabilities: {max_resolution: 2048, min_side: 512, side_multiple: 32, image_edit: true, lora: false}
prompt_profile:                 # how prompts for this model are written
  style: description
  language: en
  negative: "text, watermark, low quality"     # negative prompt of a generated picture (leave out if the model takes none)
  edit_negative: "watermark, low quality"      # negative prompt of a picture made from a reference
  edit_rules:                                  # how the scenery for a reference picture is written for this model
  - "Name the thing from the picture, then the place, the light and the framing."
  max_words: 200
```

`modules/qwen_image_21/manifest.yaml` is a complete example with weights; `modules/voxcpm2/manifest.yaml` is a shorter
one, with a prompt profile that tells the script how to write for the model.

## The server

`modules/_common/contract.py` implements the whole contract with the standard library. A module creates a `Module`
with three functions and calls `serve`:

- `load()` puts the model into memory,
- `unload()` frees it,
- `run(task)` does one job: reads `task.params` and input files (`task.input(name)`), reports
  `task.progress(fraction, message)`, writes its result files into `task.out_dir` and returns the result's
  data, the list of files and its metadata (see `modules/birefnet/server.py`).

A failure the user should understand is raised as `JobError(code, message)`.

## The contract

| Address | Meaning |
|---|---|
| `GET /v1/status` | state of the module, whether the model is in memory |
| `GET /v1/capabilities` | roles and capabilities |
| `POST /v1/load`, `POST /v1/unload` | load the model, free the memory |
| `POST /v1/files` | upload an input file |
| `POST /v1/jobs` | accept a job (role, function, parameters, files) |
| `GET /v1/jobs/{id}` | progress, the result with its metadata, or an error with a code |
| `POST /v1/jobs/{id}/cancel` | cancel |
| `GET /v1/jobs/{id}/files/{name}` | download a result file |

Files travel over HTTP and not through a shared folder, so a module may also run on another computer: the model
manager accepts the address of a running server ("own HTTP endpoint"), also in the OpenAI and Ollama formats for
the `llm` and `vision` roles.
