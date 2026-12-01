"""Ad sizes against what an image model can produce (SPEC 14, decided 12.11.2026).

The picture is generated in a size the model supports, enlarged to the nearest size that is not smaller
than the target on both sides, then cut to the target size.
"""
from __future__ import annotations

import math


def generation_size(target_w: int, target_h: int, caps: dict) -> tuple[int, int]:
    """The supported size closest to the target's proportions (sides inside the model's limits)."""
    lo = int(caps.get("min_side") or 64)
    hi = int(caps.get("max_resolution") or caps.get("max_side") or 4096)
    step = int(caps.get("side_multiple") or 8)
    up = lambda v: int(math.ceil(v / step) * step)        # noqa: E731
    down = lambda v: int(math.floor(v / step) * step)     # noqa: E731
    lo, hi = up(lo), down(hi)
    smallest, largest = max(lo / target_w, lo / target_h), min(hi / target_w, hi / target_h)
    if smallest <= largest:
        scale = min(max(1.0, smallest), largest)          # the target itself when it fits
        return min(up(target_w * scale), hi), min(up(target_h * scale), hi)
    # Proportions more extreme than the model allows (e.g. a 728x90 banner): longest and shortest
    # supported sides; the rest is cut off.
    return (hi, lo) if target_w >= target_h else (lo, hi)


def fit_filter(src_w: int, src_h: int, target_w: int, target_h: int) -> tuple[str, float]:
    """FFmpeg filter that covers the target and cuts the centre; second value: enlargement factor (>1 = upscale)."""
    scale = max(target_w / src_w, target_h / src_h)
    return (f"scale={math.ceil(src_w * scale)}:{math.ceil(src_h * scale)}:flags=lanczos,"
            f"crop={target_w}:{target_h}"), scale
