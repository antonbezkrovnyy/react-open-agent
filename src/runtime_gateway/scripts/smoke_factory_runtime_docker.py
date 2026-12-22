"""Isolated Factory archive + ClickHouse Core + lazy Parquet runtime acceptance."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

import clickhouse_connect
import httpx
from sqlalchemy import create_engine, text

from smoke_factory_docker import (
    RECORD_METADATA,
    assert_factory_success,
    build_genesis,
    seed_parser_and_normalization,
    selected_observation,
)


ROOT = Path(__file__).resolve().parents[3]
PROJECT = "log-runtime-factory-runtime-smoke"
REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / "factory_runtime_docker.report.json"
CASE_AND_RESEARCH_TABLES = (
    "parser_cases",
    "parser_research",
    "normalization_cases",
    "normalization_research",
    "taxonomy_cases",
    "taxonomy_research",
)


def compose(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", "-p", PROJECT, *args],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )


def published_port(environment: dict[str, str], service: str, container_port: int) -> str:
    address = compose(environment, "port", service, str(container_port)).stdout.strip()
    if not address:
        raise RuntimeError(f"No published port for {service}:{container_port}")
    return address.rsplit(":", 1)[1]


def core_client(port: str):
    from taxonomy_agent.services.factory_core import ClickHouseFactoryCore

    return ClickHouseFactoryCore(
        host="127.0.0.1",
        port=int(port),
        username="default",
        password="factory-local-only",
        database="factory",
    )


def read_container_archive(environment: dict[str, str], content_hash: str) -> dict:
    code = (
        "import json, os; "
        "from taxonomy_agent.services.factory_archive import FactoryArchiveStore; "
        f"envelope, _ = FactoryArchiveStore(os.environ['TAXONOMY_FACTORY_ARCHIVE_DIR']).read('{content_hash}'); "
        "print(json.dumps(envelope.model_dump(mode='json')))"
    )
    output = compose(environment, "exec", "-T", "taxonomy", "python", "-c", code).stdout.strip()
    return json.loads(output)


def parquet_file_count(environment: dict[str, str]) -> int:
    code = (
        "import os; from pathlib import Path; "
        "root = Path(os.environ['TAXONOMY_FACTORY_ARCHIVE_DIR']) / 'projections'; "
        "print(len(list(root.rglob('*.parquet'))))"
    )
    output = compose(environment, "exec", "-T", "taxonomy", "python", "-c", code).stdout.strip()
    return int(output)


def seed_and_verify(environment: dict[str, str]) -> dict:
    from normalization_agent.services.runtime import NormalizationService
    from taxonomy_agent.domain.models.factory import FACTORY_ARCHIVE_SCHEMA_VERSION, FactoryArchiveEnvelope
    from taxonomy_agent.engine.factory import apply_factory
    from taxonomy_agent.services.factory import FactoryService
    from taxonomy_agent.services.factory_archive import FactoryArchiveStore
    from taxonomy_agent.services.factory_core import CORE_COLUMNS
    from taxonomy_agent.services.factory_persistence import FactoryPersistenceService

    postgres_port = published_port(environment, "postgres", 5432)
    gateway_port = published_port(environment, "gateway", 8880)
    clickhouse_port = published_port(environment, "clickhouse", 8123)
    database_url = (
        "postgresql+psycopg://log_runtime:log-runtime-local-only@"
        f"127.0.0.1:{postgres_port}/log_runtime"
    )
    os.environ.update({
        "PARSER_DATABASE_URL": database_url,
        "NORMALIZATION_DATABASE_URL": database_url,
        "TAXONOMY_DATABASE_URL": database_url,
        "PARSER_TARGET_MODE": "native",
        "PARSER_SEMANTIC_MODE": "lexical",
        "TAXONOMY_SEMANTIC_MODE": "lexical",
        "PARSER_ENV_FILE": str(ROOT / "src" / "runtime_gateway" / "tmp" / "missing-smoke.env"),
    })
    spec, candidate, active_parser, active_normalization = seed_parser_and_normalization()
    selected, observation = selected_observation(spec, candidate, active_parser, active_normalization)
    normalization_service = NormalizationService(active_parser, active_normalization)
    factory_service = FactoryService(normalization_service)
    published = factory_service.publish_genesis(build_genesis(observation))
    assert published["ok"] is True, published
    active_factory = factory_service.load_active()
    assert active_factory is not None
    gateway = f"http://127.0.0.1:{gateway_port}"
    request_payload = {
        "raw": selected.raw,
        "context": {"timezone": selected.context.timezone},
        "target": "event",
        "authoring": "never",
        "persist": "runtime",
        **RECORD_METADATA,
    }
    module_query = {
        "tenant_id": RECORD_METADATA["tenant_id"],
        "module_name": "origin_v1",
        "factory_release": active_factory.version,
        "received_start": "2026-12-18T00:00:00Z",
        "received_before": "2026-12-19T00:00:00Z",
        "materialize": "never",
        "filters": {"origin_ip": "192.0.2.1"},
        "limit": 10,
    }
    with httpx.Client(timeout=60) as client:
        first_response = client.post(f"{gateway}/v1/process", json=request_payload)
        first = assert_factory_success(first_response, active_factory)
        assert first["persistence"]["ok"] is True
        assert first["persistence"]["state"] == "core_ready"
        assert first["persistence"]["deduplicated"] is False
        content_hash = first["persistence"]["content_hash"]
        second_response = client.post(f"{gateway}/v1/process", json=request_payload)
        second = assert_factory_success(second_response, active_factory)
        assert second["persistence"]["deduplicated"] is True
        assert second["persistence"]["content_hash"] == content_hash
        assert second["result"] == first["result"]
        assert second["releases"] == first["releases"]

        missing_response = client.post(f"{gateway}/v1/factory/modules/search", json=module_query)
        assert missing_response.status_code == 200, missing_response.text
        missing = missing_response.json()
        assert missing["ok"] is False and missing["status"] == "materialization_required"
        assert missing["errors"] == ["materialization_required"]
        assert missing["source_row_count"] == 1 and missing["records"] == []
        assert parquet_file_count(environment) == 0

        cold_response = client.post(
            f"{gateway}/v1/factory/modules/search",
            json={**module_query, "materialize": "auto"},
        )
        assert cold_response.status_code == 200, cold_response.text
        cold = cold_response.json()
        assert cold["ok"] is True and cold["status"] == "ready" and cold["materialized"] is True
        assert cold["source_row_count"] == 1 and len(cold["records"]) == 1
        assert cold["generation_id"] and cold["physical_sha256"]
        assert "factory/projections" not in cold_response.text
        record = cold["records"][0]
        assert record == {
            "record_id": RECORD_METADATA["record_id"],
            "tenant_id": RECORD_METADATA["tenant_id"],
            "received_timestamp": "2026-12-18T09:35:00Z",
            "event_timestamp": "2026-12-18T09:34:56Z",
            "origin_ip": "192.0.2.1",
        }
        assert parquet_file_count(environment) == 1

        warm_response = client.post(f"{gateway}/v1/factory/modules/search", json=module_query)
        assert warm_response.status_code == 200, warm_response.text
        warm = warm_response.json()
        assert warm["ok"] is True and warm["materialized"] is False
        assert warm["source_set_hash"] == cold["source_set_hash"]
        assert warm["generation_id"] == cold["generation_id"]
        assert warm["physical_sha256"] == cold["physical_sha256"]
        assert warm["records"] == cold["records"]
        assert parquet_file_count(environment) == 1

        denied_response = client.post(
            f"{gateway}/v1/factory/modules/search",
            json={**module_query, "tenant_id": "different-tenant", "materialize": "auto"},
        )
        assert denied_response.status_code == 200, denied_response.text
        denied = denied_response.json()
        assert denied["ok"] is True and denied["status"] == "empty"
        assert denied["source_row_count"] == 0 and denied["records"] == []
        assert parquet_file_count(environment) == 1

    archived = read_container_archive(environment, content_hash)
    assert archived["content_hash"] == content_hash
    assert archived["input"]["record_id"] == RECORD_METADATA["record_id"]
    assert archived["normalization"]["raw"] == selected.raw
    assert archived["expected"] == first["result"]
    core = core_client(clickhouse_port)
    rows = core.read(RECORD_METADATA["tenant_id"], RECORD_METADATA["record_id"])
    assert len(rows) == 1
    assert rows[0].model_dump(mode="json") == first["result"]["core"]
    assert core.read("different-tenant", RECORD_METADATA["record_id"]) == []
    core.close()

    compose(environment, "restart")
    compose(environment, "up", "-d", "--wait")
    gateway_port = published_port(environment, "gateway", 8880)
    clickhouse_port = published_port(environment, "clickhouse", 8123)
    postgres_port = published_port(environment, "postgres", 5432)
    database_url = (
        "postgresql+psycopg://log_runtime:log-runtime-local-only@"
        f"127.0.0.1:{postgres_port}/log_runtime"
    )
    os.environ.update({
        "PARSER_DATABASE_URL": database_url,
        "NORMALIZATION_DATABASE_URL": database_url,
        "TAXONOMY_DATABASE_URL": database_url,
    })
    gateway = f"http://127.0.0.1:{gateway_port}"
    with httpx.Client(timeout=60) as client:
        restarted_response = client.post(f"{gateway}/v1/process", json=request_payload)
        restarted = assert_factory_success(restarted_response, active_factory)
        assert restarted["persistence"]["deduplicated"] is True
        assert restarted["persistence"]["content_hash"] == content_hash
        assert restarted["result"] == first["result"]
        assert restarted["releases"] == first["releases"]
        restarted_projection_response = client.post(f"{gateway}/v1/factory/modules/search", json=module_query)
        assert restarted_projection_response.status_code == 200, restarted_projection_response.text
        restarted_projection = restarted_projection_response.json()
        assert restarted_projection["ok"] is True and restarted_projection["materialized"] is False
        assert restarted_projection["source_set_hash"] == cold["source_set_hash"]
        assert restarted_projection["generation_id"] == cold["generation_id"]
        assert restarted_projection["physical_sha256"] == cold["physical_sha256"]
        assert restarted_projection["records"] == cold["records"]
        assert parquet_file_count(environment) == 1
    core = core_client(clickhouse_port)
    assert len(core.read(RECORD_METADATA["tenant_id"], RECORD_METADATA["record_id"])) == 1
    core.close()

    record = active_factory.mappings[0].evidence[0].input
    normalized = normalization_service.normalize(record.observation.parser.parser_id, record.observation.raw_evidence, {})
    execution = apply_factory(active_factory, record)
    assert execution.ok, execution.errors
    envelope = FactoryArchiveEnvelope(
        schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
        input=record,
        normalization=normalized,
        expected=execution.result,
    ).identified()
    with tempfile.TemporaryDirectory(prefix="factory-runtime-acceptance-") as archive_dir:
        archive = FactoryArchiveStore(archive_dir)
        persistence = FactoryPersistenceService(factory_service, archive, core_client(clickhouse_port))
        deduplicated = persistence.persist_envelope(envelope)
        assert deduplicated.ok and deduplicated.deduplicated, deduplicated
        changed_core = envelope.expected.core.model_copy(update={"message": "conflicting content"})
        changed = envelope.model_copy(update={
            "expected": envelope.expected.model_copy(update={"core": changed_core}),
            "content_hash": "",
        }).identified()
        conflict = persistence.persist_envelope(changed)
        assert conflict.ok is False and conflict.errors == ["factory_archive_identity_conflict"]

        crash_record = record.model_copy(update={
            "record_id": uuid4(),
            "tenant_id": uuid4(),
        })
        crash_execution = apply_factory(active_factory, crash_record)
        crash_envelope = FactoryArchiveEnvelope(
            schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
            input=crash_record,
            normalization=normalized,
            expected=crash_execution.result,
        ).identified()
        real_core = core_client(clickhouse_port)

        class CrashAfterInsert:
            def __init__(self, delegate):
                self.delegate = delegate
                self.crashed = False

            def insert(self, core):
                self.delegate.insert(core)
                if not self.crashed:
                    self.crashed = True
                    raise RuntimeError("intentional post-insert crash")

            def read(self, tenant_id, record_id):
                return self.delegate.read(tenant_id, record_id)

        crashing_core = CrashAfterInsert(real_core)
        crashing = FactoryPersistenceService(factory_service, archive, crashing_core)
        failed = crashing.persist_envelope(crash_envelope)
        assert failed.ok is False and failed.state == "core_failed"
        reconciled = crashing.persist_envelope(crash_envelope)
        assert reconciled.ok and reconciled.deduplicated
        reconciled_rows = real_core.read(crash_record.tenant_id, crash_record.record_id)
        assert len(reconciled_rows) == 1
        assert real_core.read("different-tenant", crash_record.record_id) == []
        real_core.close()

    target = create_engine(database_url)
    with target.connect() as connection:
        catalog_state = connection.execute(
            text(
                "SELECT state FROM taxonomy_factory_record_states "
                "WHERE tenant_id = :tenant_id AND record_id = :record_id",
            ),
            {"tenant_id": RECORD_METADATA["tenant_id"], "record_id": RECORD_METADATA["record_id"]},
        ).scalar_one()
        counts = {
            table: connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
            for table in CASE_AND_RESEARCH_TABLES
        }
        mp_artifacts = connection.execute(text("SELECT COUNT(*) FROM taxonomy_mp_xp_artifacts")).scalar_one()
        materializations = connection.execute(text(
            "SELECT state, row_count, source_set_hash, physical_sha256 FROM taxonomy_factory_materializations",
        )).all()
    target.dispose()
    assert catalog_state == "core_ready"
    assert all(count == 0 for count in counts.values()), counts
    assert mp_artifacts == 0
    assert len(materializations) == 1
    materialization = materializations[0]
    assert materialization.state == "ready" and materialization.row_count == 1
    assert materialization.source_set_hash == cold["source_set_hash"]
    assert materialization.physical_sha256 == cold["physical_sha256"]

    admin = clickhouse_connect.get_client(
        host="127.0.0.1",
        port=int(clickhouse_port),
        username="default",
        password="factory-local-only",
        database="default",
    )
    described = admin.query("DESCRIBE TABLE factory.core")
    columns = tuple(row[0] for row in described.result_rows)
    admin.close()
    assert columns == CORE_COLUMNS

    return {
        "ok": True,
        "evidence": "factory_archive_clickhouse_runtime_confirmed",
        "compose_project": PROJECT,
        "content_hash": content_hash,
        "factory_release": active_factory.version,
        "releases": restarted["releases"],
        "archive_readback": True,
        "retry_deduplicated": True,
        "restart_deduplicated": True,
        "identical_result_after_restart": True,
        "core_rows_after_retries": 1,
        "crash_reconciled_without_duplicates": True,
        "identity_conflict": "factory_archive_identity_conflict",
        "cross_tenant_denied": True,
        "core_columns": list(columns),
        "module_cold_auto_materialized": True,
        "module_warm_never_reused": True,
        "module_restart_never_reused": True,
        "module_source_set_hash": cold["source_set_hash"],
        "module_physical_sha256": cold["physical_sha256"],
        "module_records": restarted_projection["records"],
        "materialization_ready_rows": materialization.row_count,
        "case_and_research_counts": counts,
        "mp_artifacts": mp_artifacts,
    }


def main() -> None:
    environment = dict(os.environ)
    environment.update({
        "PARSER_TARGET_MODE": "native",
        "TAXONOMY_MODE": "factory",
        "RUNTIME_TAXONOMY_MODE": "factory",
        "TAXONOMY_TARGET_MODE": "native",
        "PARSER_API_PUBLISH_PORT": "0",
        "NORMALIZATION_API_PUBLISH_PORT": "0",
        "TAXONOMY_API_PUBLISH_PORT": "0",
        "LOGICORE_EXPORT_API_PUBLISH_PORT": "0",
        "RUNTIME_API_PUBLISH_PORT": "0",
        "RUNTIME_POSTGRES_PUBLISH_PORT": "0",
        "RUNTIME_SEARXNG_PUBLISH_PORT": "0",
        "CLICKHOUSE_HTTP_PUBLISH_PORT": "0",
        "RUNTIME_DATABASE_URL": "",
        "RUNTIME_API_BEARER_TOKEN": "",
        "RUNTIME_UPSTREAM_BEARER_TOKEN": "",
    })
    try:
        compose(environment, "up", "-d", "--wait", "--build")
        report = seed_and_verify(environment)
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except subprocess.CalledProcessError as error:
        print(error.stdout)
        print(error.stderr)
        raise
    finally:
        compose(environment, "down", "-v", "--remove-orphans")


if __name__ == "__main__":
    main()
