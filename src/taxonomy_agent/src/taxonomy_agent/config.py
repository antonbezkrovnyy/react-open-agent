"""Typed process settings for Taxonomy Agent; loading mechanism is shared agent_core.

Единый приоритет всей экосистемы: явный аргумент вызова → process env →
выбранный env-файл → code default. Env-файл выбирает ``TAXONOMY_ENV_FILE``
(default ``.env``); альтернативный файл не подмешивает дефолтный ``.env``.
AI-провайдер (``PARSER_AI_*``) и блок embeddings (``EMBED_*``) читаются через
parser Settings из того же env-файла — документированная библиотечная поверхность.
"""

from typing import Literal

from pydantic import Field, field_validator, model_validator

from agent_core.settings import AgentSettingsBase, load_settings, require_postgres_url


def validate_api_mode(mode: Literal["mp", "factory"], target_mode: Literal["native", "mp"] | None) -> None:
    """Require explicit MP tooling and reject Factory with MP controller tooling."""
    if mode == "mp" and target_mode is None:
        raise ValueError("config_mode_mismatch:mode=mp:target_mode=required")
    if mode == "factory" and target_mode != "native":
        raise ValueError(f"config_mode_mismatch:mode=factory:target_mode={target_mode}")


class Settings(AgentSettingsBase):
    """Process settings; aliases are the public environment-variable contract."""

    database_url: str = Field(default="", validation_alias="TAXONOMY_DATABASE_URL")

    host: str = Field(default="127.0.0.1", validation_alias="TAXONOMY_API_HOST")
    port: int = Field(default=8802, ge=1, le=65535, validation_alias="TAXONOMY_API_PORT")
    bearer_token: str | None = Field(default=None, validation_alias="TAXONOMY_API_BEARER_TOKEN")
    normalization_url: str = Field(default="http://127.0.0.1:8801", validation_alias="TAXONOMY_NORMALIZATION_URL")
    parser_url: str = Field(default="http://127.0.0.1:8800", validation_alias="TAXONOMY_PARSER_URL")
    trace_dir: str = Field(default="tmp/taxonomy-api", validation_alias="TAXONOMY_TRACE_DIR")
    trace_retention: int = Field(default=5, gt=0, validation_alias="TAXONOMY_TRACE_RETENTION")
    factory_archive_dir: str = Field(
        default="tmp/taxonomy-factory-archive",
        validation_alias="TAXONOMY_FACTORY_ARCHIVE_DIR",
    )
    clickhouse_host: str = Field(default="127.0.0.1", validation_alias="TAXONOMY_CLICKHOUSE_HOST")
    clickhouse_http_port: int = Field(default=8123, ge=1, le=65535, validation_alias="TAXONOMY_CLICKHOUSE_HTTP_PORT")
    clickhouse_user: str = Field(default="default", validation_alias="TAXONOMY_CLICKHOUSE_USER")
    clickhouse_password: str | None = Field(default=None, validation_alias="TAXONOMY_CLICKHOUSE_PASSWORD")
    clickhouse_database: str = Field(default="factory", validation_alias="TAXONOMY_CLICKHOUSE_DATABASE")
    factory_projection_backend: Literal["parquet", "iceberg"] = Field(
        default="parquet",
        validation_alias="TAXONOMY_FACTORY_PROJECTION_BACKEND",
    )
    factory_iceberg_rest_uri: str = Field(
        default="http://127.0.0.1:8181/api/catalog",
        validation_alias="TAXONOMY_FACTORY_ICEBERG_REST_URI",
    )
    factory_iceberg_credential: str = Field(
        default="root:s3cr3t",
        validation_alias="TAXONOMY_FACTORY_ICEBERG_CREDENTIAL",
    )
    factory_iceberg_oauth2_server_uri: str = Field(
        default="http://127.0.0.1:8181/api/catalog/v1/oauth/tokens",
        validation_alias="TAXONOMY_FACTORY_ICEBERG_OAUTH2_SERVER_URI",
    )
    factory_modules_warehouse_uri: str = Field(
        default="s3://factory-modules",
        validation_alias="TAXONOMY_FACTORY_MODULES_WAREHOUSE_URI",
    )
    factory_s3_endpoint: str = Field(
        default="http://127.0.0.1:8333",
        validation_alias="TAXONOMY_FACTORY_S3_ENDPOINT",
    )
    factory_s3_access_key_id: str = Field(default="factory_access", validation_alias="TAXONOMY_FACTORY_S3_ACCESS_KEY_ID")
    factory_s3_secret_access_key: str = Field(
        default="factory_secret",
        validation_alias="TAXONOMY_FACTORY_S3_SECRET_ACCESS_KEY",
    )
    factory_s3_region: str = Field(default="us-east-1", validation_alias="TAXONOMY_FACTORY_S3_REGION")
    clickhouse_lake_database: str = Field(
        default="factory_lake",
        validation_alias="TAXONOMY_CLICKHOUSE_LAKE_DATABASE",
    )
    mode: Literal["mp", "factory"] = Field(default="factory", validation_alias="TAXONOMY_MODE")
    target_mode: Literal["native", "mp"] | None = Field(default=None, validation_alias="TAXONOMY_TARGET_MODE")
    taxonomy: Literal["mp_siem_8.0", "mp_siem_28.0"] | None = Field(
        default=None,
        validation_alias="TAXONOMY_REFERENCE",
    )

    # None (env не задан) — fallback на PARSER_SEMANTIC_MODE; явное значение — свой выбор.
    semantic_mode: Literal["auto", "lexical", "semantic"] | None = Field(
        default=None, validation_alias="TAXONOMY_SEMANTIC_MODE",
    )

    agent_max_model_calls: int = Field(default=160, gt=0, validation_alias="TAXONOMY_AGENT_MAX_MODEL_CALLS")
    agent_max_tool_calls: int = Field(default=400, gt=0, validation_alias="TAXONOMY_AGENT_MAX_TOOL_CALLS")
    agent_deadline_seconds: int = Field(default=3600, gt=0, validation_alias="TAXONOMY_AGENT_DEADLINE_SECONDS")
    agent_compact_keep_rounds: int = Field(default=6, gt=0, validation_alias="TAXONOMY_AGENT_COMPACT_KEEP_ROUNDS")
    agent_compact_preview_chars: int = Field(default=160, gt=0, validation_alias="TAXONOMY_AGENT_COMPACT_PREVIEW")

    @field_validator("target_mode", mode="before")
    @classmethod
    def empty_target_mode_is_not_selected(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def check_mode(self) -> "Settings":
        if self.mode == "factory" and self.target_mode is None:
            object.__setattr__(self, "target_mode", "native")
        validate_api_mode(self.mode, self.target_mode)
        if self.mode == "factory":
            object.__setattr__(self, "taxonomy", None)
        if self.mode == "mp" and self.taxonomy is None:
            raise ValueError("taxonomy_reference_required")
        if self.factory_projection_backend == "iceberg" and (
            not self.factory_iceberg_rest_uri.strip()
            or not self.factory_iceberg_credential.strip()
            or not self.factory_iceberg_oauth2_server_uri.strip()
            or not self.factory_modules_warehouse_uri.startswith("s3://")
            or not self.factory_s3_endpoint.strip()
            or not self.factory_s3_access_key_id.strip()
            or not self.factory_s3_secret_access_key.strip()
            or not self.factory_s3_region.strip()
            or not self.clickhouse_lake_database.strip()
        ):
            raise ValueError("factory_iceberg_config_invalid")
        return self

    @classmethod
    def from_env(cls, *, require_database: bool = False) -> "Settings":
        settings = load_settings(cls, env_file_var="TAXONOMY_ENV_FILE")
        require_postgres_url(settings, "TAXONOMY_DATABASE_URL", required=require_database)
        return settings

    @property
    def selected_target_mode(self) -> Literal["native", "mp"]:
        """Return the validated controller target; Factory defaults to Native, MP never does."""
        assert self.target_mode is not None
        return self.target_mode

    @property
    def selected_taxonomy(self) -> Literal["mp_siem_8.0", "mp_siem_28.0"]:
        """Return the explicit MP reference; Factory has no MP reference to select."""
        assert self.taxonomy is not None
        return self.taxonomy

    def public_dict(self) -> dict[str, object]:
        """Return diagnostics without exposing the configured bearer secret or an inapplicable MP reference."""
        result: dict[str, object] = {
            "host": self.host,
            "port": self.port,
            "bearer_token": bool(self.bearer_token),
            "trace_dir": self.trace_dir,
            "trace_retention": self.trace_retention,
            "mode": self.mode,
            "target_mode": self.selected_target_mode,
        }
        if self.mode == "mp":
            result["taxonomy"] = self.selected_taxonomy
        else:
            result["factory_persistence"] = {
                "archive_dir": "<redacted>",
                "projection_dir": "<redacted>",
                "clickhouse_host": "<redacted>",
                "clickhouse_http_port": self.clickhouse_http_port,
                "clickhouse_database": "<redacted>",
                "clickhouse_user": "<redacted>",
                "clickhouse_password": bool(self.clickhouse_password),
                "projection_backend": self.factory_projection_backend,
                "iceberg_rest_uri": "<redacted>",
                "iceberg_credential": bool(self.factory_iceberg_credential),
                "s3_endpoint": "<redacted>",
                "s3_access_key_id": "<redacted>",
                "s3_secret_access_key": bool(self.factory_s3_secret_access_key),
            }
        return result
