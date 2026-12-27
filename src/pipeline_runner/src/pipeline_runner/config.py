"""Runner settings loaded through the shared agent_core mechanism (D-P3 priority)."""

from typing import cast

from pydantic import Field

from agent_core.settings import AgentSettingsBase, load_settings


class Settings(AgentSettingsBase):
    """Runner process settings; aliases are the public environment-variable contract."""

    parser_url: str = Field(default="http://127.0.0.1:8800", validation_alias="RUNNER_PARSER_URL")
    normalization_url: str = Field(default="http://127.0.0.1:8801", validation_alias="RUNNER_NORMALIZATION_URL")
    taxonomy_url: str = Field(default="http://127.0.0.1:8802", validation_alias="RUNNER_TAXONOMY_URL")

    parser_bearer_token: str | None = Field(default=None, validation_alias="RUNNER_PARSER_BEARER_TOKEN")
    normalization_bearer_token: str | None = Field(default=None, validation_alias="RUNNER_NORMALIZATION_BEARER_TOKEN")
    taxonomy_bearer_token: str | None = Field(default=None, validation_alias="RUNNER_TAXONOMY_BEARER_TOKEN")

    concurrency: int = Field(default=12, gt=0, le=64, validation_alias="RUNNER_CONCURRENCY")
    parser_workers: int = Field(default=6, gt=0, validation_alias="RUNNER_PARSER_WORKERS")
    normalization_workers: int = Field(default=3, gt=0, validation_alias="RUNNER_NORMALIZATION_WORKERS")
    taxonomy_workers: int = Field(default=3, gt=0, validation_alias="RUNNER_TAXONOMY_WORKERS")

    batch_size: int = Field(default=100, gt=0, validation_alias="RUNNER_BATCH_SIZE")
    research_timeout_seconds: float = Field(default=3600, gt=0, validation_alias="RUNNER_RESEARCH_TIMEOUT_SECONDS")
    call_timeout_seconds: float = Field(default=120, gt=0, validation_alias="RUNNER_CALL_TIMEOUT_SECONDS")
    backoff_base_seconds: float = Field(default=2.0, gt=0, validation_alias="RUNNER_BACKOFF_BASE_SECONDS")
    backoff_max_seconds: float = Field(default=120, gt=0, validation_alias="RUNNER_BACKOFF_MAX_SECONDS")
    max_call_retries: int = Field(default=6, ge=0, validation_alias="RUNNER_MAX_CALL_RETRIES")
    max_family_retries: int = Field(default=2, ge=0, validation_alias="RUNNER_MAX_FAMILY_RETRIES")

    context_json: str = Field(default="", validation_alias="RUNNER_CONTEXT_JSON")
    tenant_id: str = Field(default="00000000-0000-0000-0000-000000000001", validation_alias="RUNNER_TENANT_ID")
    timezone: str = Field(default="Europe/Moscow", validation_alias="RUNNER_TIMEZONE")

    journal_dir: str = Field(default="tmp/pipeline-runner", validation_alias="RUNNER_JOURNAL_DIR")

    @classmethod
    def from_env(cls, *, explicit_env_file: str | None = None) -> "Settings":
        return load_settings(cls, env_file_var="RUNNER_ENV_FILE", explicit_env_file=explicit_env_file)

    def context(self) -> dict[str, object]:
        """Deterministic observation context for normalization; empty by default."""
        if not self.context_json.strip():
            return {"timezone": self.timezone}
        import json

        value: object = json.loads(self.context_json)
        if not isinstance(value, dict):
            raise ValueError("RUNNER_CONTEXT_JSON must be a JSON object")
        return cast(dict[str, object], value)
