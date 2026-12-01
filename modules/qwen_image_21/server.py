"""add-mixer module: Qwen-Image 2.1 (role: image). Text-to-image and editing from a reference image."""
from __future__ import annotations

import argparse
import gc
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_common"))
from contract import JobError, Module, serve  # noqa: E402

MIN_SIDE, MAX_SIDE, MULTIPLE = 512, 1792, 32
TILE_ABOVE = 1024  # longer side above this: the VAE decodes in tiles (less memory)
VAE_TILE = dict(tile_sample_min_height=512, tile_sample_min_width=512,
                tile_sample_stride_height=384, tile_sample_stride_width=384)

state: dict = {}


def load() -> None:
    import torch
    from diffusers import QwenImage21Pipeline

    count = torch.cuda.device_count()
    if count == 0:
        raise JobError("no_gpu", "This model needs a CUDA GPU")
    if count >= 2:
        # Placement only: text encoder on one card, transformer and VAE on the other.
        pipe = QwenImage21Pipeline.from_pretrained(state["weights"], torch_dtype=torch.bfloat16,
                                                   device_map="balanced", max_memory={0: "18GB", 1: "22GB"})
    else:
        pipe = QwenImage21Pipeline.from_pretrained(state["weights"], torch_dtype=torch.bfloat16)
        pipe.enable_model_cpu_offload()  # one card: parts take turns on it (slower)
    state["pipe"], state["torch"] = pipe, torch


def unload() -> None:
    torch = state.pop("torch", None)
    state.pop("pipe", None)
    gc.collect()
    if torch is not None:
        for i in range(torch.cuda.device_count()):
            with torch.cuda.device(i):
                torch.cuda.empty_cache()


def run(task):
    from PIL import Image

    torch, pipe, p = state["torch"], state["pipe"], task.params
    width, height = int(p.get("width", 1024)), int(p.get("height", 1024))
    for side in (width, height):
        if side < MIN_SIDE or side > MAX_SIDE or side % MULTIPLE:
            raise JobError("unsupported_size", f"{width}x{height}: each side must be {MIN_SIDE}-{MAX_SIDE} "
                                               f"and divisible by {MULTIPLE}")
    steps = int(p.get("steps", 25))
    extra = {}
    reference = task.input("reference", required=False)
    if reference is not None:
        extra["image"] = Image.open(reference).convert("RGB")

    def on_step(_pipe, step, _timestep, kwargs):
        task.progress((step + 1) / (steps + 1), f"step {step + 1}/{steps}")  # raises when cancelled
        return kwargs

    if max(width, height) > TILE_ABOVE:
        pipe.vae.enable_tiling(**VAE_TILE)
    else:
        pipe.vae.disable_tiling()
    try:
        image = pipe(
            prompt=str(p.get("prompt", "")),
            negative_prompt=str(p.get("negative") or " ") or " ",  # an empty string would switch true CFG off
            true_cfg_scale=float(p.get("true_cfg_scale", 4.0)),
            width=width, height=height, num_inference_steps=steps,
            generator=torch.Generator("cuda").manual_seed(int(p["seed"])),
            use_kv_cache=False, callback_on_step_end=on_step, **extra,
        ).images[0]
    finally:
        gc.collect()
        for i in range(torch.cuda.device_count()):
            with torch.cuda.device(i):
                torch.cuda.empty_cache()
    image.save(task.out_dir / "image.png")
    return ({"width": width, "height": height, "steps": steps, "edited": reference is not None},
            [("image.png", "image")], {})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--weights", required=True)
    args = ap.parse_args()
    state["weights"] = args.weights
    try:
        import torch
        oom = (torch.OutOfMemoryError,)
    except Exception:  # noqa: BLE001
        oom = ()
    caps = {"image": {"min_side": MIN_SIDE, "max_side": MAX_SIDE, "side_multiple": MULTIPLE, "max_resolution": MAX_SIDE,
                      "image_edit": True, "mask": False, "lora": False, "negative": True, "text_in_image": True}}
    serve(Module("qwen_image_21", "1.0.0", "Qwen-Image-2.1", ["image"], caps, load, unload, run, oom), args.port)


if __name__ == "__main__":
    main()
