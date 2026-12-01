"""add-mixer module: BiRefNet (role: background removal). Returns the cut-out with transparency and the mask."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_common"))
from contract import Module, serve  # noqa: E402

state: dict = {}


def load() -> None:
    import torch
    from transformers import AutoModelForImageSegmentation
    # The model's code is part of its weights folder; the installer checked it against the pinned checksums.
    model = AutoModelForImageSegmentation.from_pretrained(state["weights"], trust_remote_code=True, local_files_only=True)
    state["device"] = "cuda" if torch.cuda.is_available() else "cpu"
    state["model"] = model.to(state["device"]).eval()
    if state["device"] == "cuda":
        state["model"].half()


def unload() -> None:
    import gc
    import torch
    state.pop("model", None)
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def run(task):
    import torch
    from PIL import Image
    from torchvision import transforms
    image = Image.open(task.input("image")).convert("RGB")
    side = int(task.params.get("resolution", 1024))
    prepare = transforms.Compose([transforms.Resize((side, side)), transforms.ToTensor(),
                                  transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])])
    batch = prepare(image).unsqueeze(0).to(state["device"])
    if state["device"] == "cuda":
        batch = batch.half()
    task.progress(0.2, "")
    with torch.no_grad():
        prediction = state["model"](batch)[-1].sigmoid().float().cpu()[0, 0]
    task.progress(0.9, "")
    mask = transforms.ToPILImage()(prediction).resize(image.size, Image.LANCZOS)
    cutout = image.copy()
    cutout.putalpha(mask)
    cutout.save(task.out_dir / "cutout.png")
    mask.save(task.out_dir / "mask.png")
    return {"width": image.width, "height": image.height}, [("cutout.png", "image"), ("mask.png", "image")], {}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--weights", required=True)
    a = ap.parse_args()
    state["weights"] = a.weights
    import torch
    serve(Module("birefnet", "1.0.0", "BiRefNet", ["background_removal"], {"background_removal": {"mask": True}},
                 load, unload, run, oom_types=(torch.OutOfMemoryError,)), a.port)


if __name__ == "__main__":
    main()
