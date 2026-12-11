import asyncio

import pytest
import yt_dlp

from ejbot.bot import EjBot
from ejbot.cogs.music import ffmpeg_source, format_duration
from ejbot.services.music.queue import MAX_QUEUE, GuildQueue, LoopMode, Outcome
from ejbot.services.music.sources import (
    MAX_PLAYLIST,
    MusicError,
    MusicSources,
    StreamInfo,
    Track,
    YouTubeResolver,
    as_url,
    single_video_url,
)
from test_bot import make_settings


def track(name: str, **kw) -> Track:
    return Track(title=name, url=f"https://youtu.be/{name}", query=name, duration=60, requester_id=1, **kw)


def titles(tracks):
    return [t.title for t in tracks]


# Queue


def test_queue_plays_in_order_then_stops():
    q = GuildQueue()
    q.add([track("a"), track("b")])
    assert q.next(None).title == "a"
    assert q.next(Outcome.FINISHED).title == "b"
    assert q.next(Outcome.FINISHED) is None
    assert q.current is None


def test_loop_track_repeats_only_finished_tracks():
    q = GuildQueue()
    q.loop = LoopMode.TRACK
    q.add([track("a"), track("b"), track("c")])
    q.next(None)
    assert q.next(Outcome.FINISHED).title == "a"
    assert q.next(Outcome.SKIPPED).title == "b"
    assert q.next(Outcome.FAILED).title == "c"


def test_loop_queue_requeues_but_drops_failures():
    q = GuildQueue()
    q.loop = LoopMode.QUEUE
    q.add([track("a"), track("b"), track("c")])
    q.next(None)
    assert q.next(Outcome.FINISHED).title == "b"  # a goes to the back
    assert q.next(Outcome.FAILED).title == "c"  # b is dropped
    assert q.next(Outcome.SKIPPED).title == "a"
    assert titles(q.pending) == ["c"]


def test_loop_queue_with_one_track_repeats_it():
    q = GuildQueue()
    q.loop = LoopMode.QUEUE
    q.add([track("a")])
    q.next(None)
    assert q.next(Outcome.FINISHED).title == "a"


def test_remove_and_clear():
    q = GuildQueue()
    q.add([track("a"), track("b"), track("c")])
    assert q.remove(2).title == "b"
    assert titles(q.pending) == ["a", "c"]
    for bad in (0, 3, -1):
        with pytest.raises(IndexError):
            q.remove(bad)
    assert q.clear() == 2
    assert q.pending == []


def test_queue_is_capped():
    q = GuildQueue()
    assert q.add([track(str(i)) for i in range(MAX_QUEUE + 5)]) == MAX_QUEUE
    assert q.add([track("x")]) == 0


# Input classification


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("never gonna give you up", None),
        ("ac/dc", None),
        ("rock.mp3", None),
        ("youtu.be/dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ"),
        ("www.youtube.com/watch?v=abc", "https://www.youtube.com/watch?v=abc"),
        ("https://example.com/a.mp3", "https://example.com/a.mp3"),
        ("spotify:track:123", "spotify:track:123"),
    ],
)
def test_as_url(text, expected):
    assert as_url(text) == expected


def test_single_video_url_drops_playlist():
    url = "https://www.youtube.com/watch?v=abc&list=PL1&index=3"
    assert single_video_url(url) == "https://www.youtube.com/watch?v=abc"
    playlist = "https://www.youtube.com/playlist?list=PL1"
    assert single_video_url(playlist) == playlist


class FakeExtract:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def __call__(self, target, options):
        self.calls.append((target, options))
        if self.error:
            raise self.error
        return self.result


def sources(extract) -> MusicSources:
    return MusicSources(YouTubeResolver(extract=extract))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("https://open.spotify.com/track/123", "Spotify"),
        ("spotify:track:123", "Spotify"),
        ("https://example.com/a.mp3", "only play YouTube"),
        ("file:///etc/passwd", "only play YouTube"),
        ("http://127.0.0.1:8080/", "only play YouTube"),
    ],
)
def test_non_youtube_urls_are_rejected_without_calling_ytdlp(text, message):
    extract = FakeExtract()
    with pytest.raises(MusicError, match=message):
        asyncio.run(sources(extract).resolve(text, 1))
    assert extract.calls == []


