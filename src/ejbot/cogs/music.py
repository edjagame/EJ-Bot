"""Music: play YouTube audio in a voice channel, with a per-server queue."""

from __future__ import annotations

import asyncio
import logging
import shlex
import time
from typing import TYPE_CHECKING, Literal

import discord
from discord.ext import commands

from ejbot.errors import UserError
from ejbot.services.music.queue import MAX_QUEUE, GuildQueue, LoopMode, Outcome
from ejbot.services.music.sources import (
    MAX_PLAYLIST,
    MusicError,
    MusicSources,
    StreamInfo,
    Track,
    YouTubeResolver,
)

if TYPE_CHECKING:
    from ejbot.bot import EjBot

log = logging.getLogger(__name__)

IDLE_TIMEOUT = 300.0  # seconds with nothing queued, or nobody listening, before leaving
QUEUE_PREVIEW = 10
NO_MENTIONS = discord.AllowedMentions.none()


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "live"
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"


def track_line(track: Track) -> str:
    title = discord.utils.escape_markdown(track.title)
    if track.url:
        title = f"[{title}](<{track.url}>)"
    return f"{title} ({format_duration(track.duration)})"


def ffmpeg_source(info: StreamInfo) -> discord.FFmpegOpusAudio:
    before = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
    if info.headers:
        header_text = "".join(f"{k}: {v}\r\n" for k, v in info.headers.items())
        before += f" -headers {shlex.quote(header_text)}"
    # Opus from YouTube is passed straight through; anything else is encoded.
    codec = "copy" if info.codec == "opus" else None
    return discord.FFmpegOpusAudio(info.url, codec=codec, before_options=before, options="-vn")


class _Disconnected(Exception):
    """The voice connection went away under the player."""


class GuildPlayer:
    """Plays one guild's queue through its voice client."""

    def __init__(
        self,
        cog: Music,
        voice: discord.VoiceClient,
        channel: discord.abc.Messageable,
    ) -> None:
        self.cog = cog
        self.voice = voice
        self.guild_id = voice.guild.id
        self.channel = channel  # where "now playing" and errors are posted
        self.queue = GuildQueue()
        self._wake = asyncio.Event()
        self._skipped = False
        self._started_at: float | None = None
        self._paused_at: float | None = None
        self._alone_task: asyncio.Task | None = None
        self._closed = False
        self._task = asyncio.create_task(self._run())

    # Queue control

    def add(self, tracks: list[Track]) -> int:
        added = self.queue.add(tracks)
        self._wake.set()
        return added

    def skip(self) -> None:
        self._skipped = True
        self.voice.stop()  # fires the after callback, which moves on

    def pause(self) -> None:
        if self._paused_at is None:
            self._paused_at = time.monotonic()
        self.voice.pause()

    def resume(self) -> None:
        if self._paused_at is not None and self._started_at is not None:
            self._started_at += time.monotonic() - self._paused_at
        self._paused_at = None
        self.voice.resume()

    def elapsed(self) -> float:
        if self._started_at is None:
            return 0.0
        return (self._paused_at or time.monotonic()) - self._started_at

    # Playback loop

    async def _run(self) -> None:
        outcome: Outcome | None = None
        try:
            while not self._closed:
                self._wake.clear()
                track = self.queue.next(outcome)
                outcome = None
                if track is None:
                    try:
                        await asyncio.wait_for(self._wake.wait(), IDLE_TIMEOUT)
                    except TimeoutError:
                        await self.announce("Nothing queued for 5 minutes, so I left.")
                        break
                    continue
                outcome = await self._play(track)
        except _Disconnected:
            pass
        except Exception:
            log.exception("Music player for guild %s crashed", self.guild_id)
            await self.announce("Playback stopped because of an error. It has been logged.")
        finally:
            if not self._closed:
                # Shielded so a cancel during this await can't leave the bot connected.
                await asyncio.shield(self._close())

    async def _play(self, track: Track) -> Outcome:
        try:
            info = await self.cog.sources.stream(track)
            source = ffmpeg_source(info)
        except MusicError as e:
            await self.announce(f"Couldn't play {track_line(track)}: {e} Skipping.")
            return Outcome.FAILED
        if not self.voice.is_connected():
            source.cleanup()
            raise _Disconnected

        loop = asyncio.get_running_loop()
        done: asyncio.Future[Exception | None] = loop.create_future()

        def after(error: Exception | None) -> None:
            loop.call_soon_threadsafe(lambda: done.done() or done.set_result(error))

        self._skipped = False
        self._paused_at = None
        self._started_at = time.monotonic()
        self.voice.play(source, after=after)
        await self.announce(f"Now playing {track_line(track)}, requested by <@{track.requester_id}>")
        try:
            error = await done
        finally:
            self._started_at = None
            self._paused_at = None

        if self._skipped:
            return Outcome.SKIPPED
        if error is not None:
            log.warning("Track %s failed: %s", track.url or track.query, error)
            await self.announce(f"Playback of {track_line(track)} failed. Skipping.")
            return Outcome.FAILED
        return Outcome.FINISHED

    async def announce(self, text: str) -> None:
        try:
            await self.channel.send(text, allowed_mentions=NO_MENTIONS, suppress_embeds=True)
        except discord.HTTPException as e:
            log.warning("Couldn't post music message in guild %s: %s", self.guild_id, e)

    # Leaving

    def listeners(self) -> list[discord.Member]:
        channel = self.voice.channel
        return [m for m in getattr(channel, "members", []) if not m.bot]

    def check_alone(self) -> None:
        """Start or cancel the leave timer as people join and leave the channel."""
        if self._closed:
            return
        if self.listeners():
            if self._alone_task is not None:
                self._alone_task.cancel()
                self._alone_task = None
        elif self._alone_task is None or self._alone_task.done():
            self._alone_task = asyncio.create_task(self._leave_when_alone())

    async def _leave_when_alone(self) -> None:
        await asyncio.sleep(IDLE_TIMEOUT)
        if not self.listeners():
            await self.announce("Nobody's listening, so I left.")
            await self.destroy()

    async def destroy(self) -> None:
        """Stop playback, leave the channel and forget this player."""
        if self._closed:
            return
        if self._task is not asyncio.current_task():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self._close()

    async def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.cog.players.pop(self.guild_id, None)
        if self._alone_task is not None and self._alone_task is not asyncio.current_task():
            self._alone_task.cancel()
        self.voice.stop()
        try:
            await self.voice.disconnect(force=True)
        except Exception:
            log.exception("Error leaving voice in guild %s", self.guild_id)


