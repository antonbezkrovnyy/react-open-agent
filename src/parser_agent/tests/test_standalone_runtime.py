"""Explicit target selection and typed standalone process configuration."""

import os
from pathlib import Path

import pytest

from parser_agent.agent import cli, observation
from parser_agent.agent.modes import standalone_target_mode
from parser_agent.config import EXTERNAL_ADAPTER_ENV, Settings


def test_public_agent_requires_mode_without_env_or_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("PARSER_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("PARSER_TARGET_MODE", raising=False)
    with pytest.raises(ValueError, match="PARSER_TARGET_MODE is required; choose native or mp"):
        cli.make_agent()


def test_public_observation_rejects_coordinated_before_case_side_effects(monkeypatch):
    called = False

    def unexpected_start(raw):
        nonlocal called
        called = True
        raise AssertionError("case must not be created")

    monkeypatch.setattr(observation.runtime, "start_case", unexpected_start)
    with pytest.raises(ValueError, match="PARSER_TARGET_MODE must be native or mp"):
        observation.run_observation(object(), "raw", target_mode="coordinated")
    with pytest.raises(ValueError, match="invalid_tool_arguments"):
        observation.run_observation(object(), "raw", target_mode="native", coordinated=True)
    assert called is False


def test_run_raw_validates_mode_before_covered_dispatch(monkeypatch):
    monkeypatch.setattr(cli.runtime, "load_active", lambda: (_ for _ in ()).throw(AssertionError("unexpected dispatch")))
    with pytest.raises(ValueError, match="PARSER_TARGET_MODE must be native or mp"):
        cli.run_raw(object(), "already-covered", target_mode="coordinated")


def test_coordinated_adapter_is_separate_from_standalone_factory(monkeypatch):
    modes = []
    monkeypatch.setattr(cli, "_make_agent", lambda mode: modes.append(mode) or object())
    cli.make_coordinated_agent()
    assert modes == ["coordinated"]
    assert standalone_target_mode("mp") == "mp"


def test_typed_settings_env_file_precedence_and_secret_masking(monkeypatch, tmp_path):
    env_file = tmp_path / "parser.env"
    env_file.write_text(
        "PARSER_DATABASE_URL=postgresql+psycopg://file_user:file_secret@db:5432/parser\n"
        "PARSER_TARGET_MODE=mp\n"
        "PARSER_AGENT_MAX_MODEL_CALLS=17\n"
        "PARSER_API_WORKER_ENABLED=false\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PARSER_ENV_FILE", str(env_file))
    monkeypatch.setenv("PARSER_DATABASE_URL", "postgresql+psycopg://stale:stale@localhost/parser")
    monkeypatch.setenv("PARSER_TARGET_MODE", "native")
    monkeypatch.setenv("PARSER_AGENT_MAX_MODEL_CALLS", "40")

    configured = Settings.from_env()
    assert configured.require_target_mode() == "mp"
    assert configured.agent_max_model_calls == 17
    assert configured.api_worker_enabled is False
    assert configured.public_dict()["database_url"] == "<redacted>"


def test_alternate_env_file_does_not_fall_back_to_default_dotenv(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".env").write_text(
        "PARSER_TARGET_MODE=native\n"
        "PARSER_AGENT_MAX_MODEL_CALLS=99\n"
        "PARSER_AI_MODEL=must-not-load\n",
        encoding="utf-8",
    )
    alternate = tmp_path / "alternate.env"
    alternate.write_text(
        "PARSER_DATABASE_URL=postgresql+psycopg://parser:secret@db/parser\n"
        "PARSER_TARGET_MODE=mp\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PARSER_ENV_FILE", str(alternate))
    monkeypatch.delenv("PARSER_TARGET_MODE", raising=False)
    monkeypatch.delenv("PARSER_AGENT_MAX_MODEL_CALLS", raising=False)
    monkeypatch.delenv("PARSER_AI_MODEL", raising=False)

    configured = Settings.from_env()
    assert configured.target_mode == "mp"
    assert configured.agent_max_model_calls == 40
    assert configured.ai_model == "gpt-jet"


def test_selected_env_file_binds_mp_sdk_without_default_dotenv(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".env").write_text("MP_SIEM_DOCS_DIR=wrong-default-docs\n", encoding="utf-8")
    alternate = tmp_path / "alternate.env"
    alternate.write_text(
        "MP_SIEM_DOCS_DIR=selected-docs\n"
        "MP_SIEM_SDK_NORMALIZER_CLI=selected-normalizer\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PARSER_ENV_FILE", str(alternate))
    for name in EXTERNAL_ADAPTER_ENV:
        monkeypatch.delenv(name, raising=False)

    Settings.bind_external_adapters()
    assert Path(os.environ["MP_SIEM_DOCS_DIR"]).name == "selected-docs"
    assert os.environ["MP_SIEM_SDK_NORMALIZER_CLI"] == "selected-normalizer"


def test_ingestion_help_needs_no_database(monkeypatch, tmp_path):
    from parser_agent.entrypoints import ingest

    monkeypatch.setenv("PARSER_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("PARSER_DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["parser-ingest", "--help"])
    with pytest.raises(SystemExit) as exit_info:
        ingest.main()
    assert exit_info.value.code == 0


def test_settings_cache_is_invalidated_by_environment_changes(monkeypatch, tmp_path):
    monkeypatch.setenv("PARSER_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("PARSER_AGENT_MAX_MODEL_CALLS", "10")
    first = Settings.from_env(require_database=False)
    assert Settings.from_env(require_database=False) is first
    assert first.agent_max_model_calls == 10

    monkeypatch.setenv("PARSER_AGENT_MAX_MODEL_CALLS", "20")
    updated = Settings.from_env(require_database=False)
    assert updated is not first
    assert updated.agent_max_model_calls == 20


def test_settings_cache_resolves_relative_env_path_before_keying(monkeypatch, tmp_path):
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    (first_dir / ".env").write_text("PARSER_AGENT_MAX_MODEL_CALLS=11\n", encoding="utf-8")
    (second_dir / ".env").write_text("PARSER_AGENT_MAX_MODEL_CALLS=22\n", encoding="utf-8")
    monkeypatch.setenv("PARSER_ENV_FILE", ".env")

    monkeypatch.chdir(first_dir)
    first = Settings.from_env(require_database=False)
    monkeypatch.chdir(second_dir)
    second = Settings.from_env(require_database=False)
    assert first.agent_max_model_calls == 11
    assert second.agent_max_model_calls == 22
    assert first is not second


def test_positive_int_compatibility_seam_for_normalization(monkeypatch, tmp_path):
    monkeypatch.setenv("PARSER_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("NORMALIZATION_AGENT_MAX_MODEL_CALLS", "23")
    assert Settings.positive_int("NORMALIZATION_AGENT_MAX_MODEL_CALLS", 40) == 23


def test_execution_fingerprint_contains_all_shared_budgets():
    configured = Settings()
    fingerprint = configured.execution_fingerprint()
    assert fingerprint == (
        configured.max_raw_chars,
        configured.regex_timeout_seconds,
        configured.max_parse_steps,
        configured.max_parse_candidates,
        configured.max_parse_backtracks,
        configured.max_json_depth,
        configured.max_json_fields,
    )


def test_invalid_backoff_order_is_rejected(monkeypatch):
    monkeypatch.setenv("PARSER_DREAM_BACKOFF_MIN_SECONDS", "100")
    monkeypatch.setenv("PARSER_DREAM_BACKOFF_MAX_SECONDS", "60")
    monkeypatch.setenv("PARSER_ENV_FILE", str(Path("definitely-missing-parser-settings.env")))
    with pytest.raises(ValueError, match="PARSER_DREAM_BACKOFF_MIN_SECONDS must not exceed"):
        Settings.from_env(require_database=False)
