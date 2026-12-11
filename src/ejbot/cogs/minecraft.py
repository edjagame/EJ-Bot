"""Minecraft server status."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from ejbot.services.minecraft import ServerStatus, fetch_status

if TYPE_CHECKING:
    from ejbot.bot import EjBot

ONLINE_COLOUR = discord.Colour.green()
OFFLINE_COLOUR = discord.Colour.red()


def build_embed(address: str, status: ServerStatus | None) -> discord.Embed:
    if status is None:
        embed = discord.Embed(title=address, colour=OFFLINE_COLOUR)
        embed.add_field(name="Status", value="🔴 Offline")
        return embed

    embed = discord.Embed(title=address, colour=ONLINE_COLOUR)
    embed.add_field(name="Status", value="🟢 Online")
    embed.add_field(name="Players", value=f"{status.online}/{status.max}")
    if status.online:
        names = [discord.utils.escape_markdown(n) for n in status.players]
        hidden = status.online - len(names)
        if hidden > 0:
            names.append(f"and {hidden} more" if names else f"{hidden} hidden")
        embed.add_field(name="Online now", value="\n".join(names), inline=False)
    return embed


class Minecraft(commands.Cog):
    def __init__(self, bot: EjBot) -> None:
        self.bot = bot

    @commands.hybrid_command(help="Show whether the Minecraft server is up and who's on.")
    @commands.cooldown(1, 5, commands.BucketType.channel)
    async def mc(self, ctx: commands.Context) -> None:
        address = self.bot.settings.mc_server_address
        async with ctx.typing():
            status = await fetch_status(address)
        await ctx.reply(embed=build_embed(address, status), mention_author=False)


async def setup(bot: EjBot) -> None:
    await bot.add_cog(Minecraft(bot))
