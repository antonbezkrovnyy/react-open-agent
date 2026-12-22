"""Typed settings for the optional Normalization HTTP runtime."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ApiSettings(BaseSettings):
    """Process-local HTTP settings; registry database URLs remain owned by storage."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True, frozen=True)

    host: str = Field(default="127.0.0.1", validation_alias="NORMALIZATION_API_HOST")
    port: int = Field(default=8801, ge=1, le=65535, validation_alias="NORMALIZATION_API_PORT")
    bearer_token: str | None = Field(default=None, validation_alias="NORMALIZATION_API_BEARER_TOKEN")
    trace_dir: str = Field(default="tmp/normalization-api", validation_alias="NORMALIZATION_TRACE_DIR")

    def public_dict(self) -> dict[str, object]:
        """Return diagnostics without exposing the configured bearer secret."""
        return {
            "host": self.host,
            "port": self.port,
            "bearer_token": bool(self.bearer_token),
            "trace_dir": self.trace_dir,
        }
