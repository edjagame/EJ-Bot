"""Entry point: python -m ejbot"""

from ejbot.bot import EjBot
from ejbot.config import Settings
from ejbot.log import setup_logging


def main() -> None:
    settings = Settings()
    setup_logging(settings.log_level, settings.data_dir)
    bot = EjBot(settings)
    # log_handler=None: logging is already configured above.
    bot.run(settings.discord_token.get_secret_value(), log_handler=None)


if __name__ == "__main__":
    main()
