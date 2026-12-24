"""Exploratory second-family run; records behavior without semantic reuse assertions."""

import base64
import gzip
import json
import os
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

from smoke_factory_docker import RECORD_METADATA, seed_parser
from smoke_factory_research_docker import RUN_ID, compose, published_port


ROOT = Path(__file__).resolve().parents[3]
# D7: unique per-run reports; volumes are preserved (no down -v).
REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / f"factory_second_family_exploration-{RUN_ID}.json"
TRACE_REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / f"factory_second_family_taxonomy-{RUN_ID}.trace.jsonl"


def dump_taxonomy_traces(database_url: str) -> None:
    target = create_engine(database_url)
    with target.connect() as connection:
        rows = connection.execute(text("SELECT content FROM taxonomy_traces ORDER BY created_at")).scalars().all()
    target.dispose()
    TRACE_REPORT.parent.mkdir(parents=True, exist_ok=True)
    TRACE_REPORT.write_text("".join(
        gzip.decompress(base64.b64decode(content)).decode("utf-8")
        for content in rows
    ), encoding="utf-8")


def seed_cisco():
    from normalization_agent.domain.models.registry import (
        EvidenceCase,
        FieldDefinition,
        NormalizationDefinition,
    )
    from normalization_agent.services.publication import publish_draft
    from normalization_agent.storage.drafts import save_draft as save_normalization_draft
    from normalization_agent.storage.releases import load_active as load_active_normalization
    from parser_agent.domain.models.contracts import parser_output_contract
    from parser_agent.domain.models.registry import Composite, FieldSpec, Literal, ParserDefinition, make_layer
    from parser_agent.engine import build_snapshot
    from parser_agent.services.runtime import runtime as parser_runtime

    data = json.loads((ROOT / "src" / "taxonomy_agent" / "tests" / "fixtures" / "cisco_first_hit.json").read_text(
        encoding="utf-8",
    ))
    active_parser = parser_runtime.load_active()
    active_normalization = load_active_normalization()
    raw = data["raw"]
    parser_id = data["parser_id"]
    parser = ParserDefinition(
        parser_id=parser_id,
        family="cisco.106100",
        layers=[make_layer(id="root", composite="CISCO_FIRST_HIT")],
        required_fields=["message"],
        record_schema=[FieldSpec(name="message", source="$.message", description="Complete proven Cisco event")],
        evidence=[{"raw": raw, "expected": {"message": raw}}],
        negative_evidence=["not a cisco event"],
        description="Parser for semantic variant cisco.106100.first_hit.asa_host",
    )
    parser_candidate = build_snapshot(
        literals=[
            *active_parser.literals,
            Literal(
                name="CISCO_RAW",
                values=[raw],
                negative_examples=["not a cisco event"],
                description="Current Cisco first-hit fixture",
            ),
        ],
        composites=[
            *active_parser.composites,
            Composite(
                name="CISCO_FIRST_HIT",
                pattern="%{CISCO_RAW:message}",
                positive_examples=[raw],
                negative_examples=["not a cisco event"],
                description="Complete current Cisco fixture",
            ),
        ],
        parsers=[*active_parser.parsers, parser],
        family_descriptions={
            **active_parser.family_descriptions,
            "cisco.106100": "Cisco ASA 106100 first-hit fixture",
        },
        enrich=False,
    ).model_copy(update={"version": 0})
    parser_saved = parser_runtime.save_draft(parser_candidate)
    parser_published = parser_runtime.publish_draft(parser_saved["draft_id"])
    assert parser_published["ok"], parser_published
    active_parser = parser_runtime.load_active()
    actual_parser = next(item for item in active_parser.parsers if item.parser_id == parser_id)
    normalized = {f"cisco_{name}": value for name, value in data["normalized"].items()}
    fields = [
        FieldDefinition.model_validate({
            **item,
            "name": f"cisco_{item['name']}",
            "aliases": [],
        })
        for item in data["field_metadata"]
    ]
    profile = NormalizationDefinition(
        parser_id=parser_id,
        parser_release=active_parser.version,
        parser_schema_version=parser_output_contract(actual_parser, active_parser.version).schema_version,
        rules=[
            {
                "name": f"{name}_fixture",
                "field": name,
                "source": f"const:{json.dumps(value, ensure_ascii=False, separators=(',', ':'))}",
            }
            for name, value in sorted(normalized.items())
        ],
        required_fields=sorted(normalized),
        allowed_fields=sorted(normalized),
        evidence=[EvidenceCase(raw=raw, expected=normalized)],
        negative_evidence=["not a cisco event"],
    )
    normalization_candidate = active_normalization.model_copy(update={
        "version": 0,
        "normalization_fields": [*active_normalization.normalization_fields, *fields],
        "normalization_profiles": [*active_normalization.normalization_profiles, profile],
    }).identified()
    normalization_saved = save_normalization_draft(
        normalization_candidate,
        parser_release=active_parser.version,
    )
    normalization_published = publish_draft(
        normalization_saved["draft_id"],
        parser_snapshot=active_parser,
    )
    assert normalization_published["ok"], normalization_published
    return data, active_parser, load_active_normalization()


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
        "RUNTIME_DATABASE_URL": "",
        "RUNTIME_API_BEARER_TOKEN": "",
        "RUNTIME_UPSTREAM_BEARER_TOKEN": "",
    })
    report = {"ok": False, "exploration": True}
    database_url = ""
    try:
        compose(environment, "up", "-d", "--wait", "--build")
        postgres_port = published_port(environment, "postgres", 5432)
        gateway_port = published_port(environment, "gateway", 8880)
        published_port(environment, "taxonomy", 8802)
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
        gateway = f"http://127.0.0.1:{gateway_port}"
        with httpx.Client(timeout=3600) as client:
            initial_response = client.post(f"{gateway}/v1/process", json={
                "raw": selected.raw,
                "context": {"timezone": selected.context.timezone},
                "target": "event",
                "authoring": "auto",
                "persist": "none",
                **RECORD_METADATA,
            })
            report["initial_response"] = {
                "status_code": initial_response.status_code,
                "body": initial_response.json(),
            }
            REPORT.parent.mkdir(parents=True, exist_ok=True)
            REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            assert initial_response.status_code == 200, initial_response.text
            active_normalization = load_active_normalization()
            initial_factory = RuntimeNativeTaxonomy(RuntimeNormalization(active_parser, active_normalization)).load_active()
            assert initial_factory is not None
            report["initial_factory"] = initial_factory.model_dump(mode="json")

            data, second_parser, second_normalization = seed_cisco()
            second_metadata = {
                **RECORD_METADATA,
                "record_id": "123e4567-e89b-12d3-a456-426655440002",
                "received_timestamp": "2023-02-12T13:00:31+03:00",
                "raw_reference": "synthetic://cisco.106100.first_hit.asa_host/primary",
            }
            second_response = client.post(f"{gateway}/v1/process", json={
                "raw": data["raw"],
                "context": {},
                "target": "event",
                "authoring": "auto",
                "persist": "none",
                **second_metadata,
            })
            report["second_response"] = {
                "status_code": second_response.status_code,
                "body": second_response.json(),
            }
            REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            assert second_response.status_code == 200, second_response.text
            second_factory = RuntimeNativeTaxonomy(RuntimeNormalization(second_parser, second_normalization)).load_active()
            assert second_factory is not None
            report["second_factory"] = second_factory.model_dump(mode="json")
            report["second_normalized"] = RuntimeNormalization(second_parser, second_normalization).normalize(
                data["parser_id"],
                data["raw"],
                {},
            )
            report["ok"] = True
            REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({
                "ok": True,
                "report": str(REPORT),
                "initial_factory_release": initial_factory.version,
                "second_factory_release": second_factory.version,
            }, ensure_ascii=False, indent=2))
    except Exception:
        if database_url:
            dump_taxonomy_traces(database_url)
        raise
    finally:
        compose(environment, "down", "--remove-orphans")


if __name__ == "__main__":
    main()
