"""Pin the integrated runtime container topology without requiring Docker in unit tests."""

from pathlib import Path

import pytest

from runtime_gateway.config import Settings
from runtime_gateway.errors import ERROR_CATALOG
from runtime_gateway.storage.db import engine_for


ROOT = Path(__file__).resolve().parents[3]


def test_root_compose_contains_only_deterministic_runtime_services():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    for service in (
        "postgres",
        "searxng",
        "parser",
        "normalization",
        "clickhouse",
        "seaweedfs",
        "polaris-schema",
        "polaris-bootstrap",
        "polaris",
        "polaris-setup",
        "taxonomy",
        "gateway",
    ):
        assert f"\n  {service}:\n" in compose
    assert 'PARSER_API_WORKER_ENABLED: "false"' in compose
    assert "PARSER_TARGET_MODE: ${PARSER_TARGET_MODE:?" in compose
    assert "RUNTIME_TAXONOMY_MODE: ${TAXONOMY_MODE:-factory}" in compose
    assert "factory-archive:/var/lib/clickhouse/user_files/factory:ro" in compose
    assert 'user: "101:101"' in compose
    assert "clickhouse/clickhouse-server:26.8.71.3" in compose
    assert "chrislusf/seaweedfs:4.59" in compose
    assert "apache/polaris:1.9.1" in compose
    assert "apache/polaris-admin-tool:1.9.1" in compose
    assert "TAXONOMY_FACTORY_PROJECTION_BACKEND: ${TAXONOMY_FACTORY_PROJECTION_BACKEND:-iceberg}" in compose
    assert "PARSER_AGENT_ENV_FILE:-${AGENT_ENV_FILE:-" in compose
    assert "NORMALIZATION_AGENT_ENV_FILE:-${AGENT_ENV_FILE:-" in compose
    assert "TAXONOMY_AGENT_ENV_FILE:-${AGENT_ENV_FILE:-" in compose
    assert "POLARIS_PERSISTENCE_TYPE: relational-jdbc" in compose
    assert "CREATE SCHEMA IF NOT EXISTS polaris_schema" in compose
    assert "minio" not in compose.lower()
    assert "src/web" not in compose
    assert "rust_log_data_plane" not in compose
    for port in ("8123", "8333", "8181", "8182", "8800", "8801", "8802", "8880", "55434"):
        assert f"{port}" in compose


def test_mp_override_uses_one_shared_sidecar_without_agent_runtime_changes():
    override = (ROOT / "compose.mp.yaml").read_text(encoding="utf-8")
    assert override.count("\n  mp-siem-sdk:\n    image:") == 1
    assert override.count("environment: *mp-sdk-client-environment") == 3
    assert override.count("depends_on: *mp-sdk-dependency") == 3
    assert "MP_SIEM_SDK_PROFILE: ${TAXONOMY_REFERENCE:?" in override
    assert "PARSER_AGENT_MAX_MODEL_CALLS: ${PARSER_AGENT_MAX_MODEL_CALLS:-" in override
    assert "PARSER_AGENT_MAX_TOOL_CALLS: ${PARSER_AGENT_MAX_TOOL_CALLS:-" in override
    assert "sdk-dist: ${MP_SIEM_SDK_DIST_HOST_DIR:-" in override
    assert "docker.sock" not in override
    for package in ("parser_agent", "normalization_agent", "taxonomy_agent"):
        dockerfile = (ROOT / "src" / package / "Dockerfile").read_text(encoding="utf-8")
        for forbidden in ("wine64", "sdk-dist", "PTSIEMSDK", "DOTNET_ReadyToRun"):
            assert forbidden not in dockerfile


def test_agent_images_expose_their_runtime_entrypoints():
    expectations = {
        "normalization_agent": ("normalization-api", "8801"),
        "taxonomy_agent": ("taxonomy-api", "8802"),
        "runtime_gateway": ("runtime-gateway", "8880"),
    }
    for package, (entrypoint, port) in expectations.items():
        dockerfile = (ROOT / "src" / package / "Dockerfile").read_text(encoding="utf-8")
        assert f'CMD ["{entrypoint}"]' in dockerfile
        assert f"EXPOSE {port}" in dockerfile
        assert "USER root" not in dockerfile


def test_taxonomy_image_prepares_factory_archive_volume_for_non_root_writer():
    dockerfile = (ROOT / "src" / "taxonomy_agent" / "Dockerfile").read_text(encoding="utf-8")
    assert "mkdir -p /var/lib/taxonomy-agent/factory-archive/projections" in dockerfile
    assert "chown -R taxonomy-agent:taxonomy-agent /var/lib/taxonomy-agent" in dockerfile


def test_gateway_rejects_non_postgresql_storage_before_opening_a_connection():
    with pytest.raises(ValueError, match="runtime_database_url_requires_postgresql"):
        Settings(RUNTIME_STATE_DATABASE_URL="sqlite:///forbidden.db")
    with pytest.raises(ValueError, match="runtime_database_url_requires_postgresql"):
        engine_for("sqlite:///forbidden.db")
    assert "runtime_database_url_requires_postgresql" in ERROR_CATALOG


def test_gateway_dockerfile_does_not_copy_agent_packages():
    dockerfile = (ROOT / "src" / "runtime_gateway" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY runtime_gateway " in dockerfile
    for forbidden in ("parser_agent", "normalization_agent", "taxonomy_agent", "agent_core"):
        assert f"COPY {forbidden} " not in dockerfile
