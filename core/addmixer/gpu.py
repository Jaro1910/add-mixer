"""GPU manager: assigns modules to cards, serialises tasks per card, frees VRAM (SPEC 4).

Accounting uses the VRAM requirement declared in each manifest. A module that
runs out of memory anyway reports `out_of_vram` itself.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from collections import OrderedDict
from contextlib import asynccontextmanager

from .errors import AppError
from .registry import ModuleInfo
from .runner import ModuleProcess, Runner


class Device:
    def __init__(self, index: int | None, name: str, total_mb: int):
        self.index = index  # None = CPU / no GPU found
        self.name = name
        self.total_mb = total_mb
        self.lock = asyncio.Lock()
        self.loaded: OrderedDict[str, int] = OrderedDict()  # module id -> MB, least recently used first
        self.waiting = 0
        self.busy_with: str | None = None

    @property
    def used_mb(self) -> int:
        return sum(self.loaded.values())

    def fits(self, need_mb: int) -> bool:
        return self.index is None or need_mb <= self.total_mb


def detect_devices() -> list[Device]:
    exe = shutil.which("nvidia-smi")
    if exe:
        try:
            out = subprocess.run([exe, "--query-gpu=index,name,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10).stdout
            devices = []
            for line in out.strip().splitlines():
                idx, name, total = [x.strip() for x in line.split(",")]
                devices.append(Device(int(idx), name, int(total)))
            if devices:
                return devices
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return [Device(None, "CPU", 0)]


def real_usage() -> dict[int, int]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {}
    try:
        out = subprocess.run([exe, "--query-gpu=index,memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        return {int(a): int(b) for a, b in (line.split(",") for line in out.strip().splitlines())}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


class GpuManager:
    def __init__(self, runner: Runner, devices: list[Device] | None = None):
        self.runner = runner
        self.devices = devices if devices is not None else detect_devices()
        self.assignment: dict[str, int | list[int]] = {}  # module id -> position in self.devices (fixed by the user)

    def _sync(self) -> None:
        """Drop modules whose process died from the accounting."""
        for d in self.devices:
            for mid in list(d.loaded):
                if self.runner.running(mid) is None:
                    del d.loaded[mid]

    def choose(self, info: ModuleInfo) -> list[tuple[Device, int]]:
        """Where the module goes: [(card, MB on that card)], one entry per part of the model."""
        mid, parts = info.manifest.id, info.manifest.requirements.parts
        self._sync()
        cpu = next((d for d in self.devices if d.index is None), None)
        if cpu is not None:
            return [(cpu, sum(parts))]
        placed = [(d, d.loaded[mid]) for d in self.devices if mid in d.loaded]
        if placed:
            return placed

        def too_big(need: int, device: Device) -> AppError:
            return AppError("out_of_vram", f"{need} MB > {device.total_mb} MB", module=mid, need_mb=need,
                            device=device.name)

        whole = info.manifest.requirements.whole_gpus
        if whole:  # the model's own configuration names its cards and fills them: nothing else stays on them
            out = []
            for index in whole:
                card = next((d for d in self.devices if d.index == index), None)
                if card is None:
                    raise AppError("gpu_missing", f"GPU {index}", module=mid, gpu=index)
                out.append((card, card.total_mb))
            return out
        fixed = self.assignment.get(mid)
        if fixed is not None:
            positions = fixed if isinstance(fixed, list) else [fixed]
            if len(positions) == len(parts) and all(0 <= p < len(self.devices) for p in positions):
                out = [(self.devices[p], need) for p, need in zip(positions, parts)]
                for d, need in out:
                    if not d.fits(need):
                        raise too_big(need, d)
                return out
        if len(parts) == 1:
            need = parts[0]
            candidates = [d for d in self.devices if d.fits(need)]
            if not candidates:
                raise too_big(need, max(self.devices, key=lambda d: d.total_mb))
            # Memory taken on a card by other programs, which this manager cannot free.
            real = real_usage()
            foreign = lambda d: max(0, real.get(d.index, 0) - d.used_mb)   # noqa: E731
            # least queued first, then a card another program does not fill, then one where it fits without
            # unloading anything, then the smallest that fits
            best = min(candidates, key=lambda d: (d.waiting + (1 if d.lock.locked() else 0),
                                                  foreign(d) + need > d.total_mb,
                                                  d.used_mb + foreign(d) + need > d.total_mb, d.total_mb))
            return [(best, need)]
        # several parts: biggest part on the biggest card, and so on
        order = sorted(range(len(parts)), key=lambda i: -parts[i])
        cards = sorted(self.devices, key=lambda d: -d.total_mb)
        if len(cards) < len(parts):
            raise AppError("not_enough_gpus", f"{len(parts)} > {len(cards)}", module=mid, need=len(parts),
                           have=len(cards))
        out: list[tuple[Device, int] | None] = [None] * len(parts)
        for i, card in zip(order, cards):
            if not card.fits(parts[i]):
                raise too_big(parts[i], card)
            out[i] = (card, parts[i])
        return out  # type: ignore[return-value]

    @asynccontextmanager
    async def lease(self, info: ModuleInfo):
        """Exclusive use of the module's card(s) with the module started and loaded."""
        mid = info.manifest.id
        placement = self.choose(info)
        devices = [d for d, _ in placement]
        locked: list[Device] = []
        for d in devices:
            d.waiting += 1
        try:
            for d in sorted(devices, key=self.devices.index):  # fixed order: two tasks can never block each other
                await d.lock.acquire()
                locked.append(d)
        except BaseException:
            for d in locked:
                d.lock.release()
            raise
        finally:
            for d in devices:
                d.waiting -= 1
        try:
            for d in devices:
                d.busy_with = mid
            self._sync()
            if any(mid not in d.loaded for d in devices):
                for d, need in placement:
                    d.loaded.pop(mid, None)
                    if d.index is not None:
                        while d.loaded and d.used_mb + need > d.total_mb:
                            await self._unload_everywhere(next(iter(d.loaded)), held=devices)
                mp = await self.runner.start(info, [d.index for d in devices if d.index is not None])
                await self.runner.load(mp)
                for d, need in placement:
                    d.loaded[mid] = need
            else:
                mp = self.runner.running(mid)
                assert mp is not None
            for d in devices:
                d.loaded.move_to_end(mid)
            yield mp, devices[0]
        finally:
            for d in devices:
                d.busy_with = None
                d.lock.release()

    async def _unload_everywhere(self, module_id: str, held: list[Device]) -> None:
        """Unload a module from VRAM. A model split over several cards leaves all of them at once."""
        # Safe without the other cards' locks: a module only works while holding all of its cards,
        # and we hold at least one of them, so it is idle.
        mp = self.runner.running(module_id)
        if mp is not None:
            try:
                await self.runner.unload(mp)
            except AppError:
                await self.runner.stop(module_id)
        for d in self.devices:
            d.loaded.pop(module_id, None)

    async def unload(self, module_id: str) -> None:
        devices = [d for d in self.devices if module_id in d.loaded]
        for d in sorted(devices, key=self.devices.index):
            await d.lock.acquire()
        try:
            await self._unload_everywhere(module_id, held=devices)
        finally:
            for d in devices:
                d.lock.release()

    def snapshot(self) -> list[dict]:
        self._sync()
        real = real_usage()
        return [{
            "position": i, "index": d.index, "name": d.name, "total_mb": d.total_mb, "reserved_mb": d.used_mb,
            "real_used_mb": real.get(d.index) if d.index is not None else None,
            "loaded": [{"module": m, "vram_mb": mb} for m, mb in d.loaded.items()],
            "busy_with": d.busy_with, "waiting": d.waiting,
        } for i, d in enumerate(self.devices)]
