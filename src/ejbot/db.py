"""The shared SQLite connection and the migrations runner."""

import logging
from pathlib import Path

import aiosqlite

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


async def connect(path: Path, migrations_dir: Path = MIGRATIONS_DIR) -> aiosqlite.Connection:
    """Open the database in WAL mode and bring its schema up to date."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(path)
    try:
        await db.execute("PRAGMA journal_mode=WAL")
        await migrate(db, migrations_dir)
    except BaseException:
        await db.close()
        raise
    return db


async def migrate(db: aiosqlite.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> None:
    """Apply every NNN_name.sql numbered above PRAGMA user_version, in order."""
    async with db.execute("PRAGMA user_version") as cursor:
        (version,) = await cursor.fetchone()

    migrations = sorted((int(p.name.split("_")[0]), p) for p in migrations_dir.glob("*.sql"))
    for number, path in migrations:
        if number <= version:
            continue
        # One transaction per migration, so a failure leaves no half-applied schema.
        try:
            await db.executescript(
                f"BEGIN;\n{path.read_text(encoding='utf-8')}\n;PRAGMA user_version = {number};\nCOMMIT;"
            )
        except BaseException:
            await db.rollback()
            raise
        log.info("Applied migration %s", path.name)
