"""Typed settings loaded from environment variables and the .env file."""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    discord_token: SecretStr
    home_guild_id: int
    owner_id: int

    spotify_client_id: str | None = None
    spotify_client_secret: SecretStr | None = None

    bot_prefix: str = "e!"
    bot_timezone: str = "UTC"
    log_level: str = "INFO"
    data_dir: Path = Path("data")
