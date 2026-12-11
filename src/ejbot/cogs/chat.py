"""AI chat through OpenRouter, with web search. Reply to an answer to continue."""

from __future__ import annotations

import logging
from collections import Counter, OrderedDict
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import aiohttp
import discord
from discord.ext import commands

from ejbot.errors import UserError
from ejbot.services.chat import harness
from ejbot.services.chat.client import ChatError, OpenRouterClient
from ejbot.services.chat.search import make_fetch_session, web_tools
from ejbot.services.chat.tools import ToolBox
from ejbot.services.timeparse import get_timezone

if TYPE_CHECKING:
    from ejbot.bot import EjBot

log = logging.getLogger(__name__)

MAX_PROMPT = 2000
MAX_TURNS = 20  # user and assistant messages kept per conversation
MAX_THREADS = 1000  # bot messages remembered for follow-ups


class Chat(commands.Cog):
    def __init__(self, bot: EjBot) -> None:
        self.bot = bot
        self.tz = get_timezone(bot.settings.bot_timezone)
        self.client: OpenRouterClient | None = None
        self.toolbox: ToolBox | None = None
        self._fetch_session: aiohttp.ClientSession | None = None
        # Bot message id -> the conversation up to and including that answer.
        self._threads: OrderedDict[int, list[dict[str, Any]]] = OrderedDict()
        self._usage: Counter[int] = Counter()
        self._usage_day: date | None = None

    async def cog_load(self) -> None:
        key = self.bot.settings.openrouter_api_key
        if key is None or self.bot.http_session is None:
            log.info("OPENROUTER_API_KEY not set; e!chat is disabled")
            return
        self.client = OpenRouterClient(
            self.bot.http_session, key.get_secret_value(), self.bot.settings.chat_model
        )
        self._fetch_session = make_fetch_session()
        self.toolbox = ToolBox(web_tools(self._fetch_session))

    async def cog_unload(self) -> None:
        if self._fetch_session is not None:
            await self._fetch_session.close()

    @commands.hybrid_command(help="Ask the AI anything. Reply to its answer with e!chat to follow up.")
    @commands.cooldown(1, 15, commands.BucketType.user)
    async def chat(self, ctx: commands.Context, *, prompt: str) -> None:
        if self.client is None or self.toolbox is None:
            raise UserError("AI chat isn't set up on this bot.")
        if len(prompt) > MAX_PROMPT:
            raise UserError(f"That's too long (max {MAX_PROMPT} characters).")
        self._take_quota(ctx.author.id)

        history = await self._history(ctx)
        history.append({"role": "user", "content": f"{ctx.author.display_name}: {prompt}"})
        async with ctx.typing():
            try:
                answer = await harness.run(
                    self.client,
                    self.toolbox,
                    history,
                    now=datetime.now(self.tz),
                    max_steps=self.bot.settings.chat_max_steps,
                )
            except ChatError as e:
                self._refund_quota(ctx.author.id)
                raise UserError(str(e)) from e

        history.append({"role": "assistant", "content": answer})
        history = history[-MAX_TURNS:]
        # The model's text could contain any mention, so none of them ping.
        none = discord.AllowedMentions.none()
        for i, chunk in enumerate(harness.split_message(answer)):
            if i == 0:
                sent = await ctx.reply(chunk, mention_author=False, allowed_mentions=none)
            else:
                sent = await ctx.send(chunk, allowed_mentions=none)
            self._remember(sent.id, history)

    def _take_quota(self, user_id: int) -> None:
        limit = self.bot.settings.chat_user_daily_limit
        if not limit or user_id == self.bot.owner_id:
            return
        today = datetime.now(self.tz).date()
        if self._usage_day != today:
            self._usage.clear()
            self._usage_day = today
        if self._usage[user_id] >= limit:
            raise UserError(f"You've used your {limit} questions for today. Try again tomorrow.")
        self._usage[user_id] += 1

    def _refund_quota(self, user_id: int) -> None:
        if self._usage[user_id] > 0:
            self._usage[user_id] -= 1

    async def _history(self, ctx: commands.Context) -> list[dict[str, Any]]:
        """The conversation being continued, if the command replies to a message."""
        ref = ctx.message.reference if ctx.interaction is None else None
        if ref is None or ref.message_id is None:
            return []
        if (thread := self._threads.get(ref.message_id)) is not None:
            self._threads.move_to_end(ref.message_id)
            return list(thread)

        # Not one of ours (or from before a restart): use the message itself as context.
        message = ref.resolved
        if not isinstance(message, discord.Message):
            try:
                message = await ctx.channel.fetch_message(ref.message_id)
            except discord.HTTPException:
                return []
        if not message.content:
            return []
        if self.bot.user is not None and message.author.id == self.bot.user.id:
            return [{"role": "assistant", "content": message.content}]
        return [{"role": "user", "content": f"{message.author.display_name}: {message.content}"}]

    def _remember(self, message_id: int, history: list[dict[str, Any]]) -> None:
        self._threads[message_id] = history
        while len(self._threads) > MAX_THREADS:
            self._threads.popitem(last=False)


async def setup(bot: EjBot) -> None:
    await bot.add_cog(Chat(bot))
