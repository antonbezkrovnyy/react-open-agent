"""Full Cisco Native Factory authoring and deterministic replay acceptance.

Requires an upstream parser_test-style database published by acceptance_empty_db_replay.py.
Every parser gets one real Factory research when its mapping is absent, then every one of the
1752 replay rows is executed twice through the active Factory release. No MP models or events.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import create_engine

from fastapi.testclient import TestClient
from normalization_agent.config import ApiSettings as NormalizationApiSettings
from normalization_agent.domain.models.registry import NormalizationResult
from normalization_agent.entrypoints.api import create_app as create_normalization_app
from normalization_agent.services.runtime import RuntimeNormalization
from parser_agent.entrypoints.api import create_app as create_parser_app
from parser_agent.config import Settings as ParserSettings
from taxonomy_agent.config import ApiSettings as TaxonomyApiSettings
from taxonomy_agent.domain.models.factory import FactoryInput
from taxonomy_agent.engine.mapping import same_value
from taxonomy_agent.entrypoints.api import create_app as create_taxonomy_app
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_persistence import FactoryPersistenceService
from taxonomy_agent.services.research import list_feedback

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
EXPECTED_ROWS = 1752
MAX_FAILURES = 20
RECEIVED = datetime(2026, 12, 18, 12, 35, tzinfo=timezone.utc)
TENANT = "native-cisco-acceptance"


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def create_factory_database() -> str:
    run_id = uuid4().hex
    database = f"native_cisco_acceptance_{run_id}"
    url = f"postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/{database}"
    admin = create_engine(url.rsplit("/", 1)[0] + "/postgres", isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        admin.dispose()
    return url


def load_rows(path: Path, expected_parser_ids: list[str]) -> list[NormalizationResult]:
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        payload = json.loads(line)
        lineage = payload.get("lineage") or []
        normalized = payload.get("normalized")
        unused = payload.get("unused_captures")
        if payload.get("line") != line_number or payload.get("status") != "covered":
            raise ValueError(f"Invalid replay envelope at line {line_number}")
        if payload.get("errors") or payload.get("problems"):
            raise ValueError(f"Normalization failure at line {line_number}")
        if not isinstance(normalized, dict) or not normalized or not lineage or not isinstance(unused, dict):
            raise ValueError(f"Incomplete normalized replay at line {line_number}")
        for provenance in lineage:
            field = provenance["field"]
            if field not in normalized or not same_value(provenance["value"], normalized[field]):
                raise ValueError(f"Lineage value mismatch at line {line_number}: {field}")
        rows.append(NormalizationResult(
            ok=True,
            parser_id=payload["parser_id"],
            raw=payload["raw"],
            context=lineage[0]["context"],
            captures={},
            normalized=normalized,
            lineage=lineage,
            unused_captures=unused,
            errors=[],
            parser_trace=[],
        ))
    if len(rows) != EXPECTED_ROWS:
        raise ValueError(f"Expected {EXPECTED_ROWS} replay rows, got {len(rows)}")
    if {row.parser_id for row in rows} != set(expected_parser_ids):
        raise ValueError("Replay parser coverage differs from the expected 11 parser IDs")
    if any(not row.ok or not row.normalized or not row.lineage for row in rows):
        raise ValueError("Every replay row must be successful, normalized and lineage-complete")
    return rows


def record_for(factory: RuntimeNativeTaxonomy, row: NormalizationResult, line: int) -> FactoryInput:
    parser_release = factory.normalization_service.parser_snapshot.version
    normalization_release = factory.normalization_service.snapshot.version
    return factory.build_input(
        row,
        record_id=uuid5(NAMESPACE_URL, f"native-cisco-acceptance:{line}"),
        tenant_id=TENANT,
        received_timestamp=RECEIVED,
        raw_reference=f"synthetic://native-cisco/{line}",
        parser_release=parser_release,
        normalization_release=normalization_release,
    )


def research_payload_for(row: NormalizationResult, factory: RuntimeNativeTaxonomy, line: int) -> dict:
    current = active_row(factory, row)
    record = record_for(factory, current, line)
    return {
        "normalization": current.model_dump(mode="json"),
        "record_id": str(record.record_id),
        "tenant_id": record.tenant_id,
        "received_timestamp": record.received_timestamp.isoformat(),
        "raw_reference": record.raw_reference,
        "parser_release": record.observation.parser.parser_release,
        "normalization_release": record.observation.parser.normalization_release,
    }


def active_row(factory: RuntimeNativeTaxonomy, row: NormalizationResult) -> NormalizationResult:
    return NormalizationResult.model_validate(factory.normalization_service.normalize(
        row.parser_id,
        row.raw,
        row.context.model_dump(mode="json"),
    ))


def semantic_issues(record: FactoryInput, execution) -> list[str]:
    issues = list(execution.errors)
    result = execution.result
    if not result.core.event_type:
        issues.append("empty_event_type")
    if "origin_v1" not in (result.core.event_modules or []):
        issues.append("origin_module_missing")
    output_values = {
        **{f"core.{name}": getattr(result.core, name) for name in type(result.core).model_fields},
        **{
            f"{module.name}.{name}": value
            for module in result.applied_modules
            for name, value in module.values.items()
        },
    }
    for lineage in result.lineage:
        if lineage.field not in output_values:
            issues.append(f"lineage_output_missing:{lineage.field}")
        elif not same_value(lineage.value, output_values[lineage.field]):
            issues.append(f"lineage_output_mismatch:{lineage.field}")
    distinct_values = []
    for observed in record.observation.normalized:
        if not any(
            type(observed.value) is type(other.value) and same_value(observed.value, other.value)
            for other in distinct_values
        ):
            distinct_values.append(observed)
    for observed in distinct_values:
        if not any(
            lineage.normalized_field == observed.name and same_value(lineage.source_value, observed.value)
            for lineage in result.lineage
        ):
            issues.append(f"uncovered_normalized_value:{observed.name}")
    return issues


def replay_rows(factory: RuntimeNativeTaxonomy, rows: list[NormalizationResult], offset: int) -> dict:
    started = time.perf_counter()
    accepted = 0
    deterministic = 0
    failures = []
    counts = Counter()
    for index, row in enumerate(rows, offset):
        current = active_row(factory, row)
        counts[row.parser_id] += 1
        if not current.ok or current.errors:
            failures.append({"line": index, "parser_id": row.parser_id, "issues": current.errors or ["normalization_failed"]})
            continue
        record = record_for(factory, current, index)
        first = factory.map(record)
        second = factory.map(record)
        issues = semantic_issues(record, first)
        same = first.model_dump(mode="json") == second.model_dump(mode="json")
        if not same:
            issues.append("nondeterministic_second_pass")
        if issues:
            failures.append({"line": index, "parser_id": row.parser_id, "issues": issues})
        else:
            accepted += 1
        deterministic += int(same)
    return {
        "ok": not failures,
        "accepted": accepted,
        "deterministic_second_pass": deterministic,
        "parser_counts": dict(sorted(counts.items())),
        "failures": failures[:MAX_FAILURES],
        "failures_truncated": max(0, len(failures) - MAX_FAILURES),
        "duration_seconds": round(time.perf_counter() - started, 3),
    }


def persist_rows(
    persistence: FactoryPersistenceService,
    factory: RuntimeNativeTaxonomy,
    rows: list[NormalizationResult],
    offset: int,
) -> dict:
    started = time.perf_counter()
    accepted = 0
    retry_verified = False
    failures = []
    for index, row in enumerate(rows, offset):
        current = active_row(factory, row)
        if not current.ok or current.errors:
            failures.append({"line": index, "parser_id": row.parser_id, "issues": current.errors or ["normalization_failed"]})
            break
        record = record_for(factory, current, index)
        execution = factory.map(record)
        issues = list(execution.errors)
        persisted = None
        if not issues:
            persisted = persistence.persist_normalized(
                current,
                record_id=record.record_id,
                tenant_id=record.tenant_id,
                received_timestamp=record.received_timestamp,
                raw_reference=record.raw_reference,
                parser_release=record.observation.parser.parser_release,
                normalization_release=record.observation.parser.normalization_release,
                expected=execution.result,
            )
            issues.extend(persisted.errors)
        if persisted is not None and persisted.ok:
            try:
                archived = persistence.read_archive(persisted.content_hash)
                core_rows = persistence.read_core(record.tenant_id, record.record_id)
            except Exception as error:
                issues.append(f"persistence_readback_failed:{type(error).__name__}")
            else:
                if archived.content_hash != persisted.content_hash:
                    issues.append("archive_content_hash_mismatch")
                if archived.input.model_dump(mode="json") != record.model_dump(mode="json"):
                    issues.append("archive_input_mismatch")
                if archived.normalization.model_dump(mode="json") != current.model_dump(mode="json"):
                    issues.append("archive_normalization_mismatch")
                if archived.expected.model_dump(mode="json") != execution.result.model_dump(mode="json"):
                    issues.append("archive_event_mismatch")
                if len(core_rows) != 1 or core_rows[0].model_dump(mode="json") != execution.result.core.model_dump(mode="json"):
                    issues.append("core_readback_mismatch")
        if not issues and index == offset:
            retry = persistence.persist_normalized(
                current,
                record_id=record.record_id,
                tenant_id=record.tenant_id,
                received_timestamp=record.received_timestamp,
                raw_reference=record.raw_reference,
                parser_release=record.observation.parser.parser_release,
                normalization_release=record.observation.parser.normalization_release,
                expected=execution.result,
            )
            if not retry.ok or not retry.deduplicated:
                issues.extend(retry.errors or ["persistence_retry_not_deduplicated"])
            else:
                retry_verified = True
        if issues:
            failures.append({"line": index, "parser_id": row.parser_id, "issues": issues})
            break
        accepted += 1
    return {
        "ok": not failures and accepted == len(rows) and retry_verified,
        "accepted": accepted,
        "retry_verified": retry_verified,
        "failures": failures,
        "duration_seconds": round(time.perf_counter() - started, 3),
    }


def metric_stages(value, path: str = "result") -> list[dict]:
    stages = []
    if isinstance(value, dict):
        for key, item in value.items():
            item_path = f"{path}.{key}"
            if key == "model_metrics" and isinstance(item, dict):
                stages.append({"path": path, **item})
            else:
                stages.extend(metric_stages(item, item_path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            stages.extend(metric_stages(item, f"{path}[{index}]"))
    return stages


def metrics(results: list[dict]) -> dict:
    if results and all(isinstance(result.get("model_metrics"), dict) for result in results):
        direct = [result["model_metrics"] for result in results]
        tokens = {
            key: sum(item.get(key, 0) for item in direct)
            for key in ("input_tokens", "output_tokens", "total_tokens")
        }
        statuses = [item.get("token_usage_status", "unavailable") for item in direct]
        return {
            "model_calls": sum(item.get("model_calls", 0) for item in direct),
            **tokens,
            "token_usage_status": (
                "available" if "available" in statuses else "partial" if "partial" in statuses else "unavailable"
            ),
            "aggregation_status": "direct_results",
        }
    stages = [stage for result in results for stage in metric_stages(result)]
    return {
        "model_calls": "unavailable",
        "input_tokens": "unavailable",
        "output_tokens": "unavailable",
        "total_tokens": "unavailable",
        "token_usage_status": "unavailable",
        "aggregation_status": "per_stage_only_nested_envelopes",
        "stages": stages,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-database-url", required=True)
    parser.add_argument("--replay-jsonl", type=Path, required=True)
    parser.add_argument("--factory-database-url")
    parser.add_argument("--run-name", default=f"native-cisco-{uuid4().hex}")
    parser.add_argument("--replay-only", action="store_true")
    parser.add_argument("--persist", action="store_true", help="Persist and independently read back every replayed event")
    parser.add_argument("--force-parser", action="append", default=[], help="Research this parser again after a reviewed defect")
    parser.add_argument("--resume-requirement", help="Resume one durable Taxonomy requirement at its exact current revision")
    args = parser.parse_args()

    os.environ["PARSER_DATABASE_URL"] = args.upstream_database_url
    os.environ["NORMALIZATION_DATABASE_URL"] = args.upstream_database_url
    factory_url = args.factory_database_url or create_factory_database()
    os.environ["TAXONOMY_DATABASE_URL"] = factory_url
    output = ROOT / "tmp" / args.run_name
    output.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    research_results = []
    normalization_client = None
    parser_client = None
    taxonomy_client = None
    try:
        fixture = json.loads((ROOT / "tests" / "fixtures" / "cisco_observations.json").read_text(encoding="utf-8"))
        expected = fixture["expected_parser_ids"]
        rows = load_rows(args.replay_jsonl, expected)
        normalization = RuntimeNormalization()
        if normalization.parser_snapshot.version != 1 or normalization.snapshot.version < 1:
            raise ValueError("Native acceptance expects published upstream parser/normalization releases")
        factory = RuntimeNativeTaxonomy(normalization)
        os.environ["PARSER_TARGET_MODE"] = "native"
        parser_client = TestClient(create_parser_app(ParserSettings.from_env(), worker_enabled=False))

        def normalization_create(payload: dict) -> dict:
            runtime_run_id = payload.get("runtime_run_id")
            return normalization_client.post(
                "/v1/requirements",
                json=payload,
                headers={"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id else None,
            ).json()

        def normalization_execute(requirement_id: str, expected_revision: int | None, runtime_run_id: str | None) -> dict:
            return normalization_client.post(
                f"/v1/requirements/{requirement_id}/execute",
                json={"expected_revision": expected_revision},
                headers={"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id else None,
            ).json()

        def normalization_maintenance(runtime_run_id: str | None) -> dict:
            return normalization_client.post(
                "/v1/maintenance/refresh-parser-pins",
                headers={"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id else None,
            ).json()

        def parser_create(payload: dict) -> dict:
            runtime_run_id = payload.get("runtime_run_id")
            return parser_client.post(
                "/v1/requirements",
                json=payload,
                headers={"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id else None,
            ).json()

        def parser_execute(requirement_id: str, expected_revision: int | None, runtime_run_id: str | None) -> dict:
            return parser_client.post(
                f"/v1/requirements/{requirement_id}/execute",
                json={"expected_revision": expected_revision},
                headers={"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id else None,
            ).json()

        normalization_client = TestClient(create_normalization_app(
            NormalizationApiSettings(trace_dir=str(output)),
            normalization_service=normalization,
            parser_requirement_create=parser_create,
            parser_requirement_execute=parser_execute,
        ))
        taxonomy_settings = TaxonomyApiSettings(
            mode="factory",
            trace_dir=str(output),
            factory_archive_dir=str(output / "archive"),
        )
        persistence = FactoryPersistenceService.from_settings(factory, taxonomy_settings) if args.persist else None
        taxonomy_client = TestClient(create_taxonomy_app(
            taxonomy_settings,
            taxonomy_service=factory,
            normalization_requirement_create=normalization_create,
            normalization_requirement_execute=normalization_execute,
            normalization_maintenance_runner=normalization_maintenance,
        ))

        def all_open_feedback() -> dict[str, list[dict]]:
            return {
                "taxonomy": list_feedback("open"),
                "normalization": normalization_client.get("/v1/feedback", params={"status": "open"}).json()["items"],
                "parser": parser_client.get("/v1/feedback", params={"status": "open"}).json()["items"],
            }

        by_parser = {parser_id: [row for row in rows if row.parser_id == parser_id] for parser_id in expected}
        if args.resume_requirement:
            stored = taxonomy_client.get(f"/v1/requirements/{args.resume_requirement}").json()["requirement"]
            resumed = taxonomy_client.post(
                f"/v1/requirements/{args.resume_requirement}/execute",
                json={"expected_revision": stored["revision"]},
                headers={"X-Runtime-Run-Id": stored["runtime_run_id"]},
            ).json()
            research_results.append(resumed)
            write_json(output / "resume.requirement.json", resumed)
            current = resumed.get("requirement") or {}
            if not resumed.get("ok") or current.get("status") != "succeeded":
                raise RuntimeError(f"requirement_resume_failed:{args.resume_requirement}:{resumed.get('error')}")
        ordered = [
            *[parser_id for parser_id in expected if parser_id in args.force_parser],
            *[parser_id for parser_id in expected if parser_id not in args.force_parser],
        ]
        parser_reports = {}
        for parser_id in ordered:
            active = factory.load_active()
            normalization_release = normalization.snapshot.version
            mapped = parser_id not in args.force_parser and active is not None and any(
                item.parser_id == parser_id and item.normalization_release == normalization_release
                for item in active.mappings
            )
            parser_rows = by_parser[parser_id]
            first_line = rows.index(parser_rows[0]) + 1
            result = None
            if not mapped:
                if args.replay_only:
                    raise ValueError(f"factory_mapping_not_found:{parser_id}")
                runtime_run_id = uuid4().hex
                result = taxonomy_client.post(
                    "/v1/research",
                    json=research_payload_for(parser_rows[0], factory, first_line),
                    headers={"X-Runtime-Run-Id": runtime_run_id},
                ).json()
                research_results.append(result)
                write_json(output / f"{parser_id}.research.json", result)
                if not result.get("ok"):
                    raise RuntimeError(f"{parser_id}: {result.get('error') or 'factory_research_failed'}")
            replay = replay_rows(factory, parser_rows, rows.index(parser_rows[0]) + 1)
            open_feedback = all_open_feedback()
            parser_reports[parser_id] = {
                "research_id": None if result is None else result.get("research_id"),
                "reused_existing_mapping": mapped,
                "replay": replay,
                "open_feedback": open_feedback,
            }
            write_json(output / f"{parser_id}.summary.json", parser_reports[parser_id])
            if not replay["ok"] or any(open_feedback.values()):
                raise RuntimeError(f"{parser_id}: replay or feedback gate failed: {parser_reports[parser_id]}")

        complete_replay = replay_rows(factory, rows, 1)
        feedback = all_open_feedback()
        persistence_report = (
            persist_rows(persistence, factory, rows, 1)
            if persistence is not None
            else {"status": "not_requested"}
        )
        accepted = (
            complete_replay["ok"]
            and not any(feedback.values())
            and (persistence is None or persistence_report["ok"])
        )
        report = {
            "ok": accepted,
            "status": "accepted" if accepted else "failed",
            "mode": "native_factory_full_cisco",
            "parser_ids": expected,
            "rows": len(rows),
            "accepted": complete_replay["accepted"],
            "deterministic_second_pass": complete_replay["deterministic_second_pass"],
            "open_feedback": feedback,
            "factory_database_url": factory_url,
            "active": factory.status(),
            "parsers": parser_reports,
            "replay": complete_replay,
            "persistence": persistence_report,
            "model_metrics": metrics(research_results),
            "duration_seconds": round(time.perf_counter() - started, 3),
        }
        write_json(output / "manifest.json", report)
        print(json.dumps({key: value for key, value in report.items() if key != "parsers"}, ensure_ascii=False, indent=2))
        if not report["ok"]:
            raise RuntimeError("Native Cisco acceptance failed; see manifest")
    except Exception as error:
        failure = {
            "ok": False,
            "status": "failed",
            "error": {"type": type(error).__name__, "message": str(error)},
            "factory_database_url": factory_url,
            "model_metrics": metrics(research_results),
            "duration_seconds": round(time.perf_counter() - started, 3),
        }
        write_json(output / "failure.json", failure)
        raise
    finally:
        if normalization_client is not None:
            normalization_client.close()
        if parser_client is not None:
            parser_client.close()
        if taxonomy_client is not None:
            taxonomy_client.close()


if __name__ == "__main__":
    main()
