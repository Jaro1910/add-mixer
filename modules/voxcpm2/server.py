"""add-mixer module: VoxCPM2 (role: tts). Text -> audio, in one of the model's three ways (SPEC 4.2):

  a voice from a description   no sample; `voice_description` (and `style`) in brackets before the text
  a sample with a style        the timbre of the sample, tone and pace from `style`
  a sample with its transcript the closest copy of the sample (`voice_text`), when no style is asked for
"""
from __future__ import annotations

import argparse
import random
import re
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_common"))
from contract import JobError, Module, serve  # noqa: E402

state: dict = {}
LIMIT = 400  # characters in one piece


def load() -> None:
    from voxcpm import VoxCPM
    state["model"] = VoxCPM.from_pretrained(state["weights"], load_denoiser=False)


def unload() -> None:
    import gc
    import torch
    state.pop("model", None)
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def pieces(text: str) -> list[str]:
    """Sentences, joined up to the length the model handles well."""
    out, cur = [], ""
    for sentence in re.split(r"(?<=[.!?…])\s+", text.strip()):
        if cur and len(cur) + 1 + len(sentence) > LIMIT:
            out.append(cur)
            cur = sentence
        else:
            cur = (cur + " " + sentence).strip()
    return [p for p in out + [cur] if p]


def save(path: Path, wav, rate: int) -> None:
    import numpy as np
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((np.clip(wav, -1, 1) * 32767).astype("<i2").tobytes())


def run(task):
    import numpy as np
    import torch
    p = task.params
    text = str(p.get("text") or "").strip()
    if not text:
        raise JobError("missing_input", "No text to speak")
    model = state["model"]
    rate = model.tts_model.sample_rate
    sample = task.input("voice", required=False)
    style = str(p.get("style") or "").strip()
    transcript = str(p.get("voice_text") or "").strip()
    if sample is None:        # a voice from the description
        lead = ", ".join(x for x in (str(p.get("voice_description") or "").strip(), style) if x)
        how: dict = {}
    elif style or not transcript:   # the sample's timbre, spoken the way the style says
        lead, how = style, {"reference_wav_path": str(sample)}
    else:                     # the closest copy of the sample
        lead, how = "", {"reference_wav_path": str(sample), "prompt_wav_path": str(sample), "prompt_text": transcript}
    seed = int(p["seed"]) % 2**31 if p.get("seed") is not None else random.randrange(2**31)
    parts = pieces(text)
    audio = []
    for i, piece in enumerate(parts):
        task.progress(i / len(parts), f"{i + 1} / {len(parts)}")
        torch.manual_seed(seed)
        wav = np.asarray(model.generate(text=(f"({lead})" if lead else "") + piece, cfg_value=float(p.get("cfg") or 2.0),
                                        inference_timesteps=int(p.get("steps") or 10), **how), dtype=np.float32)
        audio += [wav, np.zeros(int(rate * 0.25), dtype=np.float32)]
        if sample is None and i == 0 and len(parts) > 1:
            # a described voice comes out a little different every time: the next pieces continue the first one
            first = task.out_dir / "first_piece.wav"
            save(first, wav, rate)
            lead, how = style, {"reference_wav_path": str(first), "prompt_wav_path": str(first), "prompt_text": piece}
    wav = np.concatenate(audio[:-1])
    save(task.out_dir / "voice.wav", wav, rate)
    (task.out_dir / "first_piece.wav").unlink(missing_ok=True)
    return ({"duration": round(len(wav) / rate, 3), "text": text, "language": p.get("language")},
            [("voice.wav", "audio")], {"seed": seed})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--weights", required=True)
    a = ap.parse_args()
    state["weights"] = a.weights
    import torch
    serve(Module("voxcpm2", "1.0.0", "VoxCPM2", ["tts"], {"tts": {"voice_cloning": True, "voice_design": True, "style": True}},
                 load, unload, run, oom_types=(torch.OutOfMemoryError,)), a.port)


if __name__ == "__main__":
    main()
