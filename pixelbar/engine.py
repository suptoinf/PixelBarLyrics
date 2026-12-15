from __future__ import annotations

import asyncio
import queue
import threading
import time
from collections.abc import Callable

from .clock_sync import ClockSync
from .lrc import LyricTimeline
from .models import EngineEvent, Track
from .qq_music import QQMusicLyricsClient
from .winrt_bridge import AvrcpLyricBridge, QQMusicSessionReader, pixelbar_is_paired


class LyricSyncEngine:
    def __init__(self, on_event: Callable[[EngineEvent], None], offset_ms: int = 0, auto_clock: bool = True):
        self.on_event = on_event
        self.offset_ms = offset_ms
        self.enabled = True
        self.clock = ClockSync(lambda text: self._emit("clock", text), auto_clock)
        self._stop = threading.Event()
        self._commands: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._thread_main, name="PixelBarLyrics", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._commands.put("wake")
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._commands.put("wake")

    def set_offset(self, offset_ms: int) -> None:
        self.offset_ms = max(-3000, min(3000, int(offset_ms)))

    def test_display(self) -> None:
        self._commands.put("test")

    def sync_clock_now(self) -> None:
        self._commands.put("clock")

    def set_auto_clock(self, enabled: bool) -> None:
        self._commands.put("clock_on" if enabled else "clock_off")

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as exc:  # final safety net for a background UI helper
            self._emit("error", "同步线程已停止", f"{type(exc).__name__}: {exc}")

    async def _main(self) -> None:
        reader = QQMusicSessionReader()
        bridge = AvrcpLyricBridge(reader.handle_button)
        client = QQMusicLyricsClient()
        current_track: Track | None = None
        timeline = LyricTimeline(())
        current_line = ""
        last_pair_check = 0.0
        last_wait_message = 0.0
        manager_error = ""

        self._emit("status", "正在启动", "初始化 Windows 蓝牙媒体通道")
        try:
            while not self._stop.is_set():
                test_requested = False
                clock_requested = False
                while True:
                    try:
                        command = self._commands.get_nowait()
                        test_requested = test_requested or command == "test"
                        clock_requested = clock_requested or command == "clock"
                        if command in ("clock_on", "clock_off"):
                            await self.clock.set_automatic(command == "clock_on")
                    except queue.Empty:
                        break

                self.clock.tick(clock_requested)
                if not self.enabled:
                    bridge.close()
                    current_track = None
                    timeline = LyricTimeline(())
                    current_line = ""
                    self._emit("status", "歌词已暂停", "QQ 音乐仍可正常播放")
                    await asyncio.sleep(0.4)
                    continue

                now = time.monotonic()
                if now - last_pair_check > 15:
                    paired = await pixelbar_is_paired()
                    self._emit(
                        "device",
                        "已在 Windows 中找到 PixelBar" if paired else "尚未检测到 PixelBar",
                        "蓝牙已配对" if paired else "请先在 Windows 蓝牙设置中配对并连接",
                    )
                    last_pair_check = now

                if reader.manager is None:
                    try:
                        await reader.initialize()
                        manager_error = ""
                        self._emit("status", "等待 QQ 音乐", "Windows 媒体会话已就绪")
                    except OSError as exc:
                        detail = f"Windows 媒体服务不可用（{exc.winerror or exc.errno}）"
                        if detail != manager_error:
                            self._emit("error", "无法读取 QQ 音乐", detail)
                            manager_error = detail
                        if test_requested:
                            await bridge.start()
                            bridge.update("PixelBar 蓝牙歌词测试成功")
                            self._emit("lyric", "PixelBar 蓝牙歌词测试成功", "测试文字已通过 AVRCP 发布")
                        await asyncio.sleep(3.0)
                        continue

                try:
                    state = await reader.read()
                    if state is None:
                        await reader.find_session()
                        state = await reader.read()
                except OSError as exc:
                    reader.manager = None
                    reader.session = None
                    self._emit("error", "Windows 媒体连接已断开", f"稍后自动重试（{exc.winerror or exc.errno}）")
                    await asyncio.sleep(2.0)
                    continue
                if state is None:
                    if test_requested:
                        await bridge.start()
                        bridge.update("PixelBar 蓝牙歌词测试成功")
                        self._emit("lyric", "PixelBar 蓝牙歌词测试成功", "测试文字已通过 AVRCP 发布")
                    if now - last_wait_message > 5:
                        self._emit("player", "未发现 QQ 音乐播放", "请打开 QQ 音乐并播放一首歌")
                        last_wait_message = now
                    await asyncio.sleep(0.8)
                    continue

                if current_track is None or state.track.key != current_track.key:
                    current_track = state.track
                    current_line = ""
                    self._emit("player", current_track.title, current_track.artist or "QQ音乐")
                    self._emit("status", "正在匹配歌词", f"{current_track.artist} - {current_track.title}".strip(" -"))
                    result = await asyncio.to_thread(client.get_lyrics, current_track)
                    timeline = LyricTimeline(result.lines)
                    if result.lines:
                        self._emit(
                            "status",
                            "蓝牙歌词同步中",
                            f"歌词来源：{result.provider} · 共 {len(result.lines)} 行",
                        )
                    else:
                        self._emit("status", "未找到同步歌词", "将显示歌名；可稍后切歌重试")

                await bridge.start()
                if test_requested:
                    bridge.update("PixelBar 蓝牙歌词测试成功")
                    self._emit("lyric", "PixelBar 蓝牙歌词测试成功", "测试文字已通过 AVRCP 发布")
                    current_line = ""
                    await asyncio.sleep(2.0)
                    continue

                adjusted = state.position_seconds + self.offset_ms / 1000.0
                line = timeline.at(adjusted)
                text = line.text if line else current_track.title
                if not state.is_playing and line:
                    text = line.text
                if text and text != current_line:
                    current_line = text
                    bridge.update(text, current_track.artist)
                    self._emit(
                        "lyric",
                        text,
                        f"{_format_time(state.position_seconds)} / {_format_time(current_track.duration_seconds)}"
                        + (" · 已暂停" if not state.is_playing else ""),
                    )
                await asyncio.sleep(0.18 if state.is_playing else 0.5)
        finally:
            bridge.close()
            await self.clock.close()

    def _emit(self, kind: str, message: str, detail: str = "") -> None:
        self.on_event(EngineEvent(kind=kind, message=message, detail=detail))


def _format_time(seconds: float) -> str:
    seconds = max(0, int(seconds or 0))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"
