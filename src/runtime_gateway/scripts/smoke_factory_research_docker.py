"""Live isolated Factory research with real LLM, durable publication and replay."""

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import UUID, uuid4

import httpx
from normalization_agent.domain.models.registry import NormalizationResult
from sqlalchemy import create_engine, text

from smoke_factory_docker import RECORD_METADATA, seed_parser


ROOT = Path(__file__).resolve().parents[3]
# D7: unique per-run project/reports; volumes are preserved (no down -v).
RUN_ID = uuid4().hex[:8]
PROJECT = f"log-runtime-factory-research-smoke-{RUN_ID}"
REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / f"factory_research_docker-{RUN_ID}.report.json"
PARTIAL_REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / f"factory_research_docker-{RUN_ID}.partial.json"
FAILURE_LOG = ROOT / "src" / "runtime_gateway" / "tmp" / f"factory_research_docker-{RUN_ID}.docker.log"


def compose(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", "--profile", "logs", "-p", PROJECT, *args],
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


def read_run_logs(environment: dict[str, str], runtime_run_id: str) -> dict:
    """Wait for structured run evidence and prove the project's VictoriaLogs read path."""
    port = published_port(environment, "victorialogs", 9428)
    query = f'{{compose_project="{PROJECT}"}} AND runtime_run_id:={runtime_run_id}'
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 45
    events = []
    while time.monotonic() < deadline:
        response = httpx.post(
            f"{url}/select/logsql/query",
            data={"query": query, "limit": "1000"},
            timeout=10,
        )
        response.raise_for_status()
        events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        if any(item.get("event") == "normalization_http_request" for item in events):
            ui = httpx.get(f"{url}/select/vmui/", timeout=10)
            assert ui.status_code == 200, ui.status_code
            return {
                "ok": True,
                "query": query,
                "matched_events": len(events),
                "normalization_http_events": sum(
                    item.get("event") == "normalization_http_request" for item in events
                ),
                "services": sorted({item.get("service", "") for item in events}),
                "ui_url": f"{url}/select/vmui/",
                "restart_ui_command": f"docker compose --profile logs -p {PROJECT} up -d victorialogs",
            }
        time.sleep(1)
    raise AssertionError(f"VictoriaLogs has no structured HTTP event for {runtime_run_id}; query={query}")


def research_payload(normalization, *, parser_release: int, normalization_release: int) -> dict:
    return {
        "normalization": normalization.model_dump(mode="json"),
        "parser_release": parser_release,
        "normalization_release": normalization_release,
        **RECORD_METADATA,
    }


def assert_factory_result(body: dict, active_factory) -> None:
    assert body["ok"] is True, body
    if "mode" in body:
        assert body["mode"] == "factory", body
    result = body["result"]
    assert set(result) == {"core", "applied_modules", "lineage", "releases"}
    assert set(result["core"]) == {
        "record_id",
        "tenant_id",
        "schema_version",
        "received_timestamp",
        "raw_reference",
        "event_timestamp",
        "event_type",
        "event_modules",
        "event_severity",
        "message",
    }
    assert result["core"]["schema_version"] == 2
    assert result["core"]["record_id"] == RECORD_METADATA["record_id"]
    assert result["core"]["event_type"]
    assert all("rubackup" not in value for value in result["core"]["event_type"])
    assert result["core"]["event_modules"] == [item["name"] for item in result["applied_modules"]]
    assert result["releases"]["factory_release"] == active_factory.version
    assert result["releases"]["factory_content_hash"] == active_factory.content_hash
    assert any(item["name"] == "origin_v1" for item in result["applied_modules"])
    for module in result["applied_modules"]:
        assert "rubackup" not in module["name"] and "pool_group" not in module["name"], module
        assert module["description"].strip(), module
        assert module["fields"], module
        assert {field["name"] for field in module["fields"]} == set(module["values"]), module
        for field in module["fields"]:
            assert "operator" not in field["name"], field
            assert field["type"] and field["description"].strip() and field["consumer"].strip(), field
    assert result["lineage"]


def assert_normalized_coverage(
    result: dict,
    observation,
    *,
    observer_value: str,
    actor_value: str,
    participant_ip: str,
) -> dict:
    """Prove complete normalized coverage and semantic roles without prescribing canonical field names."""
    normalized = {item.name: item.value for item in observation.normalized}
    lineage = result["lineage"]

    def sourced(name: str) -> list[dict]:
        return [item for item in lineage if item.get("normalized_field") == name]

    emitted = sorted(name for name in normalized if sourced(name))
    duplicates = {}
    for name, value in normalized.items():
        matches = sourced(name)
        if matches:
            assert any(item["source_value"] == value for item in matches), (name, value, matches)
            continue
        equivalent = sorted(
            other_name
            for other_name, other_value in normalized.items()
            if other_name != name and other_value == value and sourced(other_name)
        )
        assert equivalent, f"Normalized value {name}={value!r} has no emitted lineage or emitted exact duplicate"
        duplicates[name] = equivalent

    assert any(
        item["field"] == "core.event_timestamp" and item.get("normalized_field")
        for item in lineage
    )
    assert any(
        item["field"].startswith("origin_v1.")
        and item["value"] == observer_value
        and item["source_value"] == observer_value
        for item in lineage
    ), {"observer_value": observer_value, "applied_modules": result["applied_modules"]}
    for role, value in (("actor", actor_value), ("participant_ip", participant_ip)):
        assert any(
            item["value"] == value
            and item["source_value"] == value
            and not item["field"].startswith(("core.", "origin_v1."))
            for item in lineage
        ), f"{role}={value!r} must be preserved as a subject-matter value, not hidden in Core or origin_v1"
    assert any(
        item["value"] == actor_value
        and ("subject" in item["field"] or "actor" in item["field"])
        and not item["field"].startswith(("core.", "origin_v1."))
        for item in lineage
    ), "The account value must use a generic subject/actor role rather than an operator-specific field"
    return {"emitted": emitted, "exact_duplicates": duplicates}


def seed_and_verify(environment: dict[str, str]) -> dict:
    postgres_port = published_port(environment, "postgres", 5432)
    gateway_port = published_port(environment, "gateway", 8880)
    normalization_port = published_port(environment, "normalization", 8801)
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
        "NORMALIZATION_MODE": "native",
        "PARSER_SEMANTIC_MODE": "lexical",
        "TAXONOMY_SEMANTIC_MODE": "lexical",
        "PARSER_ENV_FILE": str(ROOT / "src" / "runtime_gateway" / "tmp" / "missing-smoke.env"),
    })

    from normalization_agent.services.runtime import RuntimeNormalization
    from normalization_agent.storage.releases import load_active as load_active_normalization
    from taxonomy_agent.services.factory import RuntimeNativeTaxonomy

    spec, _, active_parser = seed_parser()
    selected = next(
        case
        for case in spec.evidence.cases
        if getattr(case, "case_id", "") == "ipv4_full_aware_timestamp"
    )
    empty_normalization = load_active_normalization()
    assert empty_normalization.version == 0 and not empty_normalization.normalization_profiles
    gateway = f"http://127.0.0.1:{gateway_port}"
    normalization = f"http://127.0.0.1:{normalization_port}"
    taxonomy = f"http://127.0.0.1:{taxonomy_port}"
    request_payload = {
        "raw": selected.raw,
        "context": {"timezone": selected.context.timezone},
        "target": "event",
        "authoring": "auto",
        "persist": "runtime",
        **RECORD_METADATA,
    }
    with httpx.Client(timeout=3600) as client:
        empty = client.get(f"{taxonomy}/v1/registry/summary")
        assert empty.status_code == 200 and empty.json()["release"] is None
        response = client.post(f"{gateway}/v1/process", json=request_payload)
        initial = response.json()
        runtime_run_id = initial.get("runtime_run_id") or response.headers.get("x-runtime-run-id")
        PARTIAL_REPORT.parent.mkdir(parents=True, exist_ok=True)
        PARTIAL_REPORT.write_text(json.dumps({
            "compose_project": PROJECT,
            "http_status": response.status_code,
            "initial": initial,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        assert runtime_run_id, initial
        observability = read_run_logs(environment, runtime_run_id)
        PARTIAL_REPORT.write_text(json.dumps({
            "compose_project": PROJECT,
            "http_status": response.status_code,
            "initial": initial,
            "observability": observability,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        assert response.status_code == 200, response.text
        active_normalization = load_active_normalization()
        assert active_normalization.version > 0 and active_normalization.normalization_profiles
        normalization_service = RuntimeNormalization(active_parser, active_normalization)
        factory_service = RuntimeNativeTaxonomy(normalization_service)
        active_factory = factory_service.load_active()
        assert active_factory is not None
        assert_factory_result(initial, active_factory)
        assert initial["persistence"]["state"] == "core_ready"
        assert initial["releases"]["normalization"] == active_normalization.version
        normalization_stages = [
            stage for stage in initial["authoring"]["stages"] if stage["stage"] == "normalization"
        ]
        assert len(normalization_stages) == 1 and normalization_stages[0].get("case_id")
        taxonomy_stages = [stage for stage in initial["authoring"]["stages"] if stage["stage"] == "taxonomy"]
        assert len(taxonomy_stages) == 1 and taxonomy_stages[0].get("case_id")
        normalized = NormalizationResult.model_validate(normalization_service.normalize(
            spec.rule_id,
            selected.raw,
            {"timezone": selected.context.timezone},
        ))
        used_capture_names = {
            source.removeprefix("$.")
            for item in normalized.lineage
            for source in item.source_values
        }
        assert set(normalized.captures) <= used_capture_names | set(normalized.unused_captures), {
            "captures": sorted(normalized.captures),
            "used": sorted(used_capture_names),
            "unused": sorted(normalized.unused_captures),
        }
        current_record = factory_service.build_input(
            normalized,
            record_id=UUID(RECORD_METADATA["record_id"]),
            tenant_id=RECORD_METADATA["tenant_id"],
            received_timestamp=datetime.fromisoformat(RECORD_METADATA["received_timestamp"]),
            raw_reference=RECORD_METADATA["raw_reference"],
            parser_release=active_parser.version,
            normalization_release=active_normalization.version,
        )
        observation = current_record.observation

        additional = [item for item in initial["result"]["applied_modules"] if item["name"] != "origin_v1"]
        extension = None
        if not additional:
            normalized = NormalizationResult.model_validate(normalization_service.normalize(
                spec.rule_id,
                selected.raw,
                {"timezone": selected.context.timezone},
            ))
            extension_response = client.post(
                f"{taxonomy}/v1/research",
                json=research_payload(
                    normalized,
                    parser_release=active_parser.version,
                    normalization_release=active_normalization.version,
                ),
            )
            assert extension_response.status_code == 200, extension_response.text
            extension = extension_response.json()
            assert extension["ok"] is True, extension
            active_factory = factory_service.load_active()
            assert active_factory is not None
            assert_factory_result(extension["mapping"], active_factory)
            additional = [item for item in extension["mapping"]["result"]["applied_modules"] if item["name"] != "origin_v1"]
        assert additional, "The model must create at least one reusable subject-matter extension beyond origin_v1"
        coverage_result = initial if extension is None else extension["mapping"]
        PARTIAL_REPORT.parent.mkdir(parents=True, exist_ok=True)
        PARTIAL_REPORT.write_text(json.dumps({
            "initial": initial,
            "extension": extension,
            "observability": observability,
            "active_factory": active_factory.model_dump(mode="json"),
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        normalized_coverage = assert_normalized_coverage(
            coverage_result["result"],
            observation,
            observer_value=str(selected.expected_values["event_source"]),
            actor_value=str(selected.expected_values["account_name"]),
            participant_ip=str(selected.expected_values["source_ip"]),
        )

        variant_raw = selected.raw.replace(
            "|RuBackup|1.0|603|Pool group deleted|6|",
            "|RuBackup|2.0|603|Pool group deleted|7|",
        ).replace("user=admin", "user=operator").replace(
            "src=192.0.2.10/backup/pool",
            "src=192.0.2.20/backup/other",
        )
        assert "|RuBackup|2.0|603|Pool group deleted|7|" in variant_raw
        assert "user=operator" in variant_raw and "src=192.0.2.20/backup/other" in variant_raw
        variant_metadata = {
            **RECORD_METADATA,
            "record_id": "123e4567-e89b-12d3-a456-426655440001",
            "received_timestamp": "2026-12-18T12:35:01+03:00",
            "raw_reference": "synthetic://rubackup.603.pool_group_deleted/variant_severity_7",
        }
        variant_normalized = NormalizationResult.model_validate(normalization_service.normalize(
            spec.rule_id,
            variant_raw,
            {"timezone": selected.context.timezone},
        ))
        variant_record = factory_service.build_input(
            variant_normalized,
            record_id=UUID(variant_metadata["record_id"]),
            tenant_id=variant_metadata["tenant_id"],
            received_timestamp=datetime.fromisoformat(variant_metadata["received_timestamp"]),
            raw_reference=variant_metadata["raw_reference"],
            parser_release=active_parser.version,
            normalization_release=active_normalization.version,
        )
        variant_response = client.post(f"{gateway}/v1/process", json={
            "raw": variant_raw,
            "context": {"timezone": selected.context.timezone},
            "target": "event",
            "authoring": "never",
            "persist": "none",
            **variant_metadata,
        })
        assert variant_response.status_code == 200, variant_response.text
        variant = variant_response.json()
        assert variant["authoring"]["stages"] == []
        assert variant["result"]["releases"]["factory_content_hash"] == active_factory.content_hash
        variant_coverage = assert_normalized_coverage(
            variant["result"],
            variant_record.observation,
            observer_value="192.0.2.1",
            actor_value="operator",
            participant_ip="192.0.2.20",
        )
        for item in variant["result"]["lineage"]:
            field = item["field"].casefold()
            if "severity" in field:
                assert item["value"] != "6", ("Stale severity constant from the first record", item)
            if "version" in field:
                assert item["value"] != "1.0", ("Stale device-version constant from the first record", item)

        before_restart_response = client.post(
            f"{gateway}/v1/process",
            json={**request_payload, "authoring": "never"},
        )
        assert before_restart_response.status_code == 200, before_restart_response.text
        before_restart = before_restart_response.json()
        assert before_restart["authoring"]["stages"] == []
        assert_factory_result(before_restart, active_factory)

        normalized = NormalizationResult.model_validate(normalization_service.normalize(
            spec.rule_id,
            selected.raw,
            {"timezone": selected.context.timezone},
        ))
        observer_lineage = next(
            item
            for item in before_restart["result"]["lineage"]
            if item["field"].startswith("origin_v1.")
            and item["source_value"] == selected.expected_values["event_source"]
            and item.get("normalized_field")
        )
        observer_field = observer_lineage["normalized_field"]
        negative = normalized.model_copy(update={
            "normalized": {name: value for name, value in normalized.normalized.items() if name != observer_field},
            "lineage": [item for item in normalized.lineage if item.field != observer_field],
        })
        negative_response = client.post(
            f"{taxonomy}/v1/map",
            json=research_payload(
                negative,
                parser_release=active_parser.version,
                normalization_release=active_normalization.version,
            ),
        )
        assert negative_response.status_code == 200, negative_response.text
        negative_body = negative_response.json()
        assert negative_body["ok"] is True, negative_body
        assert all(item["name"] != "origin_v1" for item in negative_body["result"]["applied_modules"])

        traces = client.get(f"{taxonomy}/v1/traces", params={"runtime_run_id": runtime_run_id, "limit": 100})
        assert traces.status_code == 200, traces.text
        assert traces.json()["total"] >= 1

    compose(environment, "restart")
    compose(environment, "up", "-d", "--wait")
    assert read_run_logs(environment, runtime_run_id)["matched_events"] >= observability["matched_events"]
    postgres_port = published_port(environment, "postgres", 5432)
    gateway_port = published_port(environment, "gateway", 8880)
    normalization_port = published_port(environment, "normalization", 8801)
    taxonomy_port = published_port(environment, "taxonomy", 8802)
    database_url = (
        "postgresql+psycopg://log_runtime:log-runtime-local-only@"
        f"127.0.0.1:{postgres_port}/log_runtime_factory"
    )
    gateway = f"http://127.0.0.1:{gateway_port}"
    normalization = f"http://127.0.0.1:{normalization_port}"
    taxonomy = f"http://127.0.0.1:{taxonomy_port}"
    with httpx.Client(timeout=3600) as client:
        restarted_response = client.post(
            f"{gateway}/v1/process",
            json={**request_payload, "authoring": "never"},
        )
        assert restarted_response.status_code == 200, restarted_response.text
        restarted = restarted_response.json()
        assert restarted["authoring"]["stages"] == []
        assert restarted["result"] == before_restart["result"]

        event_query = {
            "tenant_id": RECORD_METADATA["tenant_id"],
            "received_start": "2026-12-18T00:00:00Z",
            "received_before": "2026-12-19T00:00:00Z",
            "materialize": "auto",
            "limit": 10,
            "offset": 0,
        }
        complete_response = client.post(f"{gateway}/v1/factory/events/search", json=event_query)
        assert complete_response.status_code == 200, complete_response.text
        complete = complete_response.json()
        assert complete["ok"] is True and len(complete["events"]) == 1
        assert complete["events"][0] == restarted["result"]

        feedback = client.get(f"{taxonomy}/v1/feedback", params={"status": "open"})
        assert feedback.status_code == 200, feedback.text
        open_feedback = feedback.json()["total"]
        assert open_feedback == 0, feedback.json()
        normalization_feedback = client.get(f"{normalization}/v1/feedback", params={"status": "open"})
        assert normalization_feedback.status_code == 200, normalization_feedback.text
        normalization_open_feedback = normalization_feedback.json()["total"]
        assert normalization_open_feedback == 0, normalization_feedback.json()

    target = create_engine(database_url)
    with target.connect() as connection:
        cases = connection.execute(text("SELECT COUNT(*) FROM taxonomy_cases")).scalar_one()
        research = connection.execute(text("SELECT COUNT(*) FROM taxonomy_research")).scalar_one()
        releases = connection.execute(text("SELECT COUNT(*) FROM taxonomy_factory_releases")).scalar_one()
        semantic_requirements = connection.execute(text("SELECT COUNT(*) FROM taxonomy_semantic_requirements")).scalar_one()
        normalization_cases = connection.execute(text("SELECT COUNT(*) FROM normalization_cases")).scalar_one()
        normalization_research = connection.execute(text("SELECT COUNT(*) FROM normalization_research")).scalar_one()
        normalization_case_payloads = connection.execute(text("SELECT payload FROM normalization_cases")).scalars().all()
    target.dispose()
    assert cases >= 1 and research >= 1 and releases >= 1, {
        "taxonomy_cases": cases,
        "taxonomy_research": research,
        "factory_releases": releases,
    }
    assert normalization_cases >= 1 and normalization_research >= 1, {
        "normalization_cases": normalization_cases,
        "normalization_research": normalization_research,
    }
    unused_reason_sets = [
        (payload.get("form") or {}).get("unused_capture_reasons") or {}
        for payload in normalization_case_payloads
    ]
    assert all(
        any(str(reasons.get(name, "")).strip() for reasons in unused_reason_sets)
        for name in normalized.unused_captures
    ), {"unused_captures": sorted(normalized.unused_captures), "reason_sets": unused_reason_sets}

    return {
        "ok": True,
        "evidence": "factory_live_llm_research_confirmed",
        "compose_project": PROJECT,
        "observability": observability,
        "normalization_release": active_normalization.version,
        "normalization_capture_coverage": {
            "captures": len(normalized.captures),
            "used": len(used_capture_names),
            "unused": len(normalized.unused_captures),
            "unused_names": sorted(normalized.unused_captures),
            "unused_values": normalized.unused_captures,
            "unused_reasons_complete": True,
        },
        "factory_release": active_factory.version,
        "factory_content_hash": active_factory.content_hash,
        "modules": [item.name for item in active_factory.modules],
        "applied_modules": [item["name"] for item in restarted["result"]["applied_modules"]],
        "normalized_coverage": normalized_coverage,
        "compatible_variant": {
            "severity": "7",
            "device_version": "2.0",
            "normalized_coverage": variant_coverage,
            "no_stale_constants": True,
        },
        "final_event": restarted["result"],
        "extension_research_required": extension is not None,
        "negative_applicability": True,
        "complete_event_after_restart": True,
        "cases": cases,
        "research": research,
        "semantic_requirements": semantic_requirements,
        "normalization_cases": normalization_cases,
        "normalization_research": normalization_research,
        "open_feedback": open_feedback,
        "normalization_open_feedback": normalization_open_feedback,
    }


def main() -> None:
    environment = dict(os.environ)
    environment.update({
        "PARSER_TARGET_MODE": "native",
        "NORMALIZATION_MODE": "native",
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
        "VICTORIALOGS_PUBLISH_PORT": "0",
        "RUNTIME_DATABASE_URL": "",
        "RUNTIME_API_BEARER_TOKEN": "",
        "RUNTIME_UPSTREAM_BEARER_TOKEN": "",
    })
    try:
        compose(environment, "up", "-d", "--wait", "--build")
        logs_port = published_port(environment, "victorialogs", 9428)
        launch = {
            "compose_project": PROJECT,
            "observability": {"ui_url": f"http://127.0.0.1:{logs_port}/select/vmui/"},
        }
        PARTIAL_REPORT.parent.mkdir(parents=True, exist_ok=True)
        PARTIAL_REPORT.write_text(json.dumps(launch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(launch, ensure_ascii=False), flush=True)
        report = seed_and_verify(environment)
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        PARTIAL_REPORT.unlink(missing_ok=True)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except Exception as error:
        if isinstance(error, subprocess.CalledProcessError):
            print(error.stdout)
            print(error.stderr)
        try:
            logs = compose(environment, "logs", "--no-color", "--timestamps")
            FAILURE_LOG.parent.mkdir(parents=True, exist_ok=True)
            FAILURE_LOG.write_text(logs.stdout + logs.stderr, encoding="utf-8")
            print(f"Docker logs preserved in {FAILURE_LOG}")
        except Exception as log_error:
            print(f"Could not preserve Docker logs: {type(log_error).__name__}")
        if PARTIAL_REPORT.exists():
            print(f"Partial report preserved in {PARTIAL_REPORT}")
        raise
    finally:
        compose(environment, "down", "--remove-orphans")


if __name__ == "__main__":
    main()
