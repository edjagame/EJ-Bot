"""Turn what a user typed into Tracks, and Tracks into playable stream URLs.

Every yt-dlp call blocks, so the async methods here run it in a worker thread.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlencode, urlsplit

import yt_dlp

MAX_PLAYLIST = 200  # tracks taken from one playlist link

YOUTUBE_HOSTS = {"youtube.com", "youtu.be", "youtube-nocookie.com"}
SPOTIFY_HOSTS = {"open.spotify.com", "spotify.link"}
_HOST_PREFIXES = ("www.", "m.", "music.")

# Placeholders YouTube leaves in playlists for videos that can't be played.
_UNPLAYABLE_TITLES = {"[Deleted video]", "[Private video]"}

# Best Opus audio first, so FFmpeg can pass it through without re-encoding.
STREAM_FORMAT = "bestaudio[acodec=opus]/bestaudio/best[acodec!=none]"


class MusicError(Exception):
    """A problem to show to the user as-is."""


@dataclass
class Track:
    title: str
    url: str | None  # page URL; None until a search has been resolved
    query: str  # what to search for when there's no URL
    duration: int | None  # seconds; None for live streams or when unknown
    requester_id: int
    source: str = "youtube"


@dataclass(frozen=True)
class ResolveResult:
    tracks: list[Track]
    playlist_title: str | None = None  # set when the input was a playlist
    truncated: bool = False  # the playlist had more than MAX_PLAYLIST tracks


@dataclass(frozen=True)
class StreamInfo:
    url: str
    codec: str | None
    headers: dict[str, str] = field(default_factory=dict)
    title: str | None = None
    page_url: str | None = None
    duration: int | None = None


class Resolver(Protocol):
    def can_handle(self, text: str) -> bool: ...

    def resolve(self, text: str, requester_id: int) -> ResolveResult: ...


Extract = Callable[[str, dict[str, Any]], dict[str, Any]]


def _extract_with_ytdlp(target: str, options: dict[str, Any]) -> dict[str, Any]:
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(target, download=False)
    if info is None:
        raise MusicError("Nothing found.")
    return ydl.sanitize_info(info)


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    for prefix in _HOST_PREFIXES:
        if host.startswith(prefix):
            return host[len(prefix):]
    return host


def as_url(text: str) -> str | None:
    """The input as a URL, or None if it's a search.

    Bare links like "youtu.be/abc" count as URLs only for hosts we recognise, so a
    search such as "ac/dc" isn't mistaken for one.
    """
    text = text.strip()
    if any(c.isspace() for c in text):
        return None
    if re.match(r"^[a-z][a-z0-9+.-]*://", text, re.IGNORECASE):
        return text
    if text.lower().startswith("spotify:"):
        return text
    candidate = "https://" + text
    if _host(candidate) in YOUTUBE_HOSTS | SPOTIFY_HOSTS:
        return candidate
    return None


def is_spotify(url: str) -> bool:
    return url.lower().startswith("spotify:") or _host(url) in SPOTIFY_HOSTS


def is_youtube(url: str) -> bool:
    return urlsplit(url).scheme.lower() in ("http", "https") and _host(url) in YOUTUBE_HOSTS


def single_video_url(url: str) -> str:
    """Drop the playlist from a watch?v=…&list=… link so only that video is queued."""
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    if parts.path == "/watch" and "v" in query and "list" in query:
        return parts._replace(query=urlencode({"v": query["v"][0]})).geturl()
    return url


def _clean_error(error: Exception) -> str:
    """yt-dlp's "ERROR: [youtube] abc123: Video unavailable" -> "Video unavailable"."""
    text = str(error).strip()
    text = re.sub(r"^ERROR:\s*", "", text)
    text = re.sub(r"^\[[^\]]+\]\s*[^:\s]+:\s*", "", text)
    return text.splitlines()[0] if text else "Unknown error"


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class YouTubeResolver:
    """YouTube links and plain-text searches."""

    def __init__(self, extract: Extract = _extract_with_ytdlp, cookies_file: Path | None = None) -> None:
        self._extract = extract
        self._options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            # Only YouTube's own extractors, never the generic one that fetches any page.
            "allowed_extractors": [r"youtube.*"],
        }
        if cookies_file is not None:
            self._options["cookiefile"] = str(cookies_file)

    def can_handle(self, text: str) -> bool:
        url = as_url(text)
        return url is None or is_youtube(url)

    def resolve(self, text: str, requester_id: int) -> ResolveResult:
        url = as_url(text)
        if url is None:
            return self._search(text.strip(), requester_id)
        info = self._run(
            single_video_url(url),
            extract_flat="in_playlist",
            playlistend=MAX_PLAYLIST + 1,
        )
        if info.get("_type") == "playlist" or "entries" in info:
            entries = [e for e in info.get("entries") or [] if e]
            tracks = [
                t
                for t in (self._track(e, requester_id) for e in entries[:MAX_PLAYLIST])
                if t.title not in _UNPLAYABLE_TITLES
            ]
            if not tracks:
                raise MusicError("That playlist has no playable videos.")
            return ResolveResult(
                tracks,
                playlist_title=info.get("title") or "playlist",
                truncated=len(entries) > MAX_PLAYLIST,
            )
        return ResolveResult([self._track(info, requester_id)])

    def _search(self, query: str, requester_id: int) -> ResolveResult:
        if not query:
            raise MusicError("Give me a link or something to search for.")
        info = self._run(f"ytsearch1:{query}", extract_flat="in_playlist")
        entries = [e for e in info.get("entries") or [] if e]
        if not entries:
            raise MusicError(f"No results for “{query}”.")
        track = self._track(entries[0], requester_id)
        track.query = query
        return ResolveResult([track])

    def stream(self, track: Track) -> StreamInfo:
        target = track.url or f"ytsearch1:{track.query}"
        info = self._run(target, format=STREAM_FORMAT)
        if "entries" in info:
            entries = [e for e in info.get("entries") or [] if e]
            if not entries:
                raise MusicError(f"No results for “{track.query}”.")
            info = entries[0]
        url = info.get("url")
        if not url:
            raise MusicError("No playable audio found.")
        return StreamInfo(
            url=url,
            codec=info.get("acodec"),
            headers=dict(info.get("http_headers") or {}),
            title=info.get("title"),
            page_url=info.get("webpage_url"),
            duration=_int_or_none(info.get("duration")),
        )

    def _run(self, target: str, **extra: Any) -> dict[str, Any]:
        try:
            return self._extract(target, {**self._options, **extra})
        except yt_dlp.utils.DownloadError as e:
            raise MusicError(_clean_error(e)) from e

    @staticmethod
    def _track(info: dict[str, Any], requester_id: int) -> Track:
        url = info.get("webpage_url") or info.get("url")
        if not url and info.get("id"):
            url = f"https://www.youtube.com/watch?v={info['id']}"
        title = info.get("title") or url or "Unknown title"
        return Track(
            title=title,
            url=url,
            query=title,
            duration=_int_or_none(info.get("duration")),
            requester_id=requester_id,
        )


class MusicSources:
    """Picks the resolver for an input and runs it off the event loop."""

    def __init__(self, youtube: YouTubeResolver) -> None:
        self.youtube = youtube

    async def resolve(self, text: str, requester_id: int) -> ResolveResult:
        url = as_url(text)
        if url is not None and is_spotify(url):
            raise MusicError("Spotify links aren't supported yet. Search by song name instead.")
        if not self.youtube.can_handle(text):
            raise MusicError("I can only play YouTube links or searches.")
        return await asyncio.to_thread(self.youtube.resolve, text, requester_id)

    async def stream(self, track: Track) -> StreamInfo:
        info = await asyncio.to_thread(self.youtube.stream, track)
        # A queued search becomes a real video once played, so loops replay the same one.
        if track.url is None and info.page_url:
            track.url = info.page_url
        if track.duration is None:
            track.duration = info.duration
        return info
