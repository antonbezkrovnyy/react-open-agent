"""Typed runtime configuration for standalone Parser Agent processes.

Only operational configuration lives here. Parser grammar, domain invariants and
cross-agent contracts remain in their owning packages. `.env` intentionally has
priority over a stale shell value, matching the historical parser behaviour.
"""

from functools import lru_cache
import os
from pathlib import Path
from typing import Any, Literal

from dotenv import dotenv_values
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent_core.embedding import DEFAULT_EMBEDDING_MODEL
from agent_core.llm import DEFAULT_BASE_URL, DEFAULT_MODEL


EXTERNAL_ADAPTER_ENV = (
    "MP_SIEM_DOCS_DIR",
    "MP_SIEM_SDK_URL",
    "MP_SIEM_SDK_PROFILE",
    "MP_SIEM_SDK_API_BEARER_TOKEN",
    "MP_SIEM_SDK_NORMALIZER_CLI",
    "MP_SIEM_SDK_RCC",
    "MP_SIEM_SDK_TAXONOMY",
    "MP_SIEM_SDK_KB",
    "MP_SIEM_SDK_SCHEMA",
    "MP_SIEM_SDK_APPENDIX",
    "MP_SIEM_SDK_LIB_PATH",
    "MP_SIEM_SDK_DOTNET_ROOT",
    "MP_SIEM_SDK_TIMEOUT_SECONDS",
    "MP_SIEM_SDK_OVERALL_TIMEOUT_SECONDS",
    "MP_SIEM_SDK_PROCESS_RETRIES",
    "MP_SIEM_SDK_RETRY_BACKOFF_SECONDS",
    "MP_SIEM_SDK_MAX_CASES",
    "MP_SIEM_SDK_MAX_FORMULA_BYTES",
    "MP_SIEM_SDK_MAX_RAW_BYTES",
    "MP_SIEM_SDK_MAX_GRAPH_BYTES",
    "MP_SIEM_SDK_MAX_SUPPORT_FILE_BYTES",
    "MP_SIEM_SDK_MAX_OUTPUT_BYTES",
    "MP_SIEM_SDK_TRACE_REJECTED_ONLY",
)


