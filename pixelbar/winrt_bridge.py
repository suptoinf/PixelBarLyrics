from __future__ import annotations

import asyncio
import math
import os
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

from winrt.windows.devices.enumeration import DeviceInformation
from winrt.windows.media import (
    MediaPlaybackStatus,
    MediaPlaybackType,
    SystemMediaTransportControlsButton,
)
from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSession,
    GlobalSystemMediaTransportControlsSessionManager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus,
)
from winrt.windows.media.core import MediaSource
from winrt.windows.media.playback import MediaPlayer
from winrt.windows.storage import StorageFile

from .models import PlaybackState, Track
from .settings import data_dir


def _safe_text(value: object) -> str:
    return str(value or "").strip()


def _timespan_seconds(value: object) -> float:
    """Convert an optional WinRT TimeSpan without trusting external media data."""
    if value is None:
        return 0.0
    try:
        total_seconds = getattr(value, "total_seconds", None)
        seconds = float(total_seconds() if callable(total_seconds) else 0.0)
        return seconds if math.isfinite(seconds) else 0.0
    except (AttributeError, TypeError, ValueError, OverflowError):
        return 0.0


def _qq_seconds(value: object, *, duration: float = 0.0) -> float:
    """Recover QQ Music's wrapped millisecond timestamps, when identifiable."""
    seconds = _timespan_seconds(value)
    # QQ Music can publish just the low 32 bits of a millisecond timestamp
    # converted to 100 ns ticks, e.g. 455857 ms becomes 26.360270 s.
    if not -(1 << 31) <= seconds * 10_000_000 < (1 << 32):
        return max(0.0, seconds)
    ticks = round(seconds * 1_000_000) * 10
    if ticks % 10_000 == 0:
        return max(0.0, seconds)

    # Python's timedelta drops sub-microsecond ticks. Only accept an exact
    # match for that loss after unwrapping, never infer a wrap from length
    # alone. Limit the search to about an hour of music.
    for wraps in range(1, 9):
        restored = ticks + wraps * (1 << 32)
        millis = round(restored / 10_000)
        lost = millis * 10_000 - restored
        if 0 <= lost < 10 or (ticks < 0 and -10 < lost < 0):
            candidate = millis / 1000
            if not duration or candidate <= duration:
                return candidate
            break
    return max(0.0, seconds)


def _same_media(track: Track | None, title: str, artist: str) -> bool:
    if track is None or track.title.strip().casefold() != title.strip().casefold():
        return False
    old_artist = track.artist.strip().casefold()
    new_artist = artist.strip().casefold()
    return not old_artist or not new_artist or old_artist == new_artist


class QQMusicSessionReader:
    """Read QQ Music's Windows system media session without touching its audio."""

    def __init__(self) -> None:
        self.manager: GlobalSystemMediaTransportControlsSessionManager | None = None
        self.session: GlobalSystemMediaTransportControlsSession | None = None
        self._last_track: Track | None = None
        self._last_state: PlaybackState | None = None
        self._last_observed_at = 0.0

    async def initialize(self) -> None:
        self.manager = await GlobalSystemMediaTransportControlsSessionManager.request_async()

    async def find_session(self) -> GlobalSystemMediaTransportControlsSession | None:
        if self.manager is None:
            await self.initialize()
        assert self.manager is not None
        sessions = list(self.manager.get_sessions())
        for session in sessions:
            source = _safe_text(session.source_app_user_model_id).casefold()
            if "qqmusic" in source or "qq 音乐" in source:
                self.session = session
                return session
        self.session = None
        self._last_track = None
        self._last_state = None
        self._last_observed_at = 0.0
        return None

    async def read(self) -> PlaybackState | None:
        session = self.session or await self.find_session()
        if session is None:
            return None
        try:
            properties = await session.try_get_media_properties_async()
            title = _safe_text(getattr(properties, "title", ""))
            if not title:
                return None
            timeline = session.get_timeline_properties()
            playback = session.get_playback_info()
            artist = _safe_text(getattr(properties, "artist", "")) or _safe_text(
                getattr(properties, "album_artist", "")
            )
            same_as_last = _same_media(self._last_track, title, artist)
            duration = _qq_seconds(getattr(timeline, "end_time", None))
            if duration <= 0 and same_as_last and self._last_track is not None:
                duration = self._last_track.duration_seconds
            track = Track(
                title=title,
                artist=artist,
                album=_safe_text(getattr(properties, "album_title", "")),
                duration_seconds=duration,
                source_id=_safe_text(getattr(session, "source_app_user_model_id", "")),
            )
            observed_at = time.monotonic()
            timeline_position = getattr(timeline, "position", None)
            position = _qq_seconds(timeline_position, duration=duration)
            is_playing = (
                getattr(playback, "playback_status", None)
                == GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING
            )
            if timeline_position is None and same_as_last and self._last_state is not None:
                position = self._last_state.position_seconds
                if is_playing and self._last_state.is_playing:
                    position += max(0.0, observed_at - self._last_observed_at)
            elif is_playing and timeline is not None:
                last_updated = getattr(timeline, "last_updated_time", None)
                if last_updated is not None:
                    if last_updated.tzinfo is None:
                        last_updated = last_updated.replace(tzinfo=timezone.utc)
                    elapsed = max(0.0, (datetime.now(timezone.utc) - last_updated).total_seconds())
                    rate = float(getattr(playback, "playback_rate", None) or 1.0)
                    position += min(elapsed, 5.0) * rate
            if duration > 0:
                position = min(position, duration)
            self._last_track = track
            self._last_state = PlaybackState(track, position, is_playing)
            self._last_observed_at = observed_at
            return self._last_state
        except (OSError, AttributeError, TypeError, ValueError, OverflowError):
            self.session = None
            self._last_track = None
            self._last_state = None
            self._last_observed_at = 0.0
            return None

    async def handle_button(self, button: SystemMediaTransportControlsButton) -> None:
        session = self.session
        if session is None:
            return
        try:
            if button == SystemMediaTransportControlsButton.PLAY:
                await session.try_play_async()
            elif button == SystemMediaTransportControlsButton.PAUSE:
                await session.try_pause_async()
            elif button == SystemMediaTransportControlsButton.NEXT:
                await session.try_skip_next_async()
            elif button == SystemMediaTransportControlsButton.PREVIOUS:
                await session.try_skip_previous_async()
        except OSError:
            self.session = None


