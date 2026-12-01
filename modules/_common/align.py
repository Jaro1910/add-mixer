"""Alignment tool: puts a known text onto a recording, so every word of the text gets a time (SPEC 11).

The recogniser gives words with times; they are matched to the words of the known text, so the subtitles
show exactly the script's words. A word the recogniser missed gets its time from its neighbours.
"""
from __future__ import annotations

import difflib
import re
import unicodedata


def _norm(word: str) -> str:
    word = unicodedata.normalize("NFKD", word.lower())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in word if not unicodedata.combining(c)))


def align_words(text: str, heard: list[dict], duration: float) -> list[dict]:
    known = text.split()
    if not known:
        return []
    out: list[dict | None] = [None] * len(known)
    a, b = [_norm(w) for w in known], [_norm(h["word"]) for h in heard]
    for block in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(block.size):
            h = heard[block.b + k]
            out[block.a + k] = {"word": known[block.a + k], "start": float(h["start"]), "end": float(h["end"])}
    # words without a match share the time between their matched neighbours, by length
    i = 0
    while i < len(known):
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < len(known) and out[j] is None:
            j += 1
        left = out[i - 1]["end"] if i > 0 else (float(heard[0]["start"]) if heard else 0.0)
        right = out[j]["start"] if j < len(known) else (float(heard[-1]["end"]) if heard else duration)
        right = max(right, left)
        weights = [max(1, len(w)) for w in known[i:j]]
        t = left
        for k, w in enumerate(known[i:j]):
            span = (right - left) * weights[k] / sum(weights)
            out[i + k] = {"word": w, "start": round(t, 3), "end": round(t + span, 3)}
            t += span
        i = j
    return [{"word": o["word"], "start": round(o["start"], 3), "end": round(max(o["end"], o["start"]), 3)} for o in out]
