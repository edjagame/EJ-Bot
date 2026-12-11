"""UserError and the global command error handler."""

import logging

import discord
from discord.ext import commands

log = logging.getLogger(__name__)


class UserError(commands.CommandError):
    """Something the user did wrong. The message is shown to them as-is."""


def _usage(ctx: commands.Context) -> str:
    cmd = ctx.command
    if cmd is None:
        return ""
    return f"Usage: `{ctx.clean_prefix}{cmd.qualified_name} {cmd.signature}`".rstrip()


async def handle_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
    # Unwrap errors raised inside the command body (prefix or slash invocation).
    if isinstance(error, (commands.CommandInvokeError, commands.HybridCommandError)):
        error = getattr(error, "original", error)
    if isinstance(error, discord.app_commands.CommandInvokeError):
        error = error.original

    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, UserError):
        await _reply(ctx, str(error))
    elif isinstance(error, commands.UserInputError):
        await _reply(ctx, f"{error}\n{_usage(ctx)}")
    elif isinstance(error, commands.CommandOnCooldown):
        await _reply(ctx, f"Slow down. Try again in {error.retry_after:.0f}s.")
    elif isinstance(error, commands.CheckFailure):
        await _reply(ctx, "You can't use that command.")
    else:
        log.error(
            "Unhandled error in command %s", ctx.command, exc_info=(type(error), error, error.__traceback__)
        )
        await _reply(ctx, "Something went wrong. The error has been logged.")


async def _reply(ctx: commands.Context, text: str) -> None:
    try:
        await ctx.reply(text, mention_author=False, ephemeral=True)
    except discord.HTTPException:
        log.exception("Failed to send error reply")
