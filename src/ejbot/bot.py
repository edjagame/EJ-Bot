"""EjBot: the core that owns shared resources and loads every cog."""

import logging
import pkgutil

import aiohttp
import aiosqlite
import discord
from discord.ext import commands

from ejbot import cogs
from ejbot import db as database
from ejbot.config import Settings
from ejbot.errors import handle_command_error

log = logging.getLogger(__name__)


def discover_extensions() -> list[str]:
    """Every module in ejbot/cogs/ not starting with an underscore."""
    return [
        f"{cogs.__name__}.{mod.name}"
        for mod in pkgutil.iter_modules(cogs.__path__)
        if not mod.name.startswith("_")
    ]


class EjBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.message_content = True  # needed for prefix commands

        super().__init__(
            command_prefix=commands.when_mentioned_or(settings.bot_prefix),
            intents=intents,
            owner_id=settings.owner_id,
            # Replies can echo user input, so never let one ping @everyone or a role.
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False),
            help_command=commands.DefaultHelpCommand(),
        )
        self.settings = settings
        self.home_guild = discord.Object(id=settings.home_guild_id)
        self.http_session: aiohttp.ClientSession | None = None
        self.db: aiosqlite.Connection | None = None

    async def setup_hook(self) -> None:
        # Before the cogs, which may use it as soon as they load.
        self.db = await database.connect(self.settings.data_dir / "bot.db")
        self.http_session = aiohttp.ClientSession()
        for ext in discover_extensions():
            try:
                await self.load_extension(ext)
                log.info("Loaded %s", ext)
            except Exception:
                log.exception("Failed to load %s", ext)

    async def on_ready(self) -> None:
        log.info("Logged in as %s (id %s)", self.user, self.user.id if self.user else "?")

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        await handle_command_error(ctx, error)

    async def close(self) -> None:
        if self.http_session is not None:
            await self.http_session.close()
        await super().close()  # unloads cogs, stopping anything still using the db
        if self.db is not None:
            await self.db.close()
            self.db = None
