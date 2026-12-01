"""Download with resume and checksum (SPEC 5 and 10).

An interrupted download keeps `<file>.part` and continues from where it stopped.
The file gets its final name only after the SHA-256 matches.
"""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Callable

import httpx

from .errors import AppError

CHUNK = 1024 * 1024


def sha256_of(path: Path, on_bytes: Callable[[int], None] | None = None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            if on_bytes:
                on_bytes(len(chunk))
    return h.hexdigest()


async def download(url: str, dest: Path, *, sha256: str | None = None, size: int | None = None,
                   on_progress: Callable[[int, int | None], None] | None = None,
                   cancelled: Callable[[], bool] = lambda: False) -> None:
    """Fetch `url` to `dest`. Safe to call again after any interruption."""
    if dest.is_file() and (sha256 is None or await asyncio.to_thread(sha256_of, dest) == sha256.lower()):
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(2):  # second attempt = from zero, when the kept part turned out to be unusable
        have = part.stat().st_size if part.is_file() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30, read=120)) as client:
                async with client.stream("GET", url, headers=headers) as r:
                    if r.status_code == 416:  # the part is already complete (or longer than the file)
                        pass
                    elif r.status_code == 200:
                        have = 0  # server ignored the range: start again
                        mode = "wb"
                    elif r.status_code == 206:
                        mode = "ab"
                    else:
                        raise AppError("download_failed", f"HTTP {r.status_code} for {url}", url=url)
                    if r.status_code != 416:
                        total = size or (have + int(r.headers["content-length"]) if "content-length" in r.headers else None)
                        with part.open(mode) as f:
                            async for chunk in r.aiter_bytes(CHUNK):
                                if cancelled():
                                    raise AppError("job_cancelled")
                                f.write(chunk)
                                have += len(chunk)
                                if on_progress:
                                    on_progress(have, total)
        except httpx.HTTPError as e:
            raise AppError("download_interrupted", f"{type(e).__name__}: {e}", url=url) from e
        if size is not None and part.stat().st_size < size:
            raise AppError("download_interrupted", "connection closed early", url=url)
        if sha256 is None or await asyncio.to_thread(sha256_of, part) == sha256.lower():
            part.replace(dest)
            return
        part.unlink()  # wrong content: never keep it
        if attempt == 1 or have == 0:
            break
    raise AppError("checksum_mismatch", dest.name, file=dest.name)
