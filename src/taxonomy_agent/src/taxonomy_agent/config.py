"""Typed settings for the optional Taxonomy HTTP runtime."""

from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def validate_api_mode(mode: Literal["mp", "factory"], target_mode: Literal["native", "mp"]) -> None:
    """Reject Factory with MP controller tooling before constructing either runtime service."""
    if mode == "factory" and target_mode != "native":
        raise ValueError(f"config_mode_mismatch:mode=factory:target_mode={target_mode}")


class ApiSettings(BaseSettings):
    """Process-local HTTP and taxonomy-reference selection."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True, frozen=True)

    host: str = Field(default="127.0.0.1", validation_alias="TAXONOMY_API_HOST")
    port: int = Field(default=8802, ge=1, le=65535, validation_alias="TAXONOMY_API_PORT")
    bearer_token: str | None = Field(default=None, validation_alias="TAXONOMY_API_BEARER_TOKEN")
    normalization_url: str = Field(default="http://127.0.0.1:8801", validation_alias="TAXONOMY_NORMALIZATION_URL")
    trace_dir: str = Field(default="tmp/taxonomy-api", validation_alias="TAXONOMY_TRACE_DIR")
    trace_retention: int = Field(default=5, gt=0, validation_alias="TAXONOMY_TRACE_RETENTION")
    mode: Literal["mp", "factory"] = Field(default="factory", validation_alias="TAXONOMY_MODE")
    target_mode: Literal["native", "mp"] = Field(default="native", validation_alias="TAXONOMY_TARGET_MODE")
    taxonomy: Literal["mp_siem_8.0", "mp_siem_28.0"] = Field(
        default="mp_siem_8.0",
        validation_alias="TAXONOMY_REFERENCE",
    )

    @model_validator(mode="after")
    def check_mode(self) -> "ApiSettings":
        validate_api_mode(self.mode, self.target_mode)
        return self

    def public_dict(self) -> dict[str, object]:
        """Return diagnostics without exposing the configured bearer secret or an inapplicable MP reference."""
        result: dict[str, object] = {
            "host": self.host,
            "port": self.port,
            "bearer_token": bool(self.bearer_token),
            "trace_dir": self.trace_dir,
            "trace_retention": self.trace_retention,
            "mode": self.mode,
            "target_mode": self.target_mode,
        }
        if self.mode == "mp":
            result["taxonomy"] = self.taxonomy
        return result
