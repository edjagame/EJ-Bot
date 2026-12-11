"""Logging to stdout plus a rotating file in data/logs/."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord


def setup_logging(level: str, data_dir: Path) -> None:
    # discord.py's helper gives coloured, consistently formatted stdout logs.
    discord.utils.setup_logging(level=logging.getLevelName(level.upper()), root=True)

    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        log_dir / "bot.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
    )
    logging.getLogger().addHandler(file_handler)
