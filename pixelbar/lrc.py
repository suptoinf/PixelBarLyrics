from __future__ import annotations

import bisect
import re
from collections import defaultdict

from .models import LyricLine


_TIMESTAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_OFFSET = re.compile(r"\[offset:([+-]?\d+)\]", re.IGNORECASE)
_METADATA = re.compile(r"^\[(?:ar|al|ti|by|re|ve|length|kana):", re.IGNORECASE)


def parse_lrc(text: str) -> tuple[LyricLine, ...]:
    """Parse ordinary and multi-timestamp LRC into a sorted immutable timeline."""
    if not text:
        return ()

    offset_match = _OFFSET.search(text)
    offset_seconds = (int(offset_match.group(1)) / 1000.0) if offset_match else 0.0
    grouped: dict[float, list[str]] = defaultdict(list)

    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip().lstrip("\ufeff")
        if not line or _METADATA.match(line) or _OFFSET.match(line):
            continue
        stamps = list(_TIMESTAMP.finditer(line))
        if not stamps:
            continue
        lyric = _TIMESTAMP.sub("", line).strip()
        if not lyric:
            continue
        for stamp in stamps:
            minutes = int(stamp.group(1))
            seconds = int(stamp.group(2))
            fraction_raw = stamp.group(3) or "0"
            fraction = int(fraction_raw) / (10 ** len(fraction_raw))
            timestamp = max(0.0, minutes * 60 + seconds + fraction + offset_seconds)
            if lyric not in grouped[timestamp]:
                grouped[timestamp].append(lyric)

    return tuple(
        LyricLine(time_seconds=timestamp, text=" / ".join(grouped[timestamp]))
        for timestamp in sorted(grouped)
    )


class LyricTimeline:
    def __init__(self, lines: tuple[LyricLine, ...] | list[LyricLine]):
        self.lines = tuple(lines)
        self._times = tuple(line.time_seconds for line in self.lines)

    def at(self, position_seconds: float) -> LyricLine | None:
        if not self.lines:
            return None
        index = bisect.bisect_right(self._times, max(0.0, position_seconds)) - 1
        return self.lines[index] if index >= 0 else None

    def next_after(self, position_seconds: float) -> LyricLine | None:
        index = bisect.bisect_right(self._times, max(0.0, position_seconds))
        return self.lines[index] if index < len(self.lines) else None
