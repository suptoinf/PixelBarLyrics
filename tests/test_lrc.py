from __future__ import annotations

import unittest

from pixelbar.lrc import LyricTimeline, parse_lrc


class LrcTests(unittest.TestCase):
    def test_parses_multiple_timestamps_and_fraction_precision(self) -> None:
        lines = parse_lrc("[00:01.5][00:03.050]你好\n[00:02.00]世界")
        self.assertEqual([(1.5, "你好"), (2.0, "世界"), (3.05, "你好")], [(x.time_seconds, x.text) for x in lines])

    def test_applies_offset_and_ignores_metadata(self) -> None:
        lines = parse_lrc("[ar:歌手]\n[offset:+500]\n[00:01.00]一句")
        self.assertEqual(1.5, lines[0].time_seconds)

    def test_timeline_selects_current_line(self) -> None:
        timeline = LyricTimeline(parse_lrc("[00:01.00]A\n[00:02.00]B"))
        self.assertIsNone(timeline.at(0.9))
        self.assertEqual("A", timeline.at(1.9).text)
        self.assertEqual("B", timeline.at(2.0).text)


if __name__ == "__main__":
    unittest.main()
