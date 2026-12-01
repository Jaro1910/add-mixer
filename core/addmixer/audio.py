"""Sound mix (SPEC 12): voice-over scenes one after another, music lowered under the voice, loudness evened out.

A function of the core, not a card: the card list of SPEC 10 has no mix card; the editing card uses it.
"""
from __future__ import annotations

from pathlib import Path

from .errors import AppError


async def mix(clips: list[tuple[Path, float]], music: Path | None, dest: Path, ffmpeg, *, gap: float = 0.25,
              music_volume: float = 0.5) -> dict:
    """clips: [(file, seconds)] in order. Returns the start of every clip and the total length."""
    if not clips:
        raise AppError("card_nothing_to_do", "mix")
    args, offsets, t = [], [], 0.0
    for path, seconds in clips:
        args += ["-i", str(path)]
        offsets.append(round(t, 3))
        t += float(seconds) + gap
    total = round(t - gap + 0.5, 3)
    n = len(clips)
    chain = "".join(f"[{i}:a]aresample=48000,adelay={int(o * 1000)}:all=1[v{i}];" for i, o in enumerate(offsets))
    chain += "".join(f"[v{i}]" for i in range(n)) + f"amix=inputs={n}:normalize=0:dropout_transition=0,apad=whole_dur={total}[voice];"
    if music is not None:
        args += ["-stream_loop", "-1", "-i", str(music)]
        chain += (f"[{n}:a]aresample=48000,atrim=0:{total},volume={music_volume}[m];"
                  "[voice]asplit[vo][key];"
                  # the music goes down while the voice speaks and comes back in the pauses
                  "[m][key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck];"
                  "[vo][duck]amix=inputs=2:normalize=0[all];")
    else:
        chain += "[voice]anull[all];"
    chain += f"[all]loudnorm=I=-16:TP=-1.5:LRA=11,atrim=0:{total}[out]"
    if not await ffmpeg([*args, "-filter_complex", chain, "-map", "[out]", "-ar", "48000", str(dest)]):
        raise AppError("mix_failed", "FFmpeg could not mix the audio")
    return {"starts": offsets, "duration": total, "music": music is not None, "loudness": "-16 LUFS"}
