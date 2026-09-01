from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(frozen=True, slots=True)
class Track:
    title: str
    artist: str = ""
    album: str = ""
    duration_seconds: float = 0.0
    source_id: str = ""

    @property
    def key(self) -> str:
        return "\x1f".join((self.title.strip(), self.artist.strip(), str(round(self.duration_seconds))))


@dataclass(frozen=True, slots=True)
class PlaybackState:
    track: Track
    position_seconds: float
    is_playing: bool


@dataclass(frozen=True, slots=True)
class LyricLine:
    time_seconds: float
    text: str


@dataclass(frozen=True, slots=True)
class LyricResult:
    lines: tuple[LyricLine, ...]
    provider: str
    matched_title: str = ""
    matched_artist: str = ""


@dataclass(frozen=True, slots=True)
class EngineEvent:
    kind: str
    message: str = ""
    detail: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
