"""Bot maintenance: ping, reload, sync."""

from __future__ import annotations

from typing import TYPE_CHECKING

from discord.ext import commands

from ejbot.bot import discover_extensions
from ejbot.errors import UserError

if TYPE_CHECKING:
    from ejbot.bot import EjBot


class Admin(commands.Cog):
    def __init__(self, bot: EjBot) -> None:
        self.bot = bot

    @commands.hybrid_command(help="Check that the bot is alive.")
    async def ping(self, ctx: commands.Context) -> None:
        await ctx.reply(f"Pong! {self.bot.latency * 1000:.0f} ms", mention_author=False)

    @commands.command(help="Reload one cog by name, or all cogs if none given.")
    @commands.is_owner()
    async def reload(self, ctx: commands.Context, name: str | None = None) -> None:
        if name is None:
            targets = discover_extensions()
        else:
            ext = f"ejbot.cogs.{name}"
            if ext not in discover_extensions():
                raise UserError(f"No cog named `{name}`.")
            targets = [ext]

        done = []
        for ext in targets:
            try:
                if ext in self.bot.extensions:
                    await self.bot.reload_extension(ext)
                else:
                    await self.bot.load_extension(ext)
            except commands.ExtensionError as e:
                raise UserError(f"Failed to load `{ext}`: {e.__cause__ or e}") from e
            done.append(ext.rsplit(".", 1)[-1])
        await ctx.reply(
            f"Reloaded: {', '.join(done)}. Run `{ctx.clean_prefix}sync` if slash commands changed.",
            mention_author=False,
        )

    @commands.command(help="Register slash commands with the home server.")
    @commands.is_owner()
    async def sync(self, ctx: commands.Context) -> None:
        self.bot.tree.copy_global_to(guild=self.bot.home_guild)
        synced = await self.bot.tree.sync(guild=self.bot.home_guild)
        await ctx.reply(f"Synced {len(synced)} slash commands to the home server.", mention_author=False)


async def setup(bot: EjBot) -> None:
    await bot.add_cog(Admin(bot))
