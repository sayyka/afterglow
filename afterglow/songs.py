"""Finds out what is playing (Shazam) and its words (LRCLIB). Both are free."""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass

from . import __version__


@dataclass
class Song:
    title: str
    artist: str
    genre: str = ""
    cover_url: str = ""
    offset: float | None = None  # seconds into the song when the clip began

    @property
    def key(self) -> str:
        """Same song, same key, even when Shazam returns a different edition."""
        title = re.sub(r"[\(\[].*?[\)\]]|\s-\s.*$", "", self.title)
        first = re.split(r",|&| feat\.? | ft\.? ", self.artist, flags=re.I)[0]
        tidy = lambda s: " ".join(re.findall(r"\w+", s.lower()))  # noqa: E731
        return f"{tidy(title) or tidy(self.title)} | {tidy(first)}"


@dataclass
class Lyrics:
    plain: str
    timed: list[tuple[float, str]]  # (seconds, line), empty when LRCLIB has no timings


def read_timings(text: str | None) -> list[tuple[float, str]]:
    """[01:23.45] style lines, in order. A line can carry several times."""
    out = []
    for line in (text or "").splitlines():
        times = re.findall(r"\[(\d+):(\d+(?:\.\d+)?)\]", line)
        words = re.sub(r"\[[^\]]*\]", "", line).strip()
        out += [(int(m) * 60 + float(s), words) for m, s in times]
    return sorted(out)


class SongFinder:
    def __init__(self) -> None:
        self._shazam = None

    async def identify(self, wav: bytes) -> Song | None:
        if self._shazam is None:
            from shazamio import Shazam

            self._shazam = Shazam()
        answer = await self._shazam.recognize(wav)
        track = (answer or {}).get("track")
        if not track or not track.get("title"):
            return None
        return Song(
            title=track["title"],
            artist=track.get("subtitle") or "",
            genre=(track.get("genres") or {}).get("primary") or "",
            cover_url=(track.get("images") or {}).get("coverart") or "",
            offset=next((m["offset"] for m in answer.get("matches") or [] if "offset" in m), None),
        )

    async def lyrics(self, song: Song) -> Lyrics | None:
        import aiohttp

        title, artist = song.key.split(" | ")
        timeout = aiohttp.ClientTimeout(total=8)
        headers = {"User-Agent": f"Afterglow/{__version__}"}
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as web:
            async with web.get(
                "https://lrclib.net/api/search",
                params={"track_name": title, "artist_name": artist},
            ) as reply:
                if reply.status != 200:
                    return None
                results = await reply.json()
        return best_lyrics(song, results)

    async def cover(self, song: Song) -> str | None:
        """The sleeve picture as a data: link, so the window loads nothing remote."""
        import aiohttp

        if not song.cover_url.startswith("https://"):
            return None
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as web:
            async with web.get(song.cover_url) as reply:
                kind = reply.content_type
                if reply.status != 200 or kind not in ("image/jpeg", "image/png", "image/webp"):
                    return None
                data = bytearray()
                async for chunk in reply.content.iter_chunked(65536):
                    data += chunk
                    if len(data) > 5_000_000:
                        return None
        return f"data:{kind};base64,{base64.b64encode(data).decode()}"


def best_lyrics(song: Song, results: list[dict]) -> Lyrics | None:
    """Prefer the same title over remixes and live takes, then one with timings."""
    results = [r for r in results if r.get("plainLyrics") or r.get("syncedLyrics")]
    if not results:
        return None

    def rank(r: dict) -> tuple:
        theirs = Song(r.get("trackName") or "", r.get("artistName") or "")
        same_words = (r.get("trackName") or "").lower() == song.title.lower()
        return theirs.key == song.key, bool(r.get("syncedLyrics")), same_words

    best = max(results, key=rank)
    timed = read_timings(best.get("syncedLyrics"))
    plain = best.get("plainLyrics") or "\n".join(words for _, words in timed)
    return Lyrics(plain, timed)
