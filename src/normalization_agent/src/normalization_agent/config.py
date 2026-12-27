"""Typed process settings for Normalization Agent; loading mechanism is shared agent_core.

Единый приоритет всей экосистемы: явный аргумент вызова → process env →
выбранный env-файл → code default. Env-файл выбирает ``NORMALIZATION_ENV_FILE``
(default ``.env``); альтернативный файл не подмешивает дефолтный ``.env``.
AI-провайдер (``PARSER_AI_*``) и общий блок embeddings (``EMBED_*``) остаются
контрактом parser Settings — документированная публичная библиотечная поверхность.
"""

from typing import Literal

from pydantic import Field

from agent_core.settings import AgentSettingsBase, load_settings, public_settings_dict, require_postgres_url


class Settings(AgentSettingsBase):
    """Process settings; aliases are the public environment-variable contract."""

    database_url: str = Field(default="", validation_alias="NORMALIZATION_DATABASE_URL")
    mode: Literal["native", "mp"] = Field(default="native", validation_alias="NORMALIZATION_MODE")

    # None (env не задан) — fallback на PARSER_SEMANTIC_MODE; явное значение (включая auto) — свой выбор.
    semantic_mode: Literal["auto", "lexical", "semantic"] | None = Field(
        default=None, validation_alias="NORMALIZATION_SEMANTIC_MODE",
    )

    agent_max_model_calls: int = Field(default=40, gt=0, validation_alias="NORMALIZATION_AGENT_MAX_MODEL_CALLS")
    agent_max_tool_calls: int = Field(default=80, gt=0, validation_alias="NORMALIZATION_AGENT_MAX_TOOL_CALLS")
    agent_deadline_seconds: int = Field(default=600, gt=0, validation_alias="NORMALIZATION_AGENT_DEADLINE_SECONDS")
    agent_compact_keep_rounds: int = Field(default=6, gt=0, validation_alias="NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS")
    agent_compact_preview_chars: int = Field(default=160, gt=0, validation_alias="NORMALIZATION_AGENT_COMPACT_PREVIEW")

    host: str = Field(default="127.0.0.1", validation_alias="NORMALIZATION_API_HOST")
    port: int = Field(default=8801, ge=1, le=65535, validation_alias="NORMALIZATION_API_PORT")
    bearer_token: str | None = Field(default=None, validation_alias="NORMALIZATION_API_BEARER_TOKEN")
    parser_url: str = Field(default="http://127.0.0.1:8800", validation_alias="NORMALIZATION_PARSER_URL")
    trace_dir: str = Field(default="tmp/normalization-api", validation_alias="NORMALIZATION_TRACE_DIR")
    trace_retention: int = Field(default=5, gt=0, validation_alias="NORMALIZATION_TRACE_RETENTION")

    @classmethod
    def from_env(cls, *, require_database: bool = False) -> "Settings":
        settings = load_settings(cls, env_file_var="NORMALIZATION_ENV_FILE")
        require_postgres_url(settings, "NORMALIZATION_DATABASE_URL", required=require_database)
        return settings

    def public_dict(self) -> dict[str, object]:
        """Return diagnostics without credentials, DSNs or credential-bearing URLs."""
        return public_settings_dict(
            self,
            secret_fields=frozenset({"bearer_token"}),
            url_fields=frozenset({"database_url", "parser_url"}),
        )
