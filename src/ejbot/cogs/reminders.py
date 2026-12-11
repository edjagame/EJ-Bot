"""Reminders: set, list, cancel and deliver."""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from ejbot.errors import UserError
from ejbot.services.reminders import MAX_MESSAGE, MAX_PENDING, Reminder, ReminderStore, Scheduler
from ejbot.services.timeparse import TimeError, get_timezone, parse_reminder

if TYPE_CHECKING:
    from ejbot.bot import EjBot

log = logging.getLogger(__name__)

PREVIEW = 40  # characters per message in the list, so 25 reminders fit in one reply


class Reminders(commands.Cog):
    def __init__(self, bot: EjBot) -> None:
        self.bot = bot
        self.tz = get_timezone(bot.settings.bot_timezone)
        self.store = ReminderStore(bot.db)
        self.scheduler = Scheduler(self.store, self.deliver)
        self._task: asyncio.Task | None = None

    async def cog_load(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def cog_unload(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        await self.bot.wait_until_ready()
        await self.scheduler.run()

    @commands.hybrid_group(
        fallback="here",
        invoke_without_command=True,
        help="Remind you here, e.g. 10m stretch, tomorrow 9am call mom.",
    )
    async def remind(self, ctx: commands.Context, *, text: str) -> None:
        await self._create(ctx, text, dm=ctx.guild is None)

    @remind.command(name="dm", help="Like remind, but delivered by DM.")
    async def remind_dm(self, ctx: commands.Context, *, text: str) -> None:
        await self._create(ctx, text, dm=True)

    async def _create(self, ctx: commands.Context, text: str, *, dm: bool) -> None:
        now = datetime.now(timezone.utc)
        try:
            due, message = parse_reminder(text, now, self.tz)
        except TimeError as e:
            raise UserError(str(e)) from e
        if not message:
            raise UserError("What should I remind you about? Add a message after the time.")
        if len(message) > MAX_MESSAGE:
            raise UserError(f"That message is too long (max {MAX_MESSAGE} characters).")

        due_at = math.ceil(due.timestamp())
        reminder_id = await self.store.add(
            user_id=ctx.author.id,
            channel_id=None if dm else ctx.channel.id,
            guild_id=ctx.guild.id if ctx.guild else None,
            message=message,
            due_at=due_at,
            created_at=int(now.timestamp()),
        )
        if reminder_id is None:
            raise UserError(f"You already have {MAX_PENDING} reminders pending. Cancel one first.")
        self.scheduler.wake()

        where = "DM you" if dm else "remind you here"
        await ctx.reply(
            f"Okay, I'll {where} <t:{due_at}:f> (<t:{due_at}:R>). Reminder #{reminder_id}.",
            mention_author=False,
            ephemeral=dm,
        )

    @commands.hybrid_group(
        fallback="list", invoke_without_command=True, help="List your pending reminders."
    )
    async def reminders(self, ctx: commands.Context) -> None:
        pending = await self.store.pending(ctx.author.id)
        if not pending:
            text = "You have no pending reminders."
        else:
            text = "\n".join(_list_line(r) for r in pending)
        await ctx.reply(
            text,
            mention_author=False,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @reminders.command(name="cancel", help="Delete one of your reminders by id.")
    async def reminders_cancel(self, ctx: commands.Context, reminder_id: int) -> None:
        # Ids outside SQLite's integer range can't exist and would fail to bind.
        if not (0 < reminder_id < 2**63 and await self.store.cancel(ctx.author.id, reminder_id)):
            raise UserError(f"You have no reminder #{reminder_id}.")
        await ctx.reply(f"Cancelled reminder #{reminder_id}.", mention_author=False, ephemeral=True)

    async def deliver(self, reminder: Reminder, late: bool) -> None:
        """Send to the channel, falling back to a DM.

        Raises on temporary failures (network, Discord 5xx) so the scheduler retries.
        Returns normally if Discord refuses both, which drops the reminder.
        """
        text = f"<@{reminder.user_id}> ⏰ {reminder.message}" + (" (late)" if late else "")
        # Only the owner gets pinged, whatever the message mentions.
        mentions = discord.AllowedMentions(
            everyone=False, roles=False, users=[discord.Object(id=reminder.user_id)]
        )

        if reminder.channel_id is not None:
            try:
                channel = self.bot.get_channel(reminder.channel_id)
                if channel is None:
                    channel = await self.bot.fetch_channel(reminder.channel_id)
                await channel.send(text, allowed_mentions=mentions)
                return
            except discord.HTTPException as e:
                if e.status >= 500:
                    raise
                log.warning("Reminder %s: channel send failed, trying DM: %s", reminder.id, e)

        try:
            user = self.bot.get_user(reminder.user_id)
            if user is None:
                user = await self.bot.fetch_user(reminder.user_id)
            await user.send(text, allowed_mentions=mentions)
        except discord.HTTPException as e:
            if e.status >= 500:
                raise
            log.error("Reminder %s dropped, couldn't DM user %s: %s", reminder.id, reminder.user_id, e)


def _list_line(reminder: Reminder) -> str:
    message = " ".join(reminder.message.split())
    if len(message) > PREVIEW:
        message = message[: PREVIEW - 1] + "…"
    dm = " (DM)" if reminder.channel_id is None else ""
    return f"`#{reminder.id}` <t:{reminder.due_at}:f>{dm} {message}"


async def setup(bot: EjBot) -> None:
    await bot.add_cog(Reminders(bot))
