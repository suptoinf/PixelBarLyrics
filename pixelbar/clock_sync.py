from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from time import monotonic

from .ble_clock import ClockError, connected_pixelbar, sync_clock


class ClockSync:
    """Schedule a single BLE exchange at a time on the lyric engine's event loop."""

    INTERVAL = 3600
    RETRY = 120
    POLL = 15

    def __init__(self, report: Callable[[str], None], automatic: bool = True):
        self.report = report
        self.automatic = automatic
        self._address: bytes | None = None
        self._check_at = 0.0
        self._due = 0.0
        self._task: asyncio.Task | None = None

    def tick(self, manual: bool = False) -> None:
        if self._task and not self._task.done():
            return
        if manual or (self.automatic and monotonic() >= self._check_at):
            self._task = asyncio.create_task(self._check(manual))

    async def set_automatic(self, enabled: bool) -> None:
        self.automatic = enabled
        await self.close()
        self._check_at = self._due = 0.0
        self.report("等待蓝牙连接" if enabled else "自动校时已关闭")

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _check(self, manual: bool) -> None:
        try:
            address = await asyncio.to_thread(connected_pixelbar)
            if address != self._address:
                self._address = address
                self._due = 0.0
            if address is None:
                self.report("等待连接 Halo PixelBar" if self.automatic else "请先连接音响，再点立即校时")
                return
            if not manual and monotonic() < self._due:
                return
            self.report("正在通过蓝牙校时…")
            sent = await sync_clock(address)
            self._due = monotonic() + self.INTERVAL
            self.report(f"音响已确认校时 · {sent:%H:%M:%S}")
        except Exception as exc:
            # A failed radio or unsupported firmware must never stop lyrics.
            if isinstance(exc, ClockError):
                reason = str(exc)
            elif isinstance(exc, TimeoutError):
                reason = "蓝牙连接超时"
            else:
                reason = f"蓝牙校时失败（{getattr(exc, 'winerror', None) or type(exc).__name__}）"
            self._due = monotonic() + self.RETRY
            self.report(reason + ("，2 分钟后重试" if self.automatic else ""))
        finally:
            self._check_at = monotonic() + self.POLL
            if self._due:
                self._check_at = min(self._check_at, self._due)
