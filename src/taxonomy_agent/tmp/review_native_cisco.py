"""Persist a full semantic review of the accepted Native Cisco active releases."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import time

from acceptance_native_cisco import active_row, load_rows, record_for, semantic_issues
from parser_agent.services.runtime import RuntimeParser
from taxonomy_agent.engine.factory import validate_factory_snapshot
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.research import list_feedback
from normalization_agent.storage.feedback import list_feedback as normalization_feedback


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-database-url", required=True)
    parser.add_argument("--factory-database-url", required=True)
    parser.add_argument("--replay-jsonl", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.environ["PARSER_DATABASE_URL"] = args.upstream_database_url
    os.environ["NORMALIZATION_DATABASE_URL"] = args.upstream_database_url
    os.environ["TAXONOMY_DATABASE_URL"] = args.factory_database_url
    started = time.perf_counter()
    fixture = json.loads((Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "cisco_observations.json").read_text(encoding="utf-8"))
    expected = fixture["expected_parser_ids"]
    rows = load_rows(args.replay_jsonl, expected)
    factory = RuntimeNativeTaxonomy()
    active = factory.load_active()
    assert active is not None
    snapshot_errors = validate_factory_snapshot(active)
    errors = list(snapshot_errors)
    counts = Counter()
    captures_total = 0
    normalized_total = 0
    lineage_total = 0
    normalized = defaultdict(lambda: defaultdict(lambda: {"types": set(), "allowed_values": set(), "values": set()}))
    outputs = defaultdict(lambda: defaultdict(lambda: {"types": set(), "values": set(), "sources": set()}))
    event_types = set()
    event_modules = set()

    for index, row in enumerate(rows, 1):
        current = active_row(factory, row)
        record = record_for(factory, current, index)
        execution = factory.map(record)
        issues = semantic_issues(record, execution)
        if issues:
            errors.append({"line": index, "parser_id": row.parser_id, "issues": issues})
        counts[row.parser_id] += 1
        result = execution.result
        event_types.update(result.core.event_type)
        event_modules.update(result.core.event_modules or [])
        observed = {item.name: item for item in record.observation.normalized}
        normalized_total += len(observed)
        lineage_total += len(result.lineage)
        for item in record.observation.normalized:
            bucket = normalized[row.parser_id][item.name]
            bucket["types"].add(item.type)
            bucket["allowed_values"].add(canonical(item.allowed_values))
            bucket["values"].add(canonical(item.value))
            if item.allowed_values is not None and canonical(item.value) not in {
                canonical(value) for value in item.allowed_values
            }:
                errors.append({"line": index, "field": item.name, "error": "closed_domain_violation"})
        output_values = {
            **{f"core.{name}": getattr(result.core, name) for name in type(result.core).model_fields},
            **{
                f"{module.name}.{name}": value
                for module in result.applied_modules
                for name, value in module.values.items()
            },
        }
        for field, value in output_values.items():
            bucket = outputs[row.parser_id][field]
            bucket["types"].add(type(value).__name__)
            bucket["values"].add(canonical(value))
        for lineage in result.lineage:
            bucket = outputs[row.parser_id][lineage.field]
            if lineage.normalized_field is not None:
                bucket["sources"].add(lineage.normalized_field)
            if lineage.field not in output_values:
                errors.append({"line": index, "field": lineage.field, "error": "lineage_output_missing"})
        used = {}
        for provenance in current.lineage:
            for pointer, value in provenance.source_values.items():
                if pointer.startswith("$."):
                    used[pointer[2:]] = value
        captures_total += len(current.captures)
        for name, value in current.captures.items():
            if name not in used and name not in current.unused_captures:
                errors.append({"line": index, "capture": name, "error": "capture_unaccounted"})
            if name in used and (type(used[name]) is not type(value) or used[name] != value):
                errors.append({"line": index, "capture": name, "error": "source_capture_value_mismatch"})
        for name, value in current.unused_captures.items():
            if name not in current.captures or current.captures[name] != value:
                errors.append({"line": index, "capture": name, "error": "unused_capture_value_mismatch"})
        if set(observed) != set(current.normalized):
            errors.append({"line": index, "error": "observation_normalized_mismatch"})

    open_feedback = {
        "taxonomy": list_feedback("open"),
        "normalization": normalization_feedback("open"),
        "parser": RuntimeParser().list_feedback("open"),
    }
    if any(open_feedback.values()):
        errors.append({"error": "open_feedback", "items": open_feedback})
    report = {
        "ok": not errors,
        "mode": "native_factory_full_cisco_semantic_review",
        "factory_release": active.version,
        "factory_content_hash": active.content_hash,
        "normalization_release": factory.normalization_service.snapshot.version,
        "normalization_content_hash": factory.normalization_service.snapshot.content_hash(),
        "parser_release": factory.normalization_service.parser_snapshot.version,
        "parser_content_hash": factory.normalization_service.parser_snapshot.content_hash(),
        "rows": len(rows),
        "parser_counts": dict(sorted(counts.items())),
        "captures_total": captures_total,
        "normalized_values_total": normalized_total,
        "factory_lineage_total": lineage_total,
        "event_types": sorted(event_types),
        "event_modules": sorted(event_modules),
        "snapshot_errors": snapshot_errors,
        "open_feedback": open_feedback,
        "errors": errors[:100],
        "errors_total": len(errors),
        "normalized": {
            parser_id: {
                field: {
                    "types": sorted(bucket["types"]),
                    "allowed_values": sorted(bucket["allowed_values"]),
                    "distinct_count": len(bucket["values"]),
                    "distinct_values": sorted(bucket["values"]),
                }
                for field, bucket in sorted(fields.items())
            }
            for parser_id, fields in sorted(normalized.items())
        },
        "outputs": {
            parser_id: {
                field: {
                    "types": sorted(bucket["types"]),
                    "sources": sorted(bucket["sources"]),
                    "distinct_count": len(bucket["values"]),
                    "distinct_values": sorted(bucket["values"]),
                }
                for field, bucket in sorted(fields.items())
            }
            for parser_id, fields in sorted(outputs.items())
        },
        "duration_seconds": round(time.perf_counter() - started, 3),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key not in {"normalized", "outputs", "open_feedback"}}, ensure_ascii=False, indent=2))
    if not report["ok"]:
        raise RuntimeError(f"Semantic review failed; see {args.output}")


if __name__ == "__main__":
    main()
