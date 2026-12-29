from __future__ import annotations


from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MP_AUTHORING_", extra="ignore")

    taxonomy_reference: str = "mp_siem_28.0"
    parser_url: str = "http://127.0.0.1:19700"
    agent_max_model_calls: int = 200
    agent_max_tool_calls: int = 400
    agent_deadline_seconds: int = 3600
    trace_dir: str = "tmp/mp-authoring"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls()


settings = Settings.from_env()