def test_search_uses_ytsearch_and_only_youtube_extractors():
    extract = FakeExtract(
        {"_type": "playlist", "entries": [{"id": "abc", "title": "Song", "duration": 212}]}
    )
    result = asyncio.run(sources(extract).resolve("some song", 7))
    target, options = extract.calls[0]
    assert target == "ytsearch1:some song"
    assert options["allowed_extractors"] == [r"youtube.*"]
    assert options["noplaylist"] is True
    [t] = result.tracks
    assert (t.title, t.url, t.duration, t.requester_id) == (
        "Song",
        "https://www.youtube.com/watch?v=abc",
        212,
        7,
    )
    assert result.playlist_title is None


def test_search_with_no_results():
    extract = FakeExtract({"_type": "playlist", "entries": []})
    with pytest.raises(MusicError, match="No results"):
        asyncio.run(sources(extract).resolve("zzzz", 1))


def test_watch_link_in_playlist_queues_only_the_video():
    extract = FakeExtract({"id": "abc", "title": "Song", "webpage_url": "https://www.youtube.com/watch?v=abc"})
    result = asyncio.run(sources(extract).resolve("https://youtube.com/watch?v=abc&list=PL1", 1))
    assert extract.calls[0][0] == "https://youtube.com/watch?v=abc"
    assert titles(result.tracks) == ["Song"]


def test_playlist_is_capped_and_skips_unplayable():
    entries = [{"id": f"v{i}", "title": f"T{i}", "url": f"https://www.youtube.com/watch?v=v{i}"} for i in range(MAX_PLAYLIST + 1)]
    entries[0]["title"] = "[Deleted video]"
    extract = FakeExtract({"_type": "playlist", "title": "Mix", "entries": entries})
    result = asyncio.run(sources(extract).resolve("https://www.youtube.com/playlist?list=PL1", 1))
    assert extract.calls[0][1]["playlistend"] == MAX_PLAYLIST + 1
    assert len(result.tracks) == MAX_PLAYLIST - 1
    assert result.playlist_title == "Mix"
    assert result.truncated is True


def test_ytdlp_errors_become_short_messages():
    error = yt_dlp.utils.DownloadError("ERROR: [youtube] abc: Video unavailable\nmore detail")
    with pytest.raises(MusicError, match=r"^Video unavailable$"):
        asyncio.run(sources(FakeExtract(error=error)).resolve("https://youtu.be/abc", 1))


def test_stream_fills_in_a_searched_track():
    extract = FakeExtract(
        {
            "url": "https://rr1.googlevideo.com/x",
            "acodec": "opus",
            "http_headers": {"User-Agent": "UA"},
            "webpage_url": "https://www.youtube.com/watch?v=abc",
            "duration": 100,
        }
    )
    t = Track(title="q", url=None, query="q", duration=None, requester_id=1)
    info = asyncio.run(sources(extract).stream(t))
    assert extract.calls[0][0] == "ytsearch1:q"
    assert "format" in extract.calls[0][1]
    assert info.codec == "opus"
    assert (t.url, t.duration) == ("https://www.youtube.com/watch?v=abc", 100)


# Cog helpers


def test_format_duration():
    assert format_duration(None) == "live"
    assert format_duration(65) == "1:05"
    assert format_duration(3725) == "1:02:05"


def test_ffmpeg_source_copies_opus_and_passes_headers(monkeypatch):
    seen = {}

    class FakeAudio:
        def __init__(self, url, **kw):
            seen.update(url=url, **kw)

    monkeypatch.setattr("discord.FFmpegOpusAudio", FakeAudio)
    ffmpeg_source(StreamInfo(url="u", codec="opus", headers={"User-Agent": "A B"}))
    assert seen["codec"] == "copy"
    assert "-reconnect 1" in seen["before_options"]
    assert "-headers 'User-Agent: A B\r\n'" in seen["before_options"]
    ffmpeg_source(StreamInfo(url="u", codec="mp4a.40.2"))
    assert seen["codec"] is None


