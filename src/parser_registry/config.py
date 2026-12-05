import os

from dotenv import dotenv_values, load_dotenv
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
        load_dotenv()
        settings = cls()
        if not settings.database_url:
            raise RuntimeError("PARSER_DATABASE_URL is required")
        if not settings.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("PARSER_DATABASE_URL must use postgresql+psycopg")
        return settings

    @staticmethod
    def positive_int(name: str, default: int) -> int:
        value = int(os.getenv(name, str(default)))
        if value < 1:
            raise ValueError(f"{name} must be positive")
        return value

    @staticmethod
    def config_value(name: str) -> str | None:
        return dotenv_values(".env").get(name) or os.getenv(name)
