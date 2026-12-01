"""Subtitles (SPEC 11): the time of every word is the base; lines are broken separately for every ad size.

The time is the same in every size, only the line breaks differ. A line has a character limit, a minimum
and a maximum time on screen, and is not cut inside an expression (after a short function word).
"""
from __future__ import annotations

# words a line should not end with: the next word belongs to them
GLUE = {"a", "i", "o", "u", "w", "z", "na", "do", "od", "po", "za", "ze", "we", "to", "the", "an", "of", "in", "on", "at",
        "to", "for", "and", "or", "with", "by", "is", "nie", "się", "że", "co", "jak", "dla", "przy", "bez", "pod", "nad",
        "der", "die", "das", "und", "le", "la", "les", "de", "et", "el", "los", "y", "en", "il", "lo", "e"}
MIN_SECONDS, MAX_SECONDS = 0.8, 5.0


def shown_words(shown: str, spoken_words: list[dict]) -> list[dict]:
    """Times of the words the viewer reads, taken from the words the model spoke.

    The model reads "czternaście dziewięćdziesiąt dziewięć" where the screen shows "14.99": a shown word takes
    the time from the first to the last spoken word that stands for it.
    """
    import difflib
    shown_list = shown.split()
    if not shown_list or not spoken_words:
        return []
    norm = lambda w: "".join(c for c in w.lower() if c.isalnum())   # noqa: E731
    a, b = [norm(w) for w in shown_list], [norm(w["word"]) for w in spoken_words]
    out: list[dict] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            out += [{"word": shown_list[i1 + k], "start": spoken_words[j1 + k]["start"], "end": spoken_words[j1 + k]["end"]}
                    for k in range(i2 - i1)]
        elif i2 > i1:
            # a group of shown words stands for a group of spoken ones (or for none): share the group's time
            start = spoken_words[j1]["start"] if j2 > j1 else (out[-1]["end"] if out else spoken_words[0]["start"])
            end = spoken_words[j2 - 1]["end"] if j2 > j1 else start
            n = i2 - i1
            for k in range(n):
                out.append({"word": shown_list[i1 + k], "start": round(start + (end - start) * k / n, 3),
                            "end": round(start + (end - start) * (k + 1) / n, 3)})
    return out


def chars_per_line(size_id: str) -> int:
    w, h = (int(x) for x in size_id.split("x"))
    r = w / h
    return 44 if r >= 3 else 16 if r <= 0.42 else 38 if r > 1.2 else 22 if r < 0.7 else 26


def break_lines(words: list[dict], limit: int) -> list[dict]:
    """[{start, end, text, first, last}] where first/last are indices into `words`."""
    lines: list[list[int]] = []
    cur: list[int] = []
    length = 0
    for i, w in enumerate(words):
        add = len(w["word"]) + (1 if cur else 0)
        too_long = cur and length + add > limit
        too_slow = cur and w["end"] - words[cur[0]]["start"] > MAX_SECONDS
        if too_long or too_slow:
            # do not leave a short function word at the end of a line: it moves to the next one
            carry = []
            while len(cur) > 1 and words[cur[-1]]["word"].lower().strip(".,;:!?") in GLUE:
                carry.insert(0, cur.pop())
            lines.append(cur)
            cur = carry
            length = sum(len(words[k]["word"]) for k in cur) + max(0, len(cur) - 1)
            add = len(w["word"]) + (1 if cur else 0)
        cur.append(i)
        length += add
    if cur:
        lines.append(cur)
    out = []
    for n, idx in enumerate(lines):
        start, end = words[idx[0]]["start"], words[idx[-1]]["end"]
        nxt = words[lines[n + 1][0]]["start"] if n + 1 < len(lines) else None
        if end - start < MIN_SECONDS:  # stay on screen long enough to read, but never into the next line
            end = min(start + MIN_SECONDS, nxt) if nxt is not None else start + MIN_SECONDS
        out.append({"start": round(start, 3), "end": round(end, 3), "text": " ".join(words[k]["word"] for k in idx),
                    "first": idx[0], "last": idx[-1]})
    return out


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def to_srt(lines: list[dict]) -> str:
    return "".join(f"{i + 1}\n{srt_time(x['start'])} --> {srt_time(x['end'])}\n{x['text']}\n\n" for i, x in enumerate(lines))
