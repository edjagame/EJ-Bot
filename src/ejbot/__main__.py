"""Entry point: python -m ejbot"""

import signal

from ejbot.bot import EjBot
from ejbot.config import Settings
from ejbot.log import setup_logging


def main() -> None:
    settings = Settings()
    setup_logging(settings.log_level, settings.data_dir)
    bot = EjBot(settings)
    # docker stop / systemctl stop send SIGTERM; treat it like Ctrl+C so discord.py
    # closes the bot cleanly (voice, db) instead of being killed mid-write.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    # log_handler=None: logging is already configured above.
    bot.run(settings.discord_token.get_secret_value(), log_handler=None)


if __name__ == "__main__":
    main()
