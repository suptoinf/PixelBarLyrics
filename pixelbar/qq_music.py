from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .lrc import parse_lrc
from .models import LyricResult, Track
from .settings import data_dir


_BRACKETED_SUFFIX = re.compile(
    r"[\s\-]*(?:[（(\[].*?(?:live|remix|伴奏|翻唱|cover|版|现场).*?[）)\]]|[（(\[].*?[）)\]])$",
    re.IGNORECASE,
)
_PUNCTUATION = re.compile(r"[^\w\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]+", re.UNICODE)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").casefold().strip()
    value = _BRACKETED_SUFFIX.sub("", value)
    return _PUNCTUATION.sub("", value)


def score_candidate(track: Track, song: dict[str, Any]) -> int:
    title = str(song.get("name") or song.get("songname") or song.get("title") or "")
    singers = song.get("singer") or []
    artist = " ".join(str(item.get("name") or "") for item in singers if isinstance(item, dict))
    wanted_title, got_title = normalize(track.title), normalize(title)
    wanted_artist, got_artist = normalize(track.artist), normalize(artist)
    score = 0
    if wanted_title and wanted_title == got_title:
        score += 70
    elif wanted_title and got_title and (wanted_title in got_title or got_title in wanted_title):
        score += 42
    if wanted_artist and got_artist:
        if wanted_artist == got_artist:
            score += 30
        elif wanted_artist in got_artist or got_artist in wanted_artist:
            score += 20
        elif any(part and part in got_artist for part in re.split(r"[、/&\s]+", normalize(track.artist))):
            score += 14
    duration = float(song.get("interval") or song.get("duration") or 0)
    if duration > 0 and track.duration_seconds > 0:
        difference = abs(duration - track.duration_seconds)
        score += 20 if difference <= 3 else 12 if difference <= 8 else -12 if difference >= 25 else 0
    return score


class QQMusicLyricsClient:
    REFERER = "https://y.qq.com/"
    USER_AGENT = "QQMusic 12.9.0.8 PixelBarLyrics/1.0"

    def __init__(self, cache_directory: Path | None = None, timeout: float = 8.0):
        self.cache_directory = cache_directory or data_dir() / "lyrics"
        self.cache_directory.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout

    def get_lyrics(self, track: Track) -> LyricResult:
        cached = self._read_cache(track)
        if cached:
            return cached

        try:
            result = self._from_qq_music(track)
            if result.lines:
                self._write_cache(track, result)
                return result
        except (OSError, ValueError, KeyError, urllib.error.URLError, json.JSONDecodeError):
            pass

        try:
            result = self._from_lrclib(track)
            if result.lines:
                self._write_cache(track, result)
                return result
        except (OSError, ValueError, KeyError, urllib.error.URLError, json.JSONDecodeError):
            pass
        return LyricResult((), "未找到")

    def _from_qq_music(self, track: Track) -> LyricResult:
        query = f"{track.title} {track.artist}".strip()
        params = urllib.parse.urlencode(
            {"format": "json", "p": 1, "n": 10, "w": query, "cr": 1, "new_json": 1}
        )
        payload = self._fetch_json(f"https://c.y.qq.com/soso/fcgi-bin/client_search_cp?{params}")
        candidates = payload.get("data", {}).get("song", {}).get("list", [])
        if not isinstance(candidates, list) or not candidates:
            return LyricResult((), "QQ音乐")
        ranked = sorted(
            ((score_candidate(track, song), song) for song in candidates if isinstance(song, dict)),
            key=lambda item: item[0],
            reverse=True,
        )
        if not ranked or ranked[0][0] < 55:
            return LyricResult((), "QQ音乐")
        song = ranked[0][1]
        song_mid = str(song.get("mid") or song.get("songmid") or "")
        if not song_mid:
            return LyricResult((), "QQ音乐")
        lyric_params = urllib.parse.urlencode(
            {
                "songmid": song_mid,
                "g_tk": 5381,
                "format": "json",
                "inCharset": "utf8",
                "outCharset": "utf-8",
            }
        )
        lyric_payload = self._fetch_json(
            f"https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg?{lyric_params}"
        )
        raw = self._decode_lyric(str(lyric_payload.get("lyric") or ""))
        singers = song.get("singer") or []
        artist = "/".join(
            str(item.get("name") or "") for item in singers if isinstance(item, dict) and item.get("name")
        )
        return LyricResult(
            parse_lrc(raw),
            "QQ音乐",
            str(song.get("name") or song.get("songname") or ""),
            artist,
        )

    def _from_lrclib(self, track: Track) -> LyricResult:
        params = urllib.parse.urlencode({"track_name": track.title, "artist_name": track.artist})
        payload = self._fetch_json(f"https://lrclib.net/api/search?{params}", referer=None)
        if not isinstance(payload, list):
            return LyricResult((), "LRCLIB")
        best: dict[str, Any] | None = None
        best_score = -1
        for item in payload[:15]:
            if not isinstance(item, dict) or not item.get("syncedLyrics"):
                continue
            pseudo = {
                "name": item.get("trackName") or "",
                "singer": [{"name": item.get("artistName") or ""}],
                "duration": item.get("duration") or 0,
            }
            candidate_score = score_candidate(track, pseudo)
            if candidate_score > best_score:
                best_score, best = candidate_score, item
        if best is None or best_score < 55:
            return LyricResult((), "LRCLIB")
        return LyricResult(
            parse_lrc(str(best.get("syncedLyrics") or "")),
            "LRCLIB",
            str(best.get("trackName") or ""),
            str(best.get("artistName") or ""),
        )

    def _fetch_json(self, url: str, referer: str | None = REFERER) -> Any:
        headers = {"User-Agent": self.USER_AGENT, "Accept": "application/json,text/plain,*/*"}
        if referer:
            headers["Referer"] = referer
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            raw = response.read()
        text = raw.decode("utf-8-sig", errors="replace").strip()
        if text.startswith("callback(") and text.endswith(")"):
            text = text[9:-1]
        return json.loads(text)

    @staticmethod
    def _decode_lyric(value: str) -> str:
        if not value:
            return ""
        try:
            return html.unescape(base64.b64decode(value).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return html.unescape(value)

    def _cache_path(self, track: Track) -> Path:
        digest = hashlib.sha256(track.key.encode("utf-8")).hexdigest()[:24]
        return self.cache_directory / f"{digest}.json"

    def _read_cache(self, track: Track) -> LyricResult | None:
        path = self._cache_path(track)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if time.time() - float(data.get("saved_at", 0)) > 30 * 24 * 3600:
                return None
            lines = parse_lrc(str(data.get("lrc") or ""))
            if not lines:
                return None
            return LyricResult(
                lines,
                str(data.get("provider") or "缓存"),
                str(data.get("matched_title") or ""),
                str(data.get("matched_artist") or ""),
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    def _write_cache(self, track: Track, result: LyricResult) -> None:
        lrc = "\n".join(
            f"[{int(line.time_seconds // 60):02d}:{line.time_seconds % 60:05.2f}]{line.text}"
            for line in result.lines
        )
        payload = {
            "saved_at": time.time(),
            "provider": result.provider,
            "matched_title": result.matched_title,
            "matched_artist": result.matched_artist,
            "lrc": lrc,
        }
        path = self._cache_path(track)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
