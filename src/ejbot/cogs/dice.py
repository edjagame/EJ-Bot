"""Dice roller."""

from __future__ import annotations

from typing import TYPE_CHECKING

from discord.ext import commands

from ejbot.errors import UserError
from ejbot.services.dice import DiceError, DiceSyntaxError, format_roll, parse_and_roll

if TYPE_CHECKING:
    from ejbot.bot import EjBot


class Dice(commands.Cog):
    def __init__(self, bot: EjBot) -> None:
        self.bot = bot

    @commands.hybrid_command(help="Roll dice, e.g. 2d6+3, 4d6kh3 or 6x 4d6kh3. Default: 1d20.")
    async def roll(self, ctx: commands.Context, *, expression: str = "1d20") -> None:
        try:
            result = parse_and_roll(expression)
        except DiceSyntaxError as e:
            raise UserError(f"{e} Try `{ctx.clean_prefix}roll 2d6+3`") from e
        except DiceError as e:
            raise UserError(str(e)) from e
        await ctx.reply(format_roll(result), mention_author=False)


async def setup(bot: EjBot) -> None:
    await bot.add_cog(Dice(bot))
