"""Isolated default-Factory Docker acceptance with fully model-authored genesis.

Run from the repository root:
    uv run --project src/taxonomy_agent python src/runtime_gateway/scripts/smoke_factory_docker.py

Only the dedicated per-run log-runtime-factory-smoke Compose project is created;
its volumes are preserved for post-run diagnostics (D7).
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
import uuid

import httpx
from sqlalchemy import create_engine, text


ROOT = Path(__file__).resolve().parents[3]
# D7: unique per-run project/report; volumes are preserved (no down -v).
RUN_ID = uuid.uuid4().hex[:8]
PROJECT = f"log-runtime-factory-smoke-{RUN_ID}"
REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / f"factory_docker_smoke-{RUN_ID}.report.json"
RECORD_METADATA = {
    "record_id": "123e4567-e89b-12d3-a456-426655440000",
    "tenant_id": "factory-smoke-tenant",
    "received_timestamp": "2026-12-18T12:35:00+03:00",
    "raw_reference": "synthetic://rubackup.603.pool_group_deleted/ipv4_full_aware_timestamp",
}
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


def load_synthetic_fixture():
    """Load active-domain test data; no archived Python package is imported or executed."""
    from normalization_agent.domain.models.registry import NormalizationSnapshot
    from parser_agent.domain import RegistrySnapshot
    from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot

    payload = json.loads(Path(__file__).with_name("fixtures").joinpath("synthetic_factory.json").read_text(encoding="utf-8"))
    assert payload["format"] == "runtime-gateway-synthetic-factory-v1"
    cases = []
    for item in payload["spec"]["evidence"]["cases"]:
        case = dict(item)
        case["context"] = SimpleNamespace(**case["context"])
        cases.append(SimpleNamespace(**case))
    spec = SimpleNamespace(
        rule_id=payload["spec"]["rule_id"],
        evidence=SimpleNamespace(cases=cases),
    )
    candidate = SimpleNamespace(
        parser=RegistrySnapshot.model_validate(payload["parser"]),
        normalization=NormalizationSnapshot.model_validate(payload["normalization"]),
        taxonomy=TaxonomySnapshot.model_validate(payload["taxonomy"]),
    )
    return spec, candidate


def seed_parser():
    from parser_agent.services.runtime import runtime as parser_runtime

    spec, candidate = load_synthetic_fixture()
    parser_saved = parser_runtime.save_draft(candidate.parser)
    parser_published = parser_runtime.publish_draft(parser_saved["draft_id"])
    assert parser_published["ok"], parser_published
    active_parser = parser_runtime.load_active()
    return spec, candidate, active_parser


def seed_parser_and_normalization():
    from normalization_agent.services.publication import publish_draft as publish_normalization
    from normalization_agent.storage.drafts import save_draft as save_normalization_draft
    from normalization_agent.storage.releases import load_active as load_active_normalization
    from parser_agent.domain.models.contracts import parser_output_contract

    spec, candidate, active_parser = seed_parser()
    actual_parser = next(item for item in active_parser.parsers if item.parser_id == spec.rule_id)

    profile = candidate.normalization.normalization_profiles[0].model_copy(update={
        "parser_release": active_parser.version,
        "parser_schema_version": parser_output_contract(actual_parser, active_parser.version).schema_version,
    })
    normalization_candidate = candidate.normalization.model_copy(
        update={"version": 0, "normalization_profiles": [profile]},
    ).identified()
    normalization_saved = save_normalization_draft(
        normalization_candidate,
        parser_release=active_parser.version,
    )
    normalization_published = publish_normalization(
        normalization_saved["draft_id"],
        parser_snapshot=active_parser,
    )
    assert normalization_published["ok"], normalization_published
    active_normalization = load_active_normalization()
    return spec, candidate, active_parser, active_normalization


def selected_observation(spec, candidate, active_parser, active_normalization):
    selected = next(
        case
        for case in spec.evidence.cases
        if getattr(case, "case_id", "") == "ipv4_full_aware_timestamp"
    )
    definition = next(item for item in candidate.taxonomy.mappings if item.parser_id == spec.rule_id)
    evidence = next(case for case in definition.evidence if case.input.raw_evidence == selected.raw)
    parser_metadata = evidence.input.parser.model_copy(update={
        "parser_release": active_parser.version,
        "normalization_release": active_normalization.version,
    })
    return selected, evidence.input.model_copy(update={"parser": parser_metadata})


def build_genesis(observation):
    from taxonomy_agent.domain.models.factory import (
        FactoryApplicability,
        FactoryCondition,
        FactoryCore,
        FactoryEventType,
        FactoryEventTypeDictionary,
        FactoryInput,
        FactoryMappingDefinition,
        FactoryMappingEvidence,
        FactoryMappingRule,
        FactoryModuleDefinition,
        FactoryModuleField,
        FactoryNegativeModuleEvidence,
        FactoryPositiveModuleEvidence,
        FactorySnapshot,
    )

    normalized = {item.name: item.value for item in observation.normalized}
    origin_ip = normalized["event_source"]
    event_time = normalized["event_time"]
    assert isinstance(origin_ip, str) and origin_ip == "192.0.2.1"
    assert isinstance(event_time, str)
    record = FactoryInput(**RECORD_METADATA, observation=observation)
    received = datetime.fromisoformat(RECORD_METADATA["received_timestamp"]).astimezone(timezone.utc)
    occurred = datetime.fromisoformat(event_time).astimezone(timezone.utc)
    expected_origin = {"origin_ip": origin_ip}
    expected_all_types = {
        "text": "example",
        "signed": -42,
        "ratio": 1.25,
        "flag": True,
        "address": "2001:db8::1",
        "occurred": occurred.isoformat().replace("+00:00", "Z"),
        "payload": {"nested": [1, False, None]},
    }
    expected_core = FactoryCore(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        schema_version=2,
        received_timestamp=received,
        raw_reference=record.raw_reference,
        event_timestamp=occurred,
        event_type=["configuration_change"],
        event_modules=["all_types", "origin_v1"],
        event_severity=None,
        message=None,
    )
    negative_observation = observation.model_copy(update={
        "normalized": [item for item in observation.normalized if item.name != "event_source"],
    })
    origin = FactoryModuleDefinition(
        name="origin_v1",
        description="Ordinary model-authored projection of the proven log observer address",
        fields=[FactoryModuleField(
            name="origin_ip",
            type="ip",
            description="IP address of the log observer, not a network participant",
            consumer="Filter Factory records by the proven observer address",
        )],
        applicability=FactoryApplicability(
            all_of=[FactoryCondition(field="event_source", present=True)],
        ),
        mappings=[FactoryMappingRule(
            target="origin_ip",
            source_kind="normalized_field",
            source="event_source",
        )],
        positive_evidence=[FactoryPositiveModuleEvidence(
            input=observation,
            expected_values=expected_origin,
        )],
        negative_evidence=[FactoryNegativeModuleEvidence(
            input=negative_observation,
            reason="Without event_source evidence there is no proven observer address",
        )],
    )
    all_types_values = {
        **expected_all_types,
        "address": "2001:0db8::1",
        "occurred": event_time,
    }
    all_types = FactoryModuleDefinition(
        name="all_types",
        description="Ordinary generic projection covering every supported Factory field type",
        fields=[
            FactoryModuleField(
                name=name,
                type=field_type,
                description=f"Declared {field_type} value used by the typed module-search consumer",
                consumer=f"Read and filter {name} through the generic Factory projection API",
            )
            for name, field_type in {
                "text": "string",
                "signed": "integer",
                "ratio": "number",
                "flag": "boolean",
                "address": "ip",
                "occurred": "timestamp",
                "payload": "json",
            }.items()
        ],
        applicability=FactoryApplicability(
            all_of=[FactoryCondition(field="event_source", present=True)],
        ),
        mappings=[
            FactoryMappingRule(target=name, source_kind="constant", constant=all_types_values[name])
            for name in all_types_values
        ],
        positive_evidence=[FactoryPositiveModuleEvidence(
            input=observation,
            expected_values=expected_all_types,
        )],
        negative_evidence=[FactoryNegativeModuleEvidence(
            input=negative_observation,
            reason="Without event_source evidence the all-types projection is not applicable",
        )],
    )
    mapping = FactoryMappingDefinition(
        parser_id=observation.parser.parser_id,
        normalization_release=observation.parser.normalization_release,
        mappings=[
            FactoryMappingRule(
                target="event_timestamp",
                source_kind="normalized_field",
                source="event_time",
            ),
            FactoryMappingRule(
                target="event_type",
                source_kind="constant",
                constant="pool_group_deleted",
            ),
        ],
        evidence=[FactoryMappingEvidence(
            input=record,
            expected_core=expected_core,
            expected_modules={"origin_v1": expected_origin, "all_types": expected_all_types},
        )],
    )
    return FactorySnapshot(
        version=0,
        core_schema_version=2,
        event_types=FactoryEventTypeDictionary(
            version=0,
            values=[FactoryEventType(
                value="configuration_change",
                description="A proven mutation of an application configuration pool",
                aliases=["pool_group_deleted"],
                module_refs=["origin_v1", "all_types"],
            )],
        ),
        modules=[origin, all_types],
        mappings=[mapping],
    ).identified()


def assert_factory_success(response: httpx.Response, active_factory) -> dict:
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["mode"] == "factory"
    for forbidden in ("event", "taxonomy", "unmapped_normalized", "mp_artifact"):
        assert forbidden not in body, (forbidden, body)
    assert body["authoring"]["stages"] == []
    result = body["result"]
    assert set(result) == {"core", "applied_modules", "lineage", "releases"}
    core = result["core"]
    assert core["schema_version"] == 2
    assert core["event_modules"] == [item["name"] for item in result["applied_modules"]]
    assert core["record_id"] == RECORD_METADATA["record_id"]
    assert core["tenant_id"] == RECORD_METADATA["tenant_id"]
    assert core["raw_reference"] == RECORD_METADATA["raw_reference"]
    assert core["event_timestamp"] == "2026-12-18T09:34:56Z"
    assert core["event_type"] == ["configuration_change"]
    assert core["event_severity"] is None and core["message"] is None
    origin = next(item for item in result["applied_modules"] if item["name"] == "origin_v1")
    assert origin["values"] == {"origin_ip": "192.0.2.1"}
    registered_origin = next(item for item in active_factory.modules if item.name == "origin_v1")
    assert origin["content_hash"] == registered_origin.content_hash
    origin_lineage = next(item for item in result["lineage"] if item["field"] == "origin_v1.origin_ip")
    assert origin_lineage["value"] == "192.0.2.1"
    assert origin_lineage["source_value"] == "192.0.2.1"
    assert origin_lineage["normalized_field"] == "event_source"
    assert origin_lineage["normalized_lineage"] is not None
    event_type_lineage = next(item for item in result["lineage"] if item["field"] == "core.event_type")
    assert event_type_lineage["resolved_event_type_aliases"] == ["pool_group_deleted"]
    module_lineage = next(item for item in result["lineage"] if item["field"] == "core.event_modules")
    assert module_lineage["value"] == core["event_modules"]
    identities = result["releases"]
    assert identities["factory_release"] == active_factory.version
    assert identities["factory_content_hash"] == active_factory.content_hash
    assert identities["event_type_dictionary_version"] == active_factory.event_types.version
    assert identities["event_type_dictionary_content_hash"] == active_factory.event_types.content_hash
    assert body["releases"]["factory"] == active_factory.version
    return body


def seed_and_verify(environment: dict[str, str]) -> dict:
    postgres_port = published_port(environment, "postgres", 5432)
    gateway_port = published_port(environment, "gateway", 8880)
    taxonomy_port = published_port(environment, "taxonomy", 8802)
    database_url = (
        "postgresql+psycopg://log_runtime:log-runtime-local-only@"
        f"127.0.0.1:{postgres_port}/log_runtime_factory"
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

    from normalization_agent.services.runtime import RuntimeNormalization
    from taxonomy_agent.services.factory import RuntimeNativeTaxonomy

    preview_spec, _ = load_synthetic_fixture()
    preview_case = next(
        case
        for case in preview_spec.evidence.cases
        if getattr(case, "case_id", "") == "ipv4_full_aware_timestamp"
    )
    gateway = f"http://127.0.0.1:{gateway_port}"
    taxonomy = f"http://127.0.0.1:{taxonomy_port}"
    with httpx.Client(timeout=60) as client:
        empty_summary = client.get(f"{taxonomy}/v1/registry/summary")
        assert empty_summary.status_code == 200, empty_summary.text
        assert empty_summary.json()["mode"] == "factory"
        assert empty_summary.json()["release"] is None

        missing_metadata = client.post(
            f"{gateway}/v1/process",
            json={"raw": preview_case.raw, "authoring": "never"},
        )
        assert missing_metadata.status_code == 422, missing_metadata.text
        assert missing_metadata.json().get("error") == "factory_record_metadata_required", missing_metadata.text
        missing_run = client.get(f"{gateway}/v1/runs/{missing_metadata.json()['runtime_run_id']}")
        assert missing_run.status_code == 200, missing_run.text
        assert missing_run.json()["run"]["status"] == "failed"
        assert missing_run.json()["run"]["stages"] == []

    spec, candidate, active_parser, active_normalization = seed_parser_and_normalization()
    selected, observation = selected_observation(spec, candidate, active_parser, active_normalization)
    request_payload = {
        "raw": selected.raw,
        "context": {"timezone": selected.context.timezone},
        "target": "event",
        **RECORD_METADATA,
    }
    with httpx.Client(timeout=60) as client:
        empty_factory = client.post(
            f"{gateway}/v1/process",
            json={**request_payload, "authoring": "never"},
        )
        assert empty_factory.status_code == 422, empty_factory.text
        assert empty_factory.json()["error"] == "factory_active_release_missing"
        empty_run = client.get(f"{gateway}/v1/runs/{empty_factory.json()['runtime_run_id']}")
        assert [stage["stage"] for stage in empty_run.json()["run"]["stages"]] == [
            "parser",
            "normalization",
            "taxonomy",
        ]

    factory_service = RuntimeNativeTaxonomy(RuntimeNormalization(active_parser, active_normalization))
    genesis = build_genesis(observation)
    published = factory_service.publish_genesis(genesis)
    assert published["ok"] is True, published
    active_factory = factory_service.load_active()
    assert active_factory is not None
    assert active_factory.version == published["version"]
    assert active_factory.content_hash == published["content_hash"]

    with httpx.Client(timeout=60) as client:
        initial_response = client.post(f"{gateway}/v1/process", json=request_payload)
        initial = assert_factory_success(initial_response, active_factory)
        never_response = client.post(
            f"{gateway}/v1/process",
            json={**request_payload, "authoring": "never"},
        )
        never = assert_factory_success(never_response, active_factory)
        assert never["result"] == initial["result"]
        assert never["releases"] == initial["releases"]

    expected_normalized = next(
        case.expected
        for case in candidate.normalization.normalization_profiles[0].evidence
        if case.raw == selected.raw
    )
    assert initial["normalized"] == expected_normalized
    typed_result = initial["result"]
    release_identities = initial["releases"]

    compose(environment, "restart")
    compose(environment, "up", "-d", "--wait")
    gateway_port = published_port(environment, "gateway", 8880)
    taxonomy_port = published_port(environment, "taxonomy", 8802)
    postgres_port = published_port(environment, "postgres", 5432)
    gateway = f"http://127.0.0.1:{gateway_port}"
    taxonomy = f"http://127.0.0.1:{taxonomy_port}"
    database_url = (
        "postgresql+psycopg://log_runtime:log-runtime-local-only@"
        f"127.0.0.1:{postgres_port}/log_runtime_factory"
    )
    with httpx.Client(timeout=60) as client:
        restarted_response = client.post(
            f"{gateway}/v1/process",
            json={**request_payload, "authoring": "never"},
        )
        restarted = assert_factory_success(restarted_response, active_factory)
        assert restarted["result"] == typed_result
        assert restarted["releases"] == release_identities
        durable_summary = client.get(f"{taxonomy}/v1/registry/summary")
        assert durable_summary.status_code == 200, durable_summary.text
        assert durable_summary.json()["release"] == active_factory.version
        assert durable_summary.json()["content_hash"] == active_factory.content_hash

    counts = {}
    target = create_engine(database_url)
    with target.connect() as connection:
        for table in CASE_AND_RESEARCH_TABLES:
            counts[table] = connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
        mp_artifacts = connection.execute(text("SELECT COUNT(*) FROM taxonomy_mp_xp_artifacts")).scalar_one()
        mp_releases = connection.execute(text("SELECT COUNT(*) FROM taxonomy_releases")).scalar_one()
        factory_releases = connection.execute(text("SELECT COUNT(*) FROM taxonomy_factory_releases")).scalar_one()
    target.dispose()
    assert all(count == 0 for count in counts.values()), counts
    assert mp_artifacts == 0
    assert mp_releases == 0
    assert factory_releases == 1

    return {
        "ok": True,
        "evidence": "synthetic_non_vendor_factory_confirmed",
        "compose_project": PROJECT,
        "parser_id": spec.rule_id,
        "empty_registry_error": "factory_active_release_missing",
        "metadata_error": "factory_record_metadata_required",
        "metadata_rejected_before_parser_stages": True,
        "factory_release": active_factory.version,
        "factory_content_hash": active_factory.content_hash,
        "event_type": restarted["result"]["core"]["event_type"],
        "origin_v1": next(
            item["values"]
            for item in restarted["result"]["applied_modules"]
            if item["name"] == "origin_v1"
        ),
        "releases": restarted["releases"],
        "identical_before_restart": True,
        "identical_after_restart": True,
        "case_and_research_counts": counts,
        "mp_artifacts": mp_artifacts,
        "mp_releases": mp_releases,
        "mp_event_shape": False,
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
        "SEAWEEDFS_S3_PUBLISH_PORT": "0",
        "POLARIS_API_PUBLISH_PORT": "0",
        "POLARIS_MANAGEMENT_PUBLISH_PORT": "0",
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
        compose(environment, "down", "--remove-orphans")


if __name__ == "__main__":
    main()