def test_music_cog_registers_commands():
    bot = EjBot(make_settings())
    asyncio.run(bot.load_extension("ejbot.cogs.music"))
    names = {"play", "pause", "resume", "skip", "queue", "remove", "clear", "nowplaying", "loop", "leave"}
    assert names <= {c.name for c in bot.commands}
    assert {"np", "stop"} <= set(bot.all_commands)
    assert names <= {c.name for c in bot.tree.get_commands()}


# Player loop, with a fake voice client


class FakeVoice:
    """Finishes each track straight away from another thread, like discord.py does."""

    def __init__(self, fail=()):
        self.guild = type("G", (), {"id": 1})()
        self.channel = None
        self.played = []
        self.disconnected = False
        self.fail = set(fail)
        self.hold = False  # keep the track "playing" until stop()
        self._after = None

    def is_connected(self):
        return not self.disconnected

    def play(self, source, after):
        import threading

        self.played.append(source)
        self._after = after
        if not self.hold:
            error = Exception("ffmpeg died") if source in self.fail else None
            threading.Thread(target=after, args=(error,)).start()

    def stop(self):
        if self._after is not None:
            after, self._after = self._after, None
            after(None)

    def pause(self):
        pass

    def resume(self):
        pass

    async def disconnect(self, *, force):
        self.disconnected = True


class FakeSources:
    def __init__(self, broken=()):
        self.broken = set(broken)

    async def stream(self, t):
        if t.title in self.broken:
            raise MusicError("Video unavailable")
        return StreamInfo(url=t.title, codec="opus")


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def send(self, text, **kw):
        self.sent.append(text)


def make_player(monkeypatch, voice, sources_=None):
    from ejbot.cogs import music

    monkeypatch.setattr(music, "ffmpeg_source", lambda info: info.url)
    cog = type("Cog", (), {})()
    cog.sources = sources_ or FakeSources()
    cog.players = {}
    channel = FakeChannel()
    player = music.GuildPlayer(cog, voice, channel)
    cog.players[1] = player
    return music, cog, player, channel


async def wait_until(predicate, timeout=2.0):
    async def poll():
        while not predicate():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout)


def test_player_plays_queue_skipping_failures(monkeypatch):
    async def main():
        voice = FakeVoice(fail={"c"})
        _, _, player, channel = make_player(monkeypatch, voice, FakeSources(broken={"b"}))
        player.add([track("a"), track("b"), track("c"), track("d")])
        await wait_until(lambda: voice.played == ["a", "c", "d"] and player.queue.current is None)
        text = "\n".join(channel.sent)
        assert "Couldn't play" in text and "Video unavailable" in text
        assert "Playback of" in text  # c's FFmpeg error
        await player.destroy()

    asyncio.run(main())


def test_skip_moves_on_and_leave_disconnects(monkeypatch):
    async def main():
        voice = FakeVoice()
        voice.hold = True
        _, cog, player, _ = make_player(monkeypatch, voice)
        player.queue.loop = LoopMode.TRACK
        player.add([track("a"), track("b")])
        await wait_until(lambda: voice.played == ["a"])
        player.skip()  # loop track must not repeat a skipped track
        await wait_until(lambda: voice.played == ["a", "b"])
        await player.destroy()
        assert voice.disconnected and cog.players == {}
        await player.destroy()  # idempotent

    asyncio.run(main())


def test_player_leaves_when_idle(monkeypatch):
    async def main():
        voice = FakeVoice()
        music, cog, player, channel = make_player(monkeypatch, voice)
        monkeypatch.setattr(music, "IDLE_TIMEOUT", 0.05)
        player.add([track("a")])
        await wait_until(lambda: voice.disconnected)
        assert cog.players == {}
        assert "Nothing queued" in channel.sent[-1]

    asyncio.run(main())
