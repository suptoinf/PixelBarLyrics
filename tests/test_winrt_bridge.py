from __future__ import annotations

import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionPlaybackStatus,
)

from pixelbar.lrc import LyricTimeline
from pixelbar.qq_music import QQMusicLyricsClient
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
    async def test_long_live_track_uses_full_lyrics_even_before_short_end(self) -> None:
        # QQMusic reported 95.637 s into a track with an end of 26.360270 s.
        reader = QQMusicSessionReader()
        session = _Session(_Timeline(timedelta(seconds=5), timedelta(microseconds=26_360_270)))
        reader.session = session
        first = await reader.read()
        self.assertEqual(455.857, first.track.duration_seconds)
        self.assertEqual(5.0, first.position_seconds)
        session.timeline.position = timedelta(seconds=95.637)
        state = await reader.read()
        self.assertEqual(first.track.key, state.track.key)
        self.assertEqual(95.637, state.position_seconds)

        songs = [
            {"name": "测试歌曲", "singer": [{"name": "测试歌手"}, {"name": "嘉宾"}],
             "interval": 39, "mid": "clip"},
            {"name": "测试歌曲", "singer": [{"name": "测试歌手"}],
             "interval": 455, "mid": "full"},
        ]
        responses = [{"data": {"song": {"list": songs}}}, {"lyric": "[01:31.32]主歌\n[01:36.44]下一行"}]
        with TemporaryDirectory() as folder:
            client = QQMusicLyricsClient(Path(folder))
            with patch.object(client, "_fetch_json", side_effect=responses) as fetch:
                result = client.get_lyrics(state.track)
        self.assertIn("songmid=full", fetch.call_args.args[0])
        self.assertEqual("主歌", LyricTimeline(result.lines).at(state.position_seconds).text)

    async def test_short_tracks_and_unrelated_precision_are_unchanged(self) -> None:
        for seconds in (26, 26.360, 26.360123, 240.123, 455.857):
            with self.subTest(seconds=seconds):
                reader = QQMusicSessionReader()
                reader.session = _Session(_Timeline(timedelta(seconds=12), timedelta(seconds=seconds)))
                state = await reader.read()
                self.assertEqual(seconds, state.track.duration_seconds)
                self.assertEqual(12, state.position_seconds)

    async def test_signed_and_repeated_wraps_and_seeking_back(self) -> None:
        reader = QQMusicSessionReader()
        session = _Session(_Timeline(timedelta(seconds=12), timedelta(microseconds=-169_496_729)))
        reader.session = session
        self.assertEqual(260, (await reader.read()).track.duration_seconds)
        session.timeline.end_time = timedelta(microseconds=26_117_540)
        session.timeline.position = timedelta(microseconds=5_503_270)
        state = await reader.read()
        self.assertEqual(885.111, state.track.duration_seconds)
        self.assertEqual(435, state.position_seconds)
        session.timeline.position = timedelta(seconds=5)
        self.assertEqual(5, (await reader.read()).position_seconds)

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
