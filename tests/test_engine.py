from __future__ import annotations

import unittest
from unittest.mock import patch

from pixelbar.engine import LyricSyncEngine
from pixelbar.models import LyricLine, LyricResult, PlaybackState, Track


class LyricProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_line_refreshes_progress_and_pause_without_resending(self) -> None:
        events = []
        engine = LyricSyncEngine(events.append, auto_clock=False)
        reader = self.enterContext(patch("pixelbar.engine.QQMusicSessionReader", autospec=True)).return_value
        reader.manager = object()
        bridge = self.enterContext(patch("pixelbar.engine.AvrcpLyricBridge", autospec=True)).return_value
        client = self.enterContext(patch("pixelbar.engine.QQMusicLyricsClient")).return_value
        self.enterContext(patch("pixelbar.engine.pixelbar_is_paired", return_value=True))
        self.enterContext(patch("pixelbar.engine.asyncio.sleep"))
        client.get_lyrics.return_value = LyricResult((LyricLine(91, "主歌"), LyricLine(96, "下一行")), "测试")
        track = Track("测试歌曲", "测试歌手", duration_seconds=455.857)

        def playback():
            yield PlaybackState(track, 94.2, True)
            yield PlaybackState(track, 94.6, True)
            yield PlaybackState(track, 95.1, True)
            yield PlaybackState(track, 95.1, False)
            yield PlaybackState(track, 95.1, True)
            engine.stop()
            yield PlaybackState(track, 96.2, True)

        reader.read.side_effect = playback()
        await engine._main()

        client.get_lyrics.assert_called_once_with(track)
        self.assertEqual(
            ["01:34 / 07:35", "01:35 / 07:35", "01:35 / 07:35 · 已暂停", "01:35 / 07:35", "01:36 / 07:35"],
            [event.detail for event in events if event.kind == "lyric"],
        )
        self.assertEqual(["主歌", "下一行"], [c.args[0] for c in bridge.update.call_args_list])
