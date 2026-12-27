"""Единый механизм загрузки Settings: приоритет, env-file, кэш, валидации."""

from pathlib import Path

import pytest
from pydantic import Field

from agent_core.settings import (
    AgentSettingsBase,
    dotenv_values_cached,
    env_fingerprint,
    file_state,
    load_settings,
    public_settings_dict,
    require_postgres_url,
    resolve_env_file,
    settings_aliases,
)


class DemoSettings(AgentSettingsBase):
    sample: int = Field(default=1, validation_alias="DEMO_SAMPLE")
    api_token: str | None = Field(default=None, validation_alias="DEMO_TOKEN")
    api_url: str = Field(default="", validation_alias="DEMO_URL")


class DbSettings(AgentSettingsBase):
    database_url: str = Field(default="", validation_alias="DEMO_DATABASE_URL")


@pytest.fixture()
def demo_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("DEMO_SAMPLE", raising=False)
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    monkeypatch.delenv("DEMO_URL", raising=False)
    monkeypatch.delenv("DEMO_ENV_FILE", raising=False)
    path = tmp_path / "demo.env"
    path.write_text("DEMO_SAMPLE=5\nDEMO_TOKEN=abc\nDEMO_URL=postgresql+psycopg://host/db\n", encoding="utf-8")
    return path


def test_code_default_without_env_or_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE")
    assert settings.sample == 1
    assert settings.api_token is None


def test_env_file_beats_code_default(demo_env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_ENV_FILE", str(demo_env_file))
    settings = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE")
    assert settings.sample == 5
    assert settings.api_token == "abc"


def test_process_env_beats_env_file(demo_env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_ENV_FILE", str(demo_env_file))
    monkeypatch.setenv("DEMO_SAMPLE", "7")
    settings = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE")
    assert settings.sample == 7
    assert settings.api_token == "abc"  # файл продолжает заполнять то, чего нет в env


def test_explicit_init_argument_beats_env(demo_env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_SAMPLE", "7")
    settings = DemoSettings(sample=9, _env_file=str(demo_env_file))  # pyright: ignore[reportCallIssue]
    assert settings.sample == 9


def test_explicit_env_file_argument_beats_env_var(demo_env_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = tmp_path / "other.env"
    other.write_text("DEMO_SAMPLE=11\n", encoding="utf-8")
    monkeypatch.setenv("DEMO_ENV_FILE", str(demo_env_file))
    settings = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE", explicit_env_file=str(other))
    assert settings.sample == 11


def test_resolve_env_file_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_ENV_FILE", str(tmp_path / "from-var.env"))
    assert resolve_env_file(str(tmp_path / "explicit.env"), "DEMO_ENV_FILE") == str(tmp_path / "explicit.env")
    assert resolve_env_file(None, "DEMO_ENV_FILE") == str(tmp_path / "from-var.env")
    monkeypatch.delenv("DEMO_ENV_FILE")
    assert resolve_env_file(None, "DEMO_ENV_FILE") == str(Path(".env").resolve())


def test_unknown_env_file_keys_are_ignored(demo_env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = demo_env_file.with_name("extra.env")
    path.write_text("DEMO_SAMPLE=3\nTOTALLY_UNKNOWN=1\n", encoding="utf-8")
    monkeypatch.setenv("DEMO_ENV_FILE", str(path))
    settings = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE")
    assert settings.sample == 3


def test_cached_instance_reused_until_env_changes(demo_env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_ENV_FILE", str(demo_env_file))
    first = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE")
    second = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE")
    assert first is second
    monkeypatch.setenv("DEMO_SAMPLE", "13")
    third = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE")
    assert third is not first
    assert third.sample == 13


def test_missing_env_file_treated_as_empty_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    missing = str(tmp_path / "absent.env")
    assert file_state(missing) == 0
    settings = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE", explicit_env_file=missing)
    assert settings.sample == 1
    assert env_fingerprint()  # снимок env не пуст в тестовом окружении


def test_settings_aliases_contract() -> None:
    assert settings_aliases(DemoSettings) == {
        "DEMO_SAMPLE": "sample",
        "DEMO_TOKEN": "api_token",
        "DEMO_URL": "api_url",
    }


def test_postgres_url_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEMO_DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match="DEMO_DATABASE_URL is required"):
        require_postgres_url(load_settings(DbSettings, env_file_var="DEMO_ENV_FILE"), "DEMO_DATABASE_URL")

    monkeypatch.setenv("DEMO_DATABASE_URL", "sqlite:///local.db")
    with pytest.raises(ValueError, match="must use postgresql\\+psycopg"):
        require_postgres_url(load_settings(DbSettings, env_file_var="DEMO_ENV_FILE"), "DEMO_DATABASE_URL")

    monkeypatch.setenv("DEMO_DATABASE_URL", "postgresql+psycopg://parser:pw@127.0.0.1:55433/parser")
    require_postgres_url(load_settings(DbSettings, env_file_var="DEMO_ENV_FILE"), "DEMO_DATABASE_URL")
    require_postgres_url(load_settings(DbSettings, env_file_var="DEMO_ENV_FILE"), "DEMO_DATABASE_URL", required=False)


def test_public_dict_masks_secrets_and_urls(demo_env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_ENV_FILE", str(demo_env_file))
    settings = load_settings(DemoSettings, env_file_var="DEMO_ENV_FILE")
    payload = public_settings_dict(
        settings,
        secret_fields=frozenset({"api_token"}),
        url_fields=frozenset({"api_url"}),
    )
    assert payload["api_token"] is True
    assert payload["api_url"] == "<redacted>"
    assert payload["sample"] == 5


def test_dotenv_values_cached_reads_selected_file(demo_env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    values = dotenv_values_cached(str(demo_env_file), file_state(str(demo_env_file)))
    assert values["DEMO_SAMPLE"] == "5"
    assert values["DEMO_TOKEN"] == "abc"
