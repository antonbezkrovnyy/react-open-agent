"""Typed settings for the independent Logicore export HTTP service."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """HTTP listener, owning formula source and bounded upstream timeout."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True, frozen=True)

    host: str = Field(default="127.0.0.1", validation_alias="LOGICORE_EXPORT_API_HOST")
    port: int = Field(default=8803, ge=1, le=65535, validation_alias="LOGICORE_EXPORT_API_PORT")
    bearer_token: str | None = Field(default=None, validation_alias="LOGICORE_EXPORT_API_BEARER_TOKEN")
    upstream_bearer_token: str | None = Field(
        default=None,
        validation_alias="LOGICORE_EXPORT_UPSTREAM_BEARER_TOKEN",
    )
    taxonomy_url: str = Field(
        default="http://127.0.0.1:8802",
        validation_alias="LOGICORE_EXPORT_TAXONOMY_URL",
    )
    timeout_seconds: float = Field(
        default=30,
        gt=0,
        validation_alias="LOGICORE_EXPORT_UPSTREAM_TIMEOUT_SECONDS",
    )

    def public_dict(self) -> dict[str, object]:
        """Return configuration without exposing credentials or internal URLs."""
        return {
            "host": self.host,
            "port": self.port,
            "bearer_token": bool(self.bearer_token),
            "upstream_bearer_token": bool(self.upstream_bearer_token),
            "taxonomy_url": "<redacted>",
            "timeout_seconds": self.timeout_seconds,
        }
