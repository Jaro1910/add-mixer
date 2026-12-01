"""add-mixer module: Whisper large-v3 through faster-whisper (role: transcription).

Returns the text, the time of every word and the detected language (SPEC 4.2).
"""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_common"))
from contract import Module, serve  # noqa: E402

state: dict = {}


def cuda_libraries() -> None:
    """ctranslate2 needs cuBLAS and cuDNN; they are installed in this module's own environment as packages."""
    for base in map(Path, sys.path):
        for lib_dir in sorted(base.glob("nvidia/*/lib")) + sorted(base.glob("nvidia/*/bin")):
            if sys.platform == "win32":
                os.add_dll_directory(str(lib_dir))
                continue
            for lib in sorted(lib_dir.glob("libcublas*.so*")) + sorted(lib_dir.glob("libcudnn*.so*")):
                try:
                    ctypes.CDLL(str(lib), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass


def load() -> None:
    cuda_libraries()
    from faster_whisper import WhisperModel
    on_gpu = os.environ.get("CUDA_VISIBLE_DEVICES", "") != ""
    state["model"] = WhisperModel(state["weights"], device="cuda" if on_gpu else "cpu",
                                  compute_type="float16" if on_gpu else "int8", local_files_only=True)


def unload() -> None:
    state.pop("model", None)
    import gc
    gc.collect()


def run(task):
    p = task.params
    audio = task.input("audio")
    segments, info = state["model"].transcribe(
        str(audio), language=p.get("language") or None, word_timestamps=True, vad_filter=True,
        beam_size=int(p.get("beam_size", 5)), initial_prompt=p.get("prompt") or None)
    total = max(info.duration, 0.01)
    text, words, parts = [], [], []
    for seg in segments:   # a generator: the model works while we read it
        task.progress(min(0.99, seg.end / total), f"{seg.end:.0f} / {total:.0f} s")
        text.append(seg.text.strip())
        parts.append({"start": round(seg.start, 3), "end": round(seg.end, 3), "text": seg.text.strip()})
        for w in seg.words or []:
            words.append({"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)})
    if task.function == "align":   # known text + audio -> the time of every word of that text
        from align import align_words
        known = str(p.get("text") or "")
        return {"words": align_words(known, words, info.duration), "duration": round(info.duration, 3),
                "language": info.language}, [], {"method": "recognised words matched to the known text"}
    data = {"text": " ".join(t for t in text if t), "words": words, "segments": parts, "language": info.language,
            "duration": round(info.duration, 3)}
    return data, [], {"language_probability": round(info.language_probability, 3)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--weights", required=True)
    a = ap.parse_args()
    state["weights"] = a.weights
    caps = {"transcription": {"word_timestamps": True, "align": True, "language_detection": True}}
    serve(Module("whisper_large_v3", "1.0.0", "whisper-large-v3", ["transcription"], caps, load, unload, run,
                 oom_types=(MemoryError,)), a.port)


if __name__ == "__main__":
    main()
