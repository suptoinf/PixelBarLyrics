from __future__ import annotations

import unittest
from datetime import timedelta

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionPlaybackStatus,
)

from pixelbar.winrt_bridge import QQMusicSessionReader


class _Properties:
    title = "测试歌曲"
    artist = "测试歌手"
    album_artist = ""
    album_title = "测试专辑"


class _Playback:
    playback_status = GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING
    playback_rate = 1.0


class _Timeline:
    def __init__(self, position: timedelta | None, end_time: timedelta | None):
        self.position = position
        self.end_time = end_time
        self.last_updated_time = None


class _Session:
    source_app_user_model_id = "QQMusic.exe"

    def __init__(self, timeline: _Timeline | None):
        self.timeline = timeline

    async def try_get_media_properties_async(self) -> _Properties:
        return _Properties()

    def get_timeline_properties(self) -> _Timeline | None:
        return self.timeline

    def get_playback_info(self) -> _Playback:
        return _Playback()


class WinRTReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_timeline_does_not_stop_reader(self) -> None:
        reader = QQMusicSessionReader()
        reader.session = _Session(None)

        state = await reader.read()

        self.assertIsNotNone(state)
        self.assertEqual("测试歌曲", state.track.title)
        self.assertEqual(0.0, state.track.duration_seconds)
        self.assertEqual(0.0, state.position_seconds)
        self.assertTrue(state.is_playing)

    async def test_missing_timeline_reuses_last_known_progress(self) -> None:
        reader = QQMusicSessionReader()
        session = _Session(_Timeline(timedelta(seconds=12), timedelta(seconds=180)))
        reader.session = session
        first = await reader.read()
        session.timeline = None

        second = await reader.read()

        self.assertIsNotNone(second)
        self.assertEqual(180.0, second.track.duration_seconds)
        self.assertGreaterEqual(second.position_seconds, first.position_seconds)

    async def test_empty_timespan_fields_are_treated_as_zero(self) -> None:
        reader = QQMusicSessionReader()
        reader.session = _Session(_Timeline(None, None))

        state = await reader.read()

        self.assertIsNotNone(state)
        self.assertEqual(0.0, state.track.duration_seconds)
        self.assertEqual(0.0, state.position_seconds)


if __name__ == "__main__":
    unittest.main()
