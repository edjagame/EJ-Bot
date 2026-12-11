"""Reminder storage and the loop that delivers reminders when they fall due."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import aiosqlite

log = logging.getLogger(__name__)

MAX_PENDING = 25  # per user
MAX_MESSAGE = 500  # characters
MAX_SLEEP = 60.0  # seconds; also how long a failed delivery waits before a retry
LATE_AFTER = 60  # seconds overdue before a reminder is marked late

_COLUMNS = "id, user_id, channel_id, guild_id, message, due_at, created_at"


@dataclass(frozen=True)
class Reminder:
    id: int
    user_id: int
    channel_id: int | None  # None means deliver by DM
    guild_id: int | None
    message: str
    due_at: int  # Unix seconds
    created_at: int


class ReminderStore:
    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def add(
        self,
        *,
        user_id: int,
        channel_id: int | None,
        guild_id: int | None,
        message: str,
        due_at: int,
        created_at: int,
    ) -> int | None:
        """Return the new id, or None if the user is at MAX_PENDING."""
        # The limit is checked inside the insert so concurrent commands can't pass it.
        async with self.db.execute(
            "INSERT INTO reminders (user_id, channel_id, guild_id, message, due_at, created_at) "
            "SELECT ?, ?, ?, ?, ?, ? "
            "WHERE (SELECT COUNT(*) FROM reminders WHERE user_id = ?) < ?",
            (user_id, channel_id, guild_id, message, due_at, created_at, user_id, MAX_PENDING),
        ) as cursor:
            new_id = cursor.lastrowid if cursor.rowcount else None
        await self.db.commit()
        return new_id

    async def pending(self, user_id: int) -> list[Reminder]:
        return await self._select("WHERE user_id = ? ORDER BY due_at, id", user_id)

    async def due(self, now: float) -> list[Reminder]:
        return await self._select("WHERE due_at <= ? ORDER BY due_at, id", now)

    async def exists(self, reminder_id: int) -> bool:
        return bool(await self._select("WHERE id = ?", reminder_id))

    async def next_due(self) -> int | None:
        async with self.db.execute("SELECT MIN(due_at) FROM reminders") as cursor:
            (due_at,) = await cursor.fetchone()
        return due_at

    async def cancel(self, user_id: int, reminder_id: int) -> bool:
        """Delete the reminder only if it belongs to this user."""
        return await self._delete("id = ? AND user_id = ?", reminder_id, user_id)

    async def delete(self, reminder_id: int) -> None:
        await self._delete("id = ?", reminder_id)

    async def _select(self, clause: str, *params: object) -> list[Reminder]:
        async with self.db.execute(f"SELECT {_COLUMNS} FROM reminders {clause}", params) as cursor:
            return [Reminder(*row) for row in await cursor.fetchall()]

    async def _delete(self, condition: str, *params: object) -> bool:
        async with self.db.execute(f"DELETE FROM reminders WHERE {condition}", params) as cursor:
            deleted = cursor.rowcount > 0
        await self.db.commit()
        return deleted


class Scheduler:
    """Sleeps until the next reminder is due, delivers it, then deletes it.

    `deliver(reminder, late)` returns once the reminder is finished with, whether it
    was sent or can never be. If it raises, the reminder is kept and retried.
    """

    def __init__(
        self,
        store: ReminderStore,
        deliver: Callable[[Reminder, bool], Awaitable[None]],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.deliver = deliver
        self.clock = clock
        self._wake = asyncio.Event()

    def wake(self) -> None:
        """Call after adding a reminder, in case it is due before the current sleep ends."""
        self._wake.set()

    async def run(self) -> None:
        while True:
            # Cleared before the work, so a wake() during it isn't lost.
            self._wake.clear()
            try:
                delay = await self.run_once()
            except Exception:
                log.exception("Reminder scheduler pass failed")
                delay = MAX_SLEEP
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except TimeoutError:
                pass

    async def run_once(self) -> float:
        """Deliver everything due and return how long to sleep."""
        failed = False
        for reminder in await self.store.due(self.clock()):
            # It may have been cancelled while earlier ones were being sent.
            if not await self.store.exists(reminder.id):
                continue
            try:
                await self.deliver(reminder, self.clock() - reminder.due_at > LATE_AFTER)
            except Exception:
                log.exception("Reminder %s not delivered, will retry", reminder.id)
                failed = True
            else:
                await self.store.delete(reminder.id)

        next_due = await self.store.next_due()
        if failed or next_due is None:
            return MAX_SLEEP
        return min(max(next_due - self.clock(), 0.0), MAX_SLEEP)
