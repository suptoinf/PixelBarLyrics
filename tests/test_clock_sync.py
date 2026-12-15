from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from pixelbar.clock_sync import ClockSync
from pixelbar.settings import Settings


class ClockScheduleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.now = self.enterContext(patch("pixelbar.clock_sync.monotonic"))
        self.connected = self.enterContext(patch("pixelbar.clock_sync.connected_pixelbar", return_value=b"ABCDEF"))
        self.sync = self.enterContext(patch("pixelbar.clock_sync.sync_clock", return_value=datetime(2026, 1, 1, 10)))
        self.events = []
        self.clock = ClockSync(self.events.append)

    async def run_at(self, seconds: float, manual: bool = False) -> None:
        self.now.return_value = seconds
        self.clock.tick(manual)
        if self.clock._task:
            await self.clock._task

    async def test_hourly_and_after_reconnection(self) -> None:
        await self.run_at(0)
        self.assertIn("已确认", self.events[-1])
        await self.run_at(3599)
        self.assertEqual(1, self.sync.await_count)
        await self.run_at(3600)
        self.assertEqual(2, self.sync.await_count)
        self.connected.return_value = None
        await self.run_at(3615)
        self.assertEqual(2, self.sync.await_count)
        self.connected.return_value = b"ABCDEF"
        await self.run_at(3630)
        self.assertEqual(3, self.sync.await_count)

    async def test_failed_write_retries_without_success_message(self) -> None:
        self.sync.side_effect = [TimeoutError(), datetime(2026, 1, 1, 10, 2)]
        await self.run_at(0)
        self.assertIn("重试", self.events[-1])
        await self.run_at(119)
        self.assertEqual(1, self.sync.await_count)
        await self.run_at(120)
        self.assertIn("10:02:00", self.events[-1])

    async def test_manual_works_with_auto_disabled(self) -> None:
        await self.clock.set_automatic(False)
        await self.run_at(0)
        self.connected.assert_not_called()
        await self.run_at(1, manual=True)
        await self.run_at(4000)
        self.sync.assert_awaited_once_with(b"ABCDEF")
        await self.clock.set_automatic(True)
        await self.run_at(4001)
        self.assertEqual(2, self.sync.await_count)

    async def test_no_overlapping_writes_and_disable_cancels(self) -> None:
        started = asyncio.Event()

        async def slow_write(_address):
            started.set()
            await asyncio.Event().wait()

        self.sync.side_effect = slow_write
        self.now.return_value = 1
        self.clock.tick()
        await asyncio.wait_for(started.wait(), 2)
        task = self.clock._task
        self.clock.tick(manual=True)
        await self.clock.set_automatic(False)
        self.assertTrue(task.cancelled())
        self.sync.assert_awaited_once()
        self.assertEqual("自动校时已关闭", self.events[-1])


class ClockSettingsTests(unittest.TestCase):
    def test_upgrade_keeps_lyric_settings_and_persists_clock_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch("pixelbar.settings.data_dir", return_value=Path(tmp)):
            Path(tmp, "settings.json").write_text('{"enabled": false, "offset_ms": -500}', encoding="utf-8")
            settings = Settings.load()
            self.assertFalse(settings.enabled)
            self.assertTrue(settings.auto_clock)
            settings.auto_clock = False
            settings.save()
            self.assertEqual(Settings(enabled=False, offset_ms=-500, auto_clock=False), Settings.load())
