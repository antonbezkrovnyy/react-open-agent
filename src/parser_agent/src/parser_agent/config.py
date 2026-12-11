from functools import lru_cache
import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(default="", validation_alias="PARSER_DATABASE_URL")
    semantic_mode: str = Field(default="auto", validation_alias="PARSER_SEMANTIC_MODE")
    ai_model: str = Field(default="gpt-jet", validation_alias="PARSER_AI_MODEL")
    ai_base_url: str = Field(
        default="https://api.neuraldeep.ru/v1",
        validation_alias="PARSER_AI_BASE_URL",
    )
    ai_api_key: str | None = Field(default=None, validation_alias="PARSER_AI_API_KEY")
    ai_timeout_seconds: float = Field(default=120, validation_alias="PARSER_AI_TIMEOUT_SECONDS")

    @classmethod
    def from_env(cls) -> "Settings":
        settings = cls()
        if not settings.database_url:
            raise RuntimeError("PARSER_DATABASE_URL is required")
        if not settings.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("PARSER_DATABASE_URL must use postgresql+psycopg")
        return settings

    @staticmethod
    @lru_cache(maxsize=8)
    def _dotenv_values(path: str, modified_ns: int) -> dict[str, str | None]:
        return dotenv_values(path)

    @staticmethod
    def config_value(name: str) -> str | None:
        """Единая точка чтения: `.env` проекта важнее устаревшей переменной shell."""
        path = ".env"
        try:
            modified_ns = Path(path).stat().st_mtime_ns
        except OSError:
            modified_ns = 0
        return Settings._dotenv_values(path, modified_ns).get(name) or os.getenv(name)

    @staticmethod
    def positive_int(name: str, default: int) -> int:
        value = int(Settings.config_value(name) or default)
        if value < 1:
            raise ValueError(f"{name} must be positive")
        return value