class Settings(BaseSettings):
    """Process settings; aliases are the public environment-variable contract."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True, frozen=True)

    database_url: str = Field(default="", validation_alias="PARSER_DATABASE_URL")
    target_mode: Literal["native", "mp"] | None = Field(default=None, validation_alias="PARSER_TARGET_MODE")

    ai_model: str = Field(default=DEFAULT_MODEL, validation_alias="PARSER_AI_MODEL")
    ai_base_url: str = Field(default=DEFAULT_BASE_URL, validation_alias="PARSER_AI_BASE_URL")
    ai_api_key: str | None = Field(default=None, validation_alias="PARSER_AI_API_KEY")
    ai_timeout_seconds: float = Field(default=120, gt=0, validation_alias="PARSER_AI_TIMEOUT_SECONDS")
    ai_temperature: float = Field(default=0, ge=0, le=2, validation_alias="PARSER_AI_TEMPERATURE")
    ai_max_retries: int = Field(default=5, ge=0, validation_alias="PARSER_AI_MAX_RETRIES")
    ai_streaming: bool = Field(default=True, validation_alias="PARSER_AI_STREAMING")

    semantic_mode: Literal["auto", "lexical"] = Field(default="auto", validation_alias="PARSER_SEMANTIC_MODE")
    embedding_model: str | None = Field(default=DEFAULT_EMBEDDING_MODEL, validation_alias="EMBED_API_MODEL")
    embedding_base_url: str | None = Field(default=DEFAULT_BASE_URL, validation_alias="EMBED_API_BASE_URL")
    embedding_api_key: str | None = Field(default=None, validation_alias="EMBED_API_KEY")
    embedding_timeout_seconds: float = Field(default=30, gt=0, validation_alias="EMBED_TIMEOUT_SECONDS")
    embedding_max_retries: int = Field(default=2, ge=0, validation_alias="EMBED_MAX_RETRIES")
    embedding_batch_size: int = Field(default=32, gt=0, validation_alias="PARSER_EMBED_BATCH_SIZE")
    embedding_search_timeout_seconds: float = Field(
        default=8, gt=0, validation_alias="PARSER_EMBED_SEARCH_TIMEOUT_SECONDS",
    )

    searxng_base_url: str = Field(default="http://127.0.0.1:58081", validation_alias="SEARXNG_BASE_URL")
    searxng_timeout_seconds: float = Field(default=15, gt=0, validation_alias="SEARXNG_TIMEOUT_SECONDS")
    searxng_api_key: str | None = Field(default=None, validation_alias="SEARXNG_API_KEY")

    trace_path: str = Field(default="tmp/bricks.traces.jsonl", validation_alias="PARSER_TRACE_PATH")
    observation_trace_retention: int = Field(default=5, gt=0, validation_alias="PARSER_OBSERVATION_TRACE_RETENTION")

    agent_max_model_calls: int = Field(default=40, gt=0, validation_alias="PARSER_AGENT_MAX_MODEL_CALLS")
    agent_max_tool_calls: int = Field(default=80, gt=0, validation_alias="PARSER_AGENT_MAX_TOOL_CALLS")
    agent_deadline_seconds: int = Field(default=600, gt=0, validation_alias="PARSER_AGENT_DEADLINE_SECONDS")
    agent_compact_keep_rounds: int = Field(default=6, gt=0, validation_alias="PARSER_AGENT_COMPACT_KEEP_ROUNDS")
    agent_compact_preview_chars: int = Field(default=160, gt=0, validation_alias="PARSER_AGENT_COMPACT_PREVIEW")
    agent_checkpoint_interval: int = Field(default=10, gt=0, validation_alias="PARSER_AGENT_CHECKPOINT_INTERVAL")
    agent_checkpoint_state_cache: int = Field(default=32, gt=0, validation_alias="PARSER_AGENT_CHECKPOINT_STATE_CACHE")
    agent_checkpoint_clip_chars: int = Field(default=500, gt=0, validation_alias="PARSER_AGENT_CHECKPOINT_CLIP_CHARS")

    max_raw_chars: int = Field(default=100000, gt=0, validation_alias="PARSER_MAX_RAW_CHARS")
    regex_timeout_seconds: float = Field(default=1, gt=0, validation_alias="PARSER_REGEX_TIMEOUT_SECONDS")
    max_parse_steps: int = Field(default=10000, gt=0, validation_alias="PARSER_MAX_PARSE_STEPS")
    max_parse_candidates: int = Field(default=1000, gt=0, validation_alias="PARSER_MAX_PARSE_CANDIDATES")
    max_parse_backtracks: int = Field(default=1000, gt=0, validation_alias="PARSER_MAX_PARSE_BACKTRACKS")
    max_json_depth: int = Field(default=64, gt=0, validation_alias="PARSER_MAX_JSON_DEPTH")
    max_json_fields: int = Field(default=10000, gt=0, validation_alias="PARSER_MAX_JSON_FIELDS")
    dispatch_cache_snapshots: int = Field(default=32, gt=0, validation_alias="PARSER_DISPATCH_CACHE_SNAPSHOTS")
    dispatch_cache_results: int = Field(default=4096, gt=0, validation_alias="PARSER_DISPATCH_CACHE_RESULTS")
    validation_cache_results: int = Field(default=32, gt=0, validation_alias="PARSER_VALIDATION_CACHE_RESULTS")

    ingestion_interval_seconds: float = Field(default=5, gt=0, validation_alias="PARSER_INGESTION_INTERVAL_SECONDS")
    ingestion_batch_limit: int = Field(default=100, gt=0, validation_alias="PARSER_INGESTION_BATCH_LIMIT")
    ingestion_stale_after_seconds: int = Field(default=3600, gt=0, validation_alias="PARSER_INGESTION_STALE_AFTER_SECONDS")
    ingestion_max_attempts: int = Field(default=2, gt=0, validation_alias="PARSER_INGESTION_MAX_ATTEMPTS")
    ingestion_retry_seconds: int = Field(default=60, gt=0, validation_alias="PARSER_INGESTION_RETRY_SECONDS")
    ingestion_max_pending: int = Field(default=10000, gt=0, validation_alias="PARSER_INGESTION_MAX_PENDING")
    ingestion_trace_dir: str = Field(default="tmp/ingestion", validation_alias="PARSER_INGESTION_TRACE_DIR")

    dream_auto: bool = Field(default=False, validation_alias="PARSER_DREAM_AUTO")
    dream_apply_auto: bool = Field(default=False, validation_alias="PARSER_DREAM_APPLY_AUTO")
    dream_review_parsers: int = Field(default=3, gt=0, validation_alias="PARSER_DREAM_REVIEW_PARSERS")
    dream_interval_seconds: int = Field(default=60, gt=0, validation_alias="PARSER_DREAM_INTERVAL_SECONDS")
    dream_max_age_seconds: int = Field(default=86400, gt=0, validation_alias="PARSER_DREAM_MAX_AGE_SECONDS")
    dream_max_attempts: int = Field(default=2, gt=0, validation_alias="PARSER_DREAM_MAX_ATTEMPTS")
    dream_stale_after_seconds: int = Field(default=3600, gt=0, validation_alias="PARSER_DREAM_STALE_AFTER_SECONDS")
    dream_backoff_min_seconds: int = Field(default=60, gt=0, validation_alias="PARSER_DREAM_BACKOFF_MIN_SECONDS")
    dream_backoff_max_seconds: int = Field(default=3600, gt=0, validation_alias="PARSER_DREAM_BACKOFF_MAX_SECONDS")
    dream_run_scan_limit: int = Field(default=1000, gt=0, validation_alias="PARSER_DREAM_RUN_SCAN_LIMIT")

    analysis_threshold: int = Field(default=5, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_THRESHOLD")
    analysis_retention_per_status: int = Field(default=5, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_RETENTION")
    analysis_max_open_feedback: int = Field(default=100, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_MAX_FEEDBACK")
    analysis_max_error_events: int = Field(default=20, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_MAX_ERRORS")
    analysis_max_duplicate_calls: int = Field(default=20, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_MAX_DUPLICATES")
    analysis_clip_chars: int = Field(default=4000, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_CLIP_CHARS")
    analysis_raw_chars: int = Field(default=2000, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_RAW_CHARS")
    analysis_argument_chars: int = Field(default=2000, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_ARGUMENT_CHARS")
    analysis_feedback_evidence_chars: int = Field(
        default=1000, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_FEEDBACK_EVIDENCE_CHARS",
    )
    analysis_feedback_evidence_limit: int = Field(
        default=5, gt=0, validation_alias="PARSER_TRACE_ANALYSIS_FEEDBACK_EVIDENCE_LIMIT",
    )

    run_name: str = Field(default="bricks-local", validation_alias="PARSER_RUN_NAME")

    api_host: str = Field(default="127.0.0.1", validation_alias="PARSER_API_HOST")
    api_port: int = Field(default=8800, ge=1, le=65535, validation_alias="PARSER_API_PORT")
    api_worker_enabled: bool = Field(default=True, validation_alias="PARSER_API_WORKER_ENABLED")
    api_bearer_token: str | None = Field(default=None, validation_alias="PARSER_API_BEARER_TOKEN")

    @classmethod
    def _aliases(cls) -> dict[str, str]:
        return {
            str(field.validation_alias): name
            for name, field in cls.model_fields.items()
            if isinstance(field.validation_alias, str)
        }

    @classmethod
    def from_env(cls, *, require_database: bool = True) -> "Settings":
        path = str(Path(os.getenv("PARSER_ENV_FILE", ".env")).resolve())
        try:
            modified_ns = Path(path).stat().st_mtime_ns
        except OSError:
            modified_ns = 0
        environment = tuple(sorted(os.environ.items()))
        return cls._from_env_cached(path, modified_ns, environment, require_database)

    @staticmethod
    @lru_cache(maxsize=64)
    def _from_env_cached(
        path: str,
        modified_ns: int,
        environment: tuple[tuple[str, str], ...],
        require_database: bool,
    ) -> "Settings":
        """Build once per exact env/file state; changes must invalidate test isolation."""
        del environment  # The fingerprint participates in the key; BaseSettings reads os.environ itself.
        values = Settings._dotenv_values(path, modified_ns)
        aliases = Settings._aliases()
        overrides: dict[str, Any] = {
            key: value for key, value in values.items() if value and key in aliases
        }
        init_values: dict[str, Any] = {"_env_file": path, **overrides}
        settings = Settings(**init_values)
        if require_database and not settings.database_url:
            raise RuntimeError("PARSER_DATABASE_URL is required")
        if settings.database_url and not settings.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("PARSER_DATABASE_URL must use postgresql+psycopg")
        if settings.dream_backoff_min_seconds > settings.dream_backoff_max_seconds:
            raise ValueError("PARSER_DREAM_BACKOFF_MIN_SECONDS must not exceed PARSER_DREAM_BACKOFF_MAX_SECONDS")
        return settings

    def require_target_mode(self) -> Literal["native", "mp"]:
        if self.target_mode is None:
            raise ValueError("PARSER_TARGET_MODE is required; choose native or mp")
        return self.target_mode

    @staticmethod
    @lru_cache(maxsize=8)
    def _dotenv_values(path: str, modified_ns: int) -> dict[str, str | None]:
        return dotenv_values(path)

    @staticmethod
    def config_value(name: str) -> str | None:
        """Compatibility seam for shared core adapters; new code uses typed fields."""
        settings = Settings.from_env(require_database=False)
        field_name = Settings._aliases().get(name)
        if field_name is None:
            path = str(Path(os.getenv("PARSER_ENV_FILE", ".env")).resolve())
            try:
                modified_ns = Path(path).stat().st_mtime_ns
            except OSError:
                modified_ns = 0
            return Settings._dotenv_values(path, modified_ns).get(name) or os.getenv(name)
        value = getattr(settings, field_name)
        if value is None:
            return None
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    def execution_fingerprint(self) -> tuple[object, ...]:
        """Budgets that can change a deterministic execution or dispatch result."""
        return (
            self.max_raw_chars,
            self.regex_timeout_seconds,
            self.max_parse_steps,
            self.max_parse_candidates,
            self.max_parse_backtracks,
            self.max_json_depth,
            self.max_json_fields,
        )

    @staticmethod
    def bind_external_adapters() -> None:
        """Pass selected-dotenv MP settings to the independent os.getenv-based SDK adapter."""
        for name in EXTERNAL_ADAPTER_ENV:
            value = Settings.config_value(name)
            if value is not None:
                os.environ[name] = value

    @staticmethod
    def positive_int(name: str, default: int) -> int:
        """Shared positive env integer used by normalization's historical limits seam."""
        value = int(Settings.config_value(name) or default)
        if value < 1:
            raise ValueError(f"{name} must be positive")
        return value

    def public_dict(self) -> dict[str, object]:
        """Return diagnostics without credentials, DSNs or credential-bearing URLs."""
        result: dict[str, object] = {}
        url_fields = {"database_url", "ai_base_url", "embedding_base_url", "searxng_base_url"}
        for name in type(self).model_fields:
            value = getattr(self, name)
            if name in {"ai_api_key", "embedding_api_key", "searxng_api_key", "api_bearer_token"}:
                result[name] = bool(value)
            elif name in url_fields:
                result[name] = "<redacted>" if value else None
            else:
                result[name] = value
        return result