class Music(commands.Cog):
    def __init__(self, bot: EjBot, sources: MusicSources | None = None) -> None:
        self.bot = bot
        self.sources = sources or MusicSources(
            YouTubeResolver(cookies_file=bot.settings.ytdlp_cookies_file)
        )
        self.players: dict[int, GuildPlayer] = {}
        self._connect_lock = asyncio.Lock()

    async def cog_unload(self) -> None:
        for player in list(self.players.values()):
            await player.destroy()

    async def cog_check(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            raise commands.NoPrivateMessage()
        return True

    # Helpers

    @staticmethod
    def _author_channel(ctx: commands.Context) -> discord.abc.GuildChannel:
        state = getattr(ctx.author, "voice", None)
        if state is None or state.channel is None:
            raise UserError("Join a voice channel first.")
        return state.channel

    def _player(self, ctx: commands.Context) -> GuildPlayer:
        """The guild's player, if the author is listening to it."""
        player = self.players.get(ctx.guild.id)
        if player is None:
            raise UserError("I'm not playing anything.")
        channel = self._author_channel(ctx)
        if channel != player.voice.channel:
            raise UserError(f"Join {player.voice.channel.mention} to control the music.")
        return player

    async def _connect(self, ctx: commands.Context, channel) -> GuildPlayer:
        async with self._connect_lock:
            player = self.players.get(ctx.guild.id)
            if player is not None:
                return player
            perms = channel.permissions_for(ctx.guild.me)
            if not (perms.connect and perms.speak):
                raise UserError(f"I need permission to join and speak in {channel.mention}.")
            if ctx.guild.voice_client is not None:  # left over from a crash or reload
                await ctx.guild.voice_client.disconnect(force=True)
            try:
                voice = await channel.connect(self_deaf=True)
            except (TimeoutError, discord.ClientException) as e:
                log.warning("Couldn't join voice in guild %s: %s", ctx.guild.id, e)
                raise UserError(f"Couldn't join {channel.mention}. Try again in a moment.") from e
            player = GuildPlayer(self, voice, ctx.channel)
            self.players[ctx.guild.id] = player
            return player

    async def _reply(self, ctx: commands.Context, text: str) -> None:
        await ctx.reply(
            text, mention_author=False, allowed_mentions=NO_MENTIONS, suppress_embeds=True
        )

    # Commands

    @commands.hybrid_command(help="Play a YouTube link, playlist or search.")
    async def play(self, ctx: commands.Context, *, query: str) -> None:
        channel = self._author_channel(ctx)
        player = self.players.get(ctx.guild.id)
        if player is not None and player.voice.channel != channel:
            raise UserError(f"I'm playing in {player.voice.channel.mention}. Join it to add music.")
        if player is not None and len(player.queue.pending) >= MAX_QUEUE:
            raise UserError(f"The queue is full ({MAX_QUEUE} tracks).")

        await ctx.defer()
        try:
            result = await self.sources.resolve(query, ctx.author.id)
        except MusicError as e:
            raise UserError(str(e)) from e

        player = await self._connect(ctx, channel)
        if player.voice.channel != channel:
            raise UserError(f"I'm playing in {player.voice.channel.mention}. Join it to add music.")
        position = len(player.queue.pending) + 1
        added = player.add(result.tracks)
        player.check_alone()

        if added == 0:
            raise UserError(f"The queue is full ({MAX_QUEUE} tracks).")
        if result.playlist_title is not None:
            title = discord.utils.escape_markdown(result.playlist_title)
            text = f"Queued {added} tracks from **{title}**."
            if result.truncated:
                text += f" Only the first {MAX_PLAYLIST} are taken from a playlist."
        else:
            text = f"Queued {track_line(result.tracks[0])}"
            if player.queue.current is not None:
                text += f" at position {position}"
            text += "."
        if added < len(result.tracks):
            text += f" The queue is full, so {len(result.tracks) - added} were left out."
        await self._reply(ctx, text)

    @commands.hybrid_command(help="Pause the current track.")
    async def pause(self, ctx: commands.Context) -> None:
        player = self._player(ctx)
        if not player.voice.is_playing():
            raise UserError("Nothing is playing.")
        player.pause()
        await self._reply(ctx, "Paused.")

    @commands.hybrid_command(help="Resume a paused track.")
    async def resume(self, ctx: commands.Context) -> None:
        player = self._player(ctx)
        if not player.voice.is_paused():
            raise UserError("I'm not paused.")
        player.resume()
        await self._reply(ctx, "Resumed.")

    @commands.hybrid_command(help="Skip to the next track.")
    async def skip(self, ctx: commands.Context) -> None:
        player = self._player(ctx)
        current = player.queue.current
        if current is None or not (player.voice.is_playing() or player.voice.is_paused()):
            raise UserError("Nothing is playing.")
        player.skip()
        await self._reply(ctx, f"Skipped {track_line(current)}.")

    @commands.hybrid_command(name="queue", help="Show what's playing and up next.")
    async def show_queue(self, ctx: commands.Context) -> None:
        player = self.players.get(ctx.guild.id)
        if player is None or (player.queue.current is None and not player.queue.pending):
            await self._reply(ctx, "The queue is empty.")
            return
        lines = []
        if player.queue.current is not None:
            lines.append(f"**Now:** {track_line(player.queue.current)}")
        pending = player.queue.pending
        for i, track in enumerate(pending[:QUEUE_PREVIEW], start=1):
            lines.append(f"`{i}.` {track_line(track)}")
        if len(pending) > QUEUE_PREVIEW:
            lines.append(f"…and {len(pending) - QUEUE_PREVIEW} more.")
        if player.queue.loop is not LoopMode.OFF:
            lines.append(f"Loop: {player.queue.loop}")
        await self._reply(ctx, "\n".join(lines))

    @commands.hybrid_command(help="Remove a track from the queue by its number.")
    async def remove(self, ctx: commands.Context, position: int) -> None:
        player = self._player(ctx)
        try:
            track = player.queue.remove(position)
        except IndexError:
            count = len(player.queue.pending)
            raise UserError(
                f"There's no track {position}. The queue has {count}." if count else "The queue is empty."
            ) from None
        await self._reply(ctx, f"Removed {track_line(track)}.")

    @commands.hybrid_command(help="Empty the queue but keep the current track playing.")
    async def clear(self, ctx: commands.Context) -> None:
        player = self._player(ctx)
        count = player.queue.clear()
        await self._reply(ctx, f"Cleared {count} track{'s' if count != 1 else ''}.")

    @commands.hybrid_command(aliases=["np"], help="Show the current track.")
    async def nowplaying(self, ctx: commands.Context) -> None:
        player = self.players.get(ctx.guild.id)
        track = player.queue.current if player else None
        if track is None:
            raise UserError("Nothing is playing.")
        elapsed = format_duration(player.elapsed())
        total = format_duration(track.duration)
        state = " (paused)" if player.voice.is_paused() else ""
        await self._reply(
            ctx,
            f"{track_line(track)}\n{elapsed} / {total}{state}, requested by <@{track.requester_id}>",
        )

    @commands.hybrid_command(help="Repeat nothing, the current track, or the whole queue.")
    async def loop(
        self, ctx: commands.Context, mode: Literal["off", "track", "queue"] | None = None
    ) -> None:
        player = self._player(ctx)
        if mode is None:
            await self._reply(ctx, f"Loop is {player.queue.loop}.")
            return
        player.queue.loop = LoopMode(mode)
        await self._reply(ctx, f"Loop set to {mode}.")

    @commands.hybrid_command(aliases=["stop"], help="Clear the queue and leave the voice channel.")
    async def leave(self, ctx: commands.Context) -> None:
        player = self._player(ctx)
        await player.destroy()
        await self._reply(ctx, "Bye.")

    # Events

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        player = self.players.get(member.guild.id)
        if player is None:
            return
        if self.bot.user is not None and member.id == self.bot.user.id and after.channel is None:
            await player.destroy()  # kicked or disconnected
            return
        player.check_alone()


async def setup(bot: EjBot) -> None:
    await bot.add_cog(Music(bot))
