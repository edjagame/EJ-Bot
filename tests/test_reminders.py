import asyncio
import sqlite3
import time
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from ejbot import db as database
from ejbot.bot import EjBot
from ejbot.cogs.reminders import Reminders
from ejbot.errors import UserError
from ejbot.services.reminders import MAX_PENDING, MAX_SLEEP, Reminder, ReminderStore, Scheduler
from test_bot import make_settings


def run(path, scenario):
    """Run `scenario(store)` against a database file, closing it afterwards."""

    async def main():
        db = await database.connect(path)
        try:
            return await scenario(ReminderStore(db))
        finally:
            await db.close()

    return asyncio.run(main())


async def add(store, due_at, user_id=1, channel_id=10, message="hi"):
    return await store.add(
        user_id=user_id,
        channel_id=channel_id,
        guild_id=None,
        message=message,
        due_at=due_at,
        created_at=0,
    )


def test_reminder_survives_a_restart_and_fires_late(tmp_path):
    path = tmp_path / "bot.db"
    run(path, lambda store: add(store, due_at=1000))

    async def after_restart(store):
        deliver = AsyncMock()
        await Scheduler(store, deliver, clock=lambda: 5000).run_once()
        reminder, late = deliver.call_args.args
        assert (reminder.message, late) == ("hi", True)
        assert await store.pending(1) == []

    run(path, after_restart)


def test_only_due_reminders_fire(tmp_path):
    async def scenario(store):
        await add(store, due_at=1000)
        await add(store, due_at=1030, message="later")
        deliver = AsyncMock()
        delay = await Scheduler(store, deliver, clock=lambda: 1000).run_once()
        assert delay == 30
        assert [c.args[0].message for c in deliver.call_args_list] == ["hi"]
        assert deliver.call_args.args[1] is False  # on time
        assert [r.message for r in await store.pending(1)] == ["later"]

    run(tmp_path / "bot.db", scenario)


def test_failed_delivery_is_kept_without_blocking_others(tmp_path):
    async def scenario(store):
        await add(store, due_at=1, message="bad")
        await add(store, due_at=2, message="good")

        async def deliver(reminder, late):
            if reminder.message == "bad":
                raise OSError("network down")

        assert await Scheduler(store, deliver, clock=lambda: 100).run_once() == MAX_SLEEP
        assert [r.message for r in await store.pending(1)] == ["bad"]

    run(tmp_path / "bot.db", scenario)


def test_wake_interrupts_sleep(tmp_path):
    async def scenario(store):
        delivered = asyncio.Event()

        async def deliver(reminder, late):
            delivered.set()

        scheduler = Scheduler(store, deliver)
        task = asyncio.create_task(scheduler.run())
        await asyncio.sleep(0.05)  # idle, sleeping for MAX_SLEEP
        await add(store, due_at=int(time.time()))
        scheduler.wake()
        await asyncio.wait_for(delivered.wait(), 2)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    run(tmp_path / "bot.db", scenario)


def test_limit_ownership_and_ids(tmp_path):
    async def scenario(store):
        ids = [await add(store, due_at=n) for n in range(MAX_PENDING)]
        assert await add(store, due_at=99) is None
        assert await add(store, due_at=99, user_id=2) is not None
        assert not await store.cancel(2, ids[0])  # someone else's
        assert await store.cancel(1, ids[-1])
        assert await add(store, due_at=99) > ids[-1] + 1  # ids aren't reused

    run(tmp_path / "bot.db", scenario)


def test_failed_migration_rolls_back(tmp_path):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_bad.sql").write_text("CREATE TABLE a (x); NONSENSE;")
    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(database.connect(tmp_path / "bot.db", migrations))
    db = sqlite3.connect(tmp_path / "bot.db")
    assert db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone() == (0,)
    assert db.execute("PRAGMA user_version").fetchone() == (0,)
    db.close()


def test_bot_loads_cog_and_registers_commands(tmp_path):
    async def main():
        bot = EjBot(make_settings(data_dir=tmp_path))
        async with bot:
            await bot.setup_hook()
            assert bot.get_command("remind dm") and bot.get_command("reminders cancel")
            slash = {c.name: {s.name for s in c.commands} for c in bot.tree.get_commands() if hasattr(c, "commands")}
            assert slash == {"remind": {"here", "dm"}, "reminders": {"list", "cancel"}}
        assert bot.db is None

    asyncio.run(main())


def make_cog(store, bot=None):
    bot = bot or Mock()
    bot.db = store.db
    bot.settings = make_settings()
    return Reminders(bot)


def make_ctx():
    ctx = Mock(reply=AsyncMock())
    ctx.author.id, ctx.channel.id, ctx.guild.id = 1, 10, 20
    return ctx


def test_commands_create_list_and_cancel(tmp_path):
    async def scenario(store):
        cog, ctx = make_cog(store), make_ctx()
        await Reminders.remind.callback(cog, ctx, text="10m stretch")
        await Reminders.remind_dm.callback(cog, ctx, text="1h " + "m" * 100)
        assert [r.channel_id for r in await store.pending(1)] == [10, None]

        await Reminders.reminders.callback(cog, ctx)
        listing = ctx.reply.call_args.args[0]
        assert "`#1`" in listing and "(DM)" in listing and "m" * 50 not in listing

        await Reminders.reminders_cancel.callback(cog, ctx, 1)
        for bad_id in (1, 10**30):
            with pytest.raises(UserError):
                await Reminders.reminders_cancel.callback(cog, ctx, bad_id)
        for text in ("10m", "nonsense", "10m " + "x" * 501):
            with pytest.raises(UserError):
                await Reminders.remind.callback(cog, ctx, text=text)

    run(tmp_path / "bot.db", scenario)


def http_error(status):
    return discord.HTTPException(Mock(status=status, reason="x"), "x")


@pytest.mark.parametrize(
    ("channel_error", "dm_error", "dm_sent", "raises"),
    [
        (None, None, False, False),
        (403, None, True, False),  # falls back to a DM
        (404, 403, True, False),  # both refused: dropped
        (503, None, False, True),  # temporary: retried later
    ],
)
def test_delivery_fallback(tmp_path, channel_error, dm_error, dm_sent, raises):
    async def scenario(store):
        channel = Mock(send=AsyncMock(side_effect=channel_error and http_error(channel_error)))
        user = Mock(send=AsyncMock(side_effect=dm_error and http_error(dm_error)))
        bot = Mock(get_channel=Mock(return_value=channel), get_user=Mock(return_value=user))
        deliver = make_cog(store, bot).deliver(Reminder(1, 5, 10, None, "<@999> hi", 0, 0), True)
        if raises:
            with pytest.raises(discord.HTTPException):
                await deliver
        else:
            await deliver
        assert channel.send.call_args.args[0] == "<@5> ⏰ <@999> hi (late)"
        assert [u.id for u in channel.send.call_args.kwargs["allowed_mentions"].users] == [5]
        assert user.send.called is dm_sent

    run(tmp_path / "bot.db", scenario)
