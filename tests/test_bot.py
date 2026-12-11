import asyncio

from ejbot.bot import EjBot, discover_extensions
from ejbot.config import Settings


def make_settings(**overrides) -> Settings:
    values = {"discord_token": "x", "home_guild_id": 1, "owner_id": 2, **overrides}
    return Settings(_env_file=None, **values)


def test_discovers_admin_cog():
    assert "ejbot.cogs.admin" in discover_extensions()


def test_settings_defaults():
    s = make_settings()
    assert s.bot_prefix == "e!"
    assert s.log_level == "INFO"


def test_admin_cog_registers_commands():
    bot = EjBot(make_settings())
    asyncio.run(bot.load_extension("ejbot.cogs.admin"))
    assert {"ping", "reload", "sync"} <= {c.name for c in bot.commands}
    # ping is hybrid, so it also exists as a slash command.
    assert bot.tree.get_command("ping") is not None
