"""Typed settings loaded from environment variables and the .env file."""

from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ejbot.services.timeparse import get_timezone


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    discord_token: SecretStr
    home_guild_id: int
    owner_id: int

    spotify_client_id: str | None = None
    spotify_client_secret: SecretStr | None = None

    # AI chat (e!chat). Without a key the command is disabled.
    openrouter_api_key: SecretStr | None = None
    chat_model: str = "openrouter/free"
    chat_max_steps: int = 4  # tool-call rounds per question
    chat_user_daily_limit: int = 10  # questions per user per day; 0 = unlimited. The owner is exempt.

    # Minecraft server shown and pinged by e!mc: "host" or "host:port".
    mc_server_address: str = "mc.edjagame.me"

    # Netscape-format cookies for yt-dlp, if YouTube blocks the server's address.
    ytdlp_cookies_file: Path | None = None

    bot_prefix: str = "e!"
    bot_timezone: str = "UTC"
    log_level: str = "INFO"
    data_dir: Path = Path("data")

    @field_validator("ytdlp_cookies_file", "openrouter_api_key", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("bot_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        get_timezone(value)  # fail at startup, not on the first reminder
        return value
