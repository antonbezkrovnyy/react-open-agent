"""Typed Runtime Gateway settings with secret-free diagnostics."""

from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """HTTP endpoints, deadlines and optional authentication for the runtime pipeline."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=False, frozen=True)

    host: str = Field(default="127.0.0.1", validation_alias="RUNTIME_API_HOST")
    port: int = Field(default=8880, ge=1, le=65535, validation_alias="RUNTIME_API_PORT")
    bearer_token: str | None = Field(default=None, validation_alias="RUNTIME_API_BEARER_TOKEN")
    upstream_bearer_token: str | None = Field(default=None, validation_alias="RUNTIME_UPSTREAM_BEARER_TOKEN")
    parser_url: str = Field(default="http://127.0.0.1:8800", validation_alias="RUNTIME_PARSER_URL")
    normalization_url: str = Field(default="http://127.0.0.1:8801", validation_alias="RUNTIME_NORMALIZATION_URL")
    taxonomy_url: str = Field(default="http://127.0.0.1:8802", validation_alias="RUNTIME_TAXONOMY_URL")
    taxonomy_mode: Literal["mp", "factory"] = Field(default="factory", validation_alias="RUNTIME_TAXONOMY_MODE")
    state_database_url: str = Field(
        default="",
        validation_alias="RUNTIME_STATE_DATABASE_URL",
    )
    timeout_seconds: float = Field(default=30, gt=0, validation_alias="RUNTIME_UPSTREAM_TIMEOUT_SECONDS")
    authoring_timeout_seconds: float = Field(
        default=3600,
        gt=0,
        validation_alias="RUNTIME_AUTHORING_TIMEOUT_SECONDS",
    )

    @field_validator("state_database_url")
    @classmethod
    def require_explicit_state_database(cls, value: str) -> str:
        """Reject missing storage configuration instead of creating a local SQLite database."""
        if not value.strip():
            raise ValueError("runtime_database_url_required")
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("runtime_database_url_requires_postgresql")
        return value

    def public_dict(self) -> dict[str, object]:
        """Return non-secret configuration; internal URLs and tokens are not exposed."""
        return {
            "host": self.host,
            "port": self.port,
            "bearer_token": bool(self.bearer_token),
            "upstream_bearer_token": bool(self.upstream_bearer_token),
            "parser_url": "<redacted>",
            "normalization_url": "<redacted>",
            "taxonomy_url": "<redacted>",
            "taxonomy_mode": self.taxonomy_mode,
            "state_database_url": "<redacted>",
            "timeout_seconds": self.timeout_seconds,
            "authoring_timeout_seconds": self.authoring_timeout_seconds,
        }