class AvrcpLyricBridge:
    """Publish lyric lines as SMTC TITLE; Windows forwards TITLE over Bluetooth AVRCP."""

    def __init__(
        self,
        button_handler: Callable[[SystemMediaTransportControlsButton], Awaitable[None]],
    ) -> None:
        self.button_handler = button_handler
        self.player: MediaPlayer | None = None
        self.smtc = None
        self._button_token = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_text = ""

    async def start(self) -> None:
        if self.player is not None:
            return
        self._loop = asyncio.get_running_loop()
        silent_path = self._ensure_silent_wave()
        storage_file = await StorageFile.get_file_from_path_async(str(silent_path))
        source = MediaSource.create_from_storage_file(storage_file)
        player = MediaPlayer()
        player.volume = 0.0
        player.is_looping_enabled = True
        player.source = source
        self.player = player
        self.smtc = player.system_media_transport_controls
        updater = self.smtc.display_updater
        updater.type = MediaPlaybackType.MUSIC
        updater.music_properties.artist = "QQ音乐 · PixelBar Lyrics"
        updater.music_properties.album_title = "蓝牙同步歌词"
        updater.music_properties.title = "PixelBar Lyrics 已连接"
        updater.update()
        self.smtc.is_enabled = True
        self.smtc.is_play_enabled = True
        self.smtc.is_pause_enabled = True
        self.smtc.is_next_enabled = True
        self.smtc.is_previous_enabled = True
        self._button_token = self.smtc.add_button_pressed(self._on_button_pressed)
        player.play()
        await asyncio.sleep(0.15)
        self.update("PixelBar Lyrics 已连接", "QQ音乐")

    def update(self, lyric: str, artist: str = "QQ音乐") -> None:
        lyric = " ".join((lyric or "").strip().split())[:120]
        if not lyric or lyric == self._last_text or self.smtc is None:
            return
        self._last_text = lyric
        updater = self.smtc.display_updater
        updater.type = MediaPlaybackType.MUSIC
        updater.music_properties.title = lyric
        updater.music_properties.artist = (artist or "QQ音乐")[:80]
        updater.music_properties.album_title = "PixelBar Lyrics"
        updater.update()
        # Keep this silent session current so Windows selects its TITLE for AVRCP.
        self.smtc.playback_status = MediaPlaybackStatus.PLAYING

    def _on_button_pressed(self, _sender: object, args: object) -> None:
        if self._loop is None:
            return
        button = args.button
        asyncio.run_coroutine_threadsafe(self.button_handler(button), self._loop)

    def close(self) -> None:
        if self.smtc is not None and self._button_token is not None:
            try:
                self.smtc.remove_button_pressed(self._button_token)
            except OSError:
                pass
        if self.player is not None:
            try:
                self.player.close()
            except OSError:
                pass
        self.player = None
        self.smtc = None
        self._button_token = None
        self._last_text = ""

    @staticmethod
    def _ensure_silent_wave() -> Path:
        path = data_dir() / "silent.wav"
        if path.exists() and path.stat().st_size > 1000:
            return path
        with wave.open(str(path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(8000)
            output.writeframes(b"\0\0" * 8000)
        return path


async def pixelbar_is_paired() -> bool:
    """Best-effort paired-device check. Sync itself still uses standard AVRCP."""
    try:
        devices = await DeviceInformation.find_all_async()
        return any("pixelbar" in _safe_text(device.name).casefold() for device in devices)
    except OSError:
        return False
