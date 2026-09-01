from __future__ import annotations

import unittest

from pixelbar.models import Track
from pixelbar.qq_music import normalize, score_candidate


class MatchingTests(unittest.TestCase):
    def test_normalizes_punctuation_and_version_suffix(self) -> None:
        self.assertEqual("夜曲", normalize(" 夜曲（Live版） "))

    def test_prefers_exact_title_artist_and_duration(self) -> None:
        track = Track("夜曲", "周杰伦", duration_seconds=226)
        exact = {"name": "夜曲", "singer": [{"name": "周杰伦"}], "interval": 226}
        wrong = {"name": "夜曲", "singer": [{"name": "其他歌手"}], "interval": 180}
        self.assertGreater(score_candidate(track, exact), score_candidate(track, wrong))


if __name__ == "__main__":
    unittest.main()
