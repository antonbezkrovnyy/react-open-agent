"""Isolated Docker end-to-end smoke with the explicitly synthetic RuBackup fixture.

Run from the repository root:
    uv run --project src/coordinated_workflow python src/runtime_gateway/scripts/smoke_docker.py

A separate per-run Compose project is created; its volumes are preserved for
post-run diagnostics (D7). No existing registry is reset.
"""

import json
import os
from pathlib import Path
import subprocess
import uuid

import httpx


ROOT = Path(__file__).resolve().parents[3]
# D7: each run gets its own Compose project and report, so reruns never reuse
# stale data and previous runs' environments/reports are preserved (no down -v).
RUN_ID = uuid.uuid4().hex[:8]
PROJECT = f"log-runtime-smoke-{RUN_ID}"
REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / f"docker_smoke-{RUN_ID}.report.json"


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


def seed_and_verify(environment: dict[str, str]) -> dict:
    postgres_port = published_port(environment, "postgres", 5432)
    gateway_port = published_port(environment, "gateway", 8880)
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

    from normalization_agent.services.publication import publish_draft as publish_normalization
    from normalization_agent.services.runtime import NormalizationService
    from normalization_agent.storage.drafts import save_draft as save_normalization_draft
    from normalization_agent.storage.releases import load_active as load_active_normalization
    from parser_agent.domain.models.contracts import parser_output_contract
    from parser_agent.services import runtime as parser_runtime
    from rule_orchestration import NativeBackend, load_mp_siem_28_taxonomy, synthetic_rubackup_603_spec
    from taxonomy_agent.services.runtime import TaxonomyService

    spec = synthetic_rubackup_603_spec()
    candidate = NativeBackend.lower(spec, load_mp_siem_28_taxonomy())
    parser_saved = parser_runtime.save_draft(candidate.parser)
    parser_published = parser_runtime.publish_draft(parser_saved["draft_id"])
    assert parser_published["ok"], parser_published
    active_parser = parser_runtime.load_active()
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

    updated_mappings = []
    for definition in candidate.taxonomy.mappings:
        evidence = []
        for case in definition.evidence:
            parser_metadata = case.input.parser.model_copy(update={
                "parser_release": active_parser.version,
                "normalization_release": active_normalization.version,
            })
            observation = case.input.model_copy(update={"parser": parser_metadata})
            evidence.append(case.model_copy(update={"input": observation}))
        updated_mappings.append(definition.model_copy(update={
            "normalization_release": active_normalization.version,
            "evidence": evidence,
        }))
    taxonomy_candidate = candidate.taxonomy.model_copy(update={
        "version": 0,
        "mappings": updated_mappings,
        "content_hash": "",
    }).identified()
    normalization_service = NormalizationService(active_parser, active_normalization)
    taxonomy_service = TaxonomyService(
        normalization_service,
        taxonomy="mp_siem_28.0",
        semantic_mode="lexical",
    )
    taxonomy_saved = taxonomy_service.save_draft(
        taxonomy_candidate,
        normalization_release=active_normalization.version,
    )
    taxonomy_published = taxonomy_service.publish_draft(taxonomy_saved["draft_id"])
    assert taxonomy_published["ok"], taxonomy_published

    selected = next(
        case
        for case in spec.evidence.cases
        if getattr(case, "case_id", "") == "ipv4_full_aware_timestamp"
    )
    expected_normalized = next(
        case.expected
        for case in profile.evidence
        if case.raw == selected.raw
    )
    expected_event = next(
        case.expected_event
        for definition in updated_mappings
        for case in definition.evidence
        if case.input.raw_evidence == selected.raw
    )
    context = {"timezone": selected.context.timezone}
    gateway = f"http://127.0.0.1:{gateway_port}"
    with httpx.Client(timeout=30) as client:
        ready = client.get(f"{gateway}/health/ready")
        ready.raise_for_status()
        processed = client.post(
            f"{gateway}/v1/process",
            json={"raw": selected.raw, "context": context, "target": "event"},
        )
        normalized_only = client.post(
            f"{gateway}/v1/process",
            json={"raw": selected.raw, "context": context, "target": "normalized"},
        )
        unknown = client.post(
            f"{gateway}/v1/process",
            json={"raw": "definitely unknown", "authoring": "never"},
        )

    assert processed.status_code == 200, processed.text
    result = processed.json()
    assert result["ok"] is True
    assert result["normalized"] == expected_normalized
    assert result["event"] == expected_event
    assert result["releases"] == {
        "parser": active_parser.version,
        "normalization": active_normalization.version,
        "taxonomy": taxonomy_service.load_active().version,
    }
    assert normalized_only.status_code == 200, normalized_only.text
    assert normalized_only.json()["normalized"] == expected_normalized
    assert "event" not in normalized_only.json()
    assert unknown.status_code == 422, unknown.text
    assert unknown.json()["error"] == "no_parser_matched", unknown.text
    return {
        "ok": True,
        "evidence": "synthetic_non_vendor_confirmed",
        "case_id": selected.case_id,
        "parser_id": spec.rule_id,
        "normalized": result["normalized"],
        "event": result["event"],
        "releases": result["releases"],
        "unknown_message_status": unknown.status_code,
        "unknown_message_error": unknown.json()["error"],
    }


def main() -> None:
    environment = dict(os.environ)
    environment.update({
        "PARSER_TARGET_MODE": "native",
        "TAXONOMY_MODE": "mp",
        "RUNTIME_TAXONOMY_MODE": "mp",
        "TAXONOMY_REFERENCE": "mp_siem_28.0",
        "TAXONOMY_TARGET_MODE": "native",
        "PARSER_API_PUBLISH_PORT": "0",
        "NORMALIZATION_API_PUBLISH_PORT": "0",
        "TAXONOMY_API_PUBLISH_PORT": "0",
        "RUNTIME_API_PUBLISH_PORT": "0",
        "RUNTIME_POSTGRES_PUBLISH_PORT": "0",
        "RUNTIME_SEARXNG_PUBLISH_PORT": "0",
        "CLICKHOUSE_HTTP_PUBLISH_PORT": "0",
        "SEAWEEDFS_S3_PUBLISH_PORT": "0",
        "POLARIS_API_PUBLISH_PORT": "0",
        "POLARIS_MANAGEMENT_PUBLISH_PORT": "0",
        "LOGICORE_EXPORT_API_PUBLISH_PORT": "0",
        "RUNTIME_DATABASE_URL": "",
        "RUNTIME_API_BEARER_TOKEN": "",
        "RUNTIME_UPSTREAM_BEARER_TOKEN": "",
    })
    try:
        compose(environment, "up", "-d", "--wait")
        report = seed_and_verify(environment)
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except subprocess.CalledProcessError as error:
        print(error.stdout)
        print(error.stderr)
        raise
    finally:
        # Preserve volumes (and thus the database/diagnostics) for post-run
        # inspection; only stop and remove containers (D7 retention policy).
        compose(environment, "down", "--remove-orphans")


if __name__ == "__main__":
    main()
