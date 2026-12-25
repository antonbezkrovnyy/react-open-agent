"""Cisco taxonomy acceptance with metadata, offline replay, or one live smoke.
Run from src/taxonomy_agent:
    uv run python tmp/acceptance_cisco_mapping.py --metadata-only
    uv run python tmp/acceptance_cisco_mapping.py --replay-only
    uv run python tmp/acceptance_cisco_mapping.py --live
Only --live uses an LLM, embeddings, or a temporary isolated database.
"""
from __future__ import annotations
import argparse
from collections import Counter
from contextlib import contextmanager
import copy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any
from uuid import uuid4
from agent_core.trajectory import TrajectoryRecorder
from dotenv import load_dotenv
from sqlalchemy import create_engine
from normalization_agent.domain.models.registry import FieldDefinition, NormalizationContext, NormalizationResult
from normalization_agent.domain.models.registry import NormalizationSnapshot, Provenance
from normalization_agent.services.runtime import RuntimeNormalization
from parser_agent.domain.models.primitives import canonical_hash
from parser_agent.domain.models.registry import RegistrySnapshot
from taxonomy_agent.domain.models.mapping import MappingDefinition, TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mapping import apply_mapping, validate_mapping
from taxonomy_agent.engine.observation import build_observation
from taxonomy_agent.services.reference import load_taxonomy
from taxonomy_agent.services.runtime import RuntimeMpTaxonomy
ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp"
FIXTURE = ROOT / "tests" / "fixtures" / "cisco_observations.json"
REPLAY_JSONL = ROOT.parent / "normalization_agent" / "tmp" / "normalization-empty-db-cisco.replay.jsonl"
OUTPUT = TMP / "taxonomy-cisco-acceptance"
DEFINITIONS, TRACES = OUTPUT / "definitions", OUTPUT / "traces"
INITIAL_SUMMARY, REPLAY_SUMMARY = OUTPUT / "initial.summary.json", OUTPUT / "replay.summary.json"
REPLAY_OUTPUT, MANIFEST = OUTPUT / "replay.jsonl", OUTPUT / "manifest.json"
LIVE_PARSER = "cisco.106100.first_hit.asa_host"
REQUIRED_ROWS, MAX_FAILURES = 1752, 20
METRIC_KEYS = ("model_calls", "input_tokens", "output_tokens", "total_tokens")
SEVERITY_IMPORTANCE = {
    "emergency": "high", "alert": "high", "critical": "high", "error": "high",
    "warning": "medium", "notice": "low", "informational": "info", "debug": "info",
}
DENY_CATEGORY = {"category.generic": "Access", "category.high": "Authorization", "category.low": "Network"}
ACCOUNTING_CATEGORY = {
    "category.generic": "Accounting", "category.high": "Network Accounting", "category.low": "Firewall Rules Usage",
}
DEDICATED_SOURCE_TARGETS = {
    "source_interface": "interface", "tcp_flags": "tcp_flag", "acl_hit_count": "count.packets",
    "connection_event_type": "object.state", "observer_app_tag": "event_src.subsys",
    "initiator_octet_count": "count.bytes_out", "initiator_packet_count": "count.packets_out",
    "responder_octet_count": "count.bytes_in", "responder_packet_count": "count.packets_in",
}
FALLBACK_SOURCE_PREFIXES = {
    "destination_interface": "datafield", "acl_hit_kind": "datafield",
    "acl_hit_first_hex": "datafield", "acl_hit_last_hex": "datafield", "acl_hit_interval_seconds": "numfield",
}
PLACEHOLDER_VALUES = {"unknown", "risk unknown", "::"}
class AcceptanceError(RuntimeError):
    """An acceptance invariant was not satisfied."""
def require(condition: bool, message: object) -> None:
    if not condition:
        raise AcceptanceError(str(message))
def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), f"Expected a JSON object in {path}")
    return value
def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    temporary.replace(path)
def artifact(path: Path, lines: int | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"path": str(path), "sha256": sha256_file(path) if path.exists() else None}
    if lines is not None:
        result["lines"] = lines
    return result
@dataclass(frozen=True)
class ReplayRow:
    line: int
    result: NormalizationResult
@dataclass
class Bundle:
    fixture: dict[str, Any]
    parser_ids: list[str]
    fields: list[FieldDefinition]
    parsers: dict[str, dict[str, Any]]
    rows: list[ReplayRow]
    by_parser: dict[str, list[ReplayRow]]
    def observation(self, row: ReplayRow) -> TaxonomyObservation:
        parser = self.parsers[row.result.parser_id]
        built = build_observation(
            row.result, parser_description=parser["description"], family=parser["family"],
            parser_release=parser["parser_release"], normalization_release=parser["normalization_release"],
            field_metadata=self.fields, unused_capture_reasons=parser["unused_capture_reasons"],
        )
        require(built.ok and built.observation is not None, {"line": row.line, "errors": built.errors})
        return built.observation
class ArtifactTaxonomyService(RuntimeMpTaxonomy):
    """Serve fixture observations without normalization research."""
    def __init__(self, bundle: Bundle) -> None:
        self._bundle = bundle
        releases = bundle.fixture["releases"]
        super().__init__(RuntimeNormalization(
            RegistrySnapshot(version=releases["parser"]["version"]),
            NormalizationSnapshot(version=releases["normalization"]["version"],
                                  normalization_fields=bundle.fields).identified(),
        ))
    def inspect_normalization(self, parser_id: str, raw: str, context: dict | None = None) -> dict[str, Any]:
        require(parser_id in self._bundle.parsers, f"Unexpected research parser: {parser_id}")
        first = self._bundle.by_parser[parser_id][0]
        require(raw == first.result.raw, f"Research escaped the first observation for {parser_id}")
        if context is not None:
            require(NormalizationContext.model_validate(context) == first.result.context, "Research context mismatch")
        parser = self._bundle.parsers[parser_id]
        return {
            "ok": True, "errors": [], "normalization": first.result.model_dump(mode="json"),
            "parser": {key: parser[key] for key in (
                "parser_id", "family", "description", "parser_release", "normalization_release",
            )},
            "field_metadata": [field.model_dump(mode="json") for field in self._bundle.fields
                               if field.name in first.result.normalized],
            "observation": self._bundle.observation(first).model_dump(mode="json"),
        }
def normalization_result(payload: dict[str, Any], line: int) -> NormalizationResult:
    raw, parser_id = payload.get("raw"), payload.get("parser_id")
    normalized, lineage_payload, unused = payload.get("normalized"), payload.get("lineage"), payload.get("unused_captures")
    require(payload.get("line") == line and isinstance(raw, str) and raw, f"Replay line/RAW mismatch at {line}")
    require(payload.get("status") == "covered", f"Uncovered normalization replay row {line}")
    require(not payload.get("errors") and not payload.get("problems"), f"Normalization failure at row {line}")
    require(isinstance(parser_id, str) and parser_id, f"Missing parser_id at row {line}")
    require(isinstance(normalized, dict) and normalized, f"Empty normalized result at row {line}")
    require(isinstance(lineage_payload, list) and lineage_payload, f"Missing lineage at row {line}")
    require(isinstance(unused, dict), f"Missing unused_captures at row {line}")
    lineage = [Provenance.model_validate(item) for item in lineage_payload]
    require(len({item.field for item in lineage}) == len(lineage), f"Duplicate lineage at row {line}")
    require({item.field for item in lineage} == set(normalized), f"Lineage/normalized mismatch at row {line}")
    for item in lineage:
        require(item.parser_id == parser_id, f"Lineage parser mismatch at row {line}")
        require(type(item.value) is type(normalized[item.field]) and item.value == normalized[item.field],
                f"Lineage value mismatch at row {line}: {item.field}")
    contexts = {json.dumps(item.context, sort_keys=True, default=str) for item in lineage}
    require(len(contexts) == 1, f"Missing or inconsistent lineage context at row {line}")
    return NormalizationResult(
        ok=True, parser_id=parser_id, raw=raw, context=NormalizationContext.model_validate(lineage[0].context),
        captures={}, normalized=normalized, lineage=lineage, unused_captures=unused, errors=[], parser_trace=[])
def load_bundle() -> Bundle:
    require(FIXTURE.is_file() and REPLAY_JSONL.is_file(), "Static fixture or normalization replay is missing")
    fixture = read_json(FIXTURE)
    require(fixture.get("schema_version") == 1, "Unsupported fixture schema")
    parser_ids = fixture.get("expected_parser_ids")
    require(isinstance(parser_ids, list) and len(parser_ids) == len(set(parser_ids)) == 11, "Expected 11 parser ids")
    require(all(isinstance(item, str) and item for item in parser_ids), "Invalid parser ids")
    releases = fixture.get("releases", {})
    for name in ("parser", "normalization"):
        release = releases.get(name, {})
        content_hash = release.get("content_hash")
        require(isinstance(release.get("version"), int), f"Missing {name} release version")
        require(isinstance(content_hash, str) and len(content_hash) == 64
                and all(character in "0123456789abcdef" for character in content_hash), f"Invalid {name} release hash")
    fields = [FieldDefinition.model_validate(item).identified() for item in fixture.get("normalization_fields", [])]
    require(len({field.name for field in fields}) == len(fields), "Duplicate normalized field definitions")
    fields_hash = canonical_hash([field.model_dump(mode="json") for field in fields])
    require(fields_hash == fixture.get("normalization_fields_sha256"), "Normalized field registry hash mismatch")
    corpus, replay_spec = fixture.get("corpus", {}), fixture.get("corpus", {}).get("replay", {})
    require(replay_spec.get("lines") == REQUIRED_ROWS, "Unexpected replay corpus size")
    require(sha256_file(REPLAY_JSONL) == replay_spec.get("jsonl_sha256"), "Normalization replay JSONL hash mismatch")
    payloads = [json.loads(line) for line in REPLAY_JSONL.read_text(encoding="utf-8").splitlines() if line.strip()]
    require(len(payloads) == REQUIRED_ROWS, "Replay JSONL line count mismatch")
    rows = [ReplayRow(line, normalization_result(payload, line)) for line, payload in enumerate(payloads, 1)]
    raws = [row.result.raw for row in rows]
    require(len(raws) == len(set(raws)), "Replay corpus contains duplicate RAW lines")
    replay_lf = ("\n".join(raws) + "\n").encode("utf-8")
    require(hashlib.sha256(replay_lf).hexdigest() == replay_spec.get("sha256"), "Replay corpus RAW hash mismatch")
    research, research_hashes = corpus.get("research", {}), corpus.get("research", {}).get("raw_sha256", [])
    require(len(research_hashes) == research.get("lines") == len(set(research_hashes)) == 11, "Research metadata mismatch")
    require(not {sha256_text(raw) for raw in raws}.intersection(research_hashes), "Research/replay corpora overlap")
    require(corpus.get("source", {}).get("lines") == len(raws) + len(research_hashes), "Source line count mismatch")
    by_parser: dict[str, list[ReplayRow]] = {parser_id: [] for parser_id in parser_ids}
    for row in rows:
        require(row.result.parser_id in by_parser, f"Unexpected replay parser at line {row.line}")
        by_parser[row.result.parser_id].append(row)
    require(all(by_parser.values()), "At least one parser has no replay rows")
    parsers = {item["parser_id"]: item for item in fixture.get("parsers", [])}
    require(set(parsers) == set(parser_ids), "Fixture parser coverage mismatch")
    require({name for row in rows for name in row.result.normalized} <= {field.name for field in fields},
            "Normalized fields missing from fixture")
    bundle = Bundle(fixture, parser_ids, fields, parsers, rows, by_parser)
    for parser_id, parser in parsers.items():
        first = by_parser[parser_id][0]
        require(parser["first_replay_line"] == first.line, f"First replay line mismatch for {parser_id}")
        require(parser["first_raw_sha256"] == sha256_text(first.result.raw), f"First RAW hash mismatch for {parser_id}")
        require(parser["parser_release"] == releases["parser"]["version"], f"Parser release mismatch for {parser_id}")
        require(parser["normalization_release"] == releases["normalization"]["version"],
                f"Normalization release mismatch for {parser_id}")
    for row in rows:
        observation = bundle.observation(row)
        require(observation.raw_evidence == row.result.raw and observation.parser.parser_id == row.result.parser_id,
                f"Observation identity mismatch at line {row.line}")
    return bundle
def zero_metrics() -> dict[str, Any]:
    return {**{key: 0 for key in METRIC_KEYS}, "token_usage_status": "unavailable"}
def aggregate_metrics(results: dict[str, Any]) -> dict[str, Any]:
    runs = [result.get("model_metrics") or {} for result in results.values()]
    metrics = {key: sum(item.get(key) if isinstance(item.get(key), int) else 0 for item in runs) for key in METRIC_KEYS}
    statuses = [item.get("token_usage_status", "unavailable") for item in runs]
    metrics["token_usage_status"] = "available" if "available" in statuses else "partial" if "partial" in statuses else "unavailable"
    return metrics
def base_manifest(bundle: Bundle, mode: str) -> dict[str, Any]:
    return {
        "schema_version": 3, "mode": mode, "ok": False, "status": "metadata_validated",
        "expected_parser_ids": bundle.parser_ids, "rows": {"parser_inputs": 11, "replay": len(bundle.rows)},
        "inputs": {"fixture": artifact(FIXTURE), "normalization_replay": artifact(REPLAY_JSONL, len(bundle.rows))},
        "hash_checks": {"replay_jsonl": True, "replay_corpus_lf": True, "research_replay_disjoint": True,
                        "normalized_fields": bundle.fixture["normalization_fields_sha256"],
                        "release_identities": copy.deepcopy(bundle.fixture["releases"])},
        "normalized_fields_sha256": bundle.fixture["normalization_fields_sha256"],
        "releases": {**copy.deepcopy(bundle.fixture["releases"]), "taxonomy": {}}, "artifacts": {}}
def input_summary(bundle: Bundle) -> list[dict[str, Any]]:
    return [{"parser_id": key, "family": bundle.parsers[key]["family"], "description": bundle.parsers[key]["description"],
             "first_replay_line": bundle.parsers[key]["first_replay_line"],
             "first_raw_sha256": bundle.parsers[key]["first_raw_sha256"], "replay_rows": len(bundle.by_parser[key])}
            for key in bundle.parser_ids]
def release_summary(snapshot: TaxonomySnapshot) -> dict[str, Any]:
    return {"version": snapshot.version, "content_hash": snapshot.content_hash, "taxonomy": snapshot.taxonomy,
            "mappings": len(snapshot.mappings), "evidence": sum(len(item.evidence) for item in snapshot.mappings),
            "fields": len(snapshot.fields), "values": len(snapshot.values), "categories": len(snapshot.categories)}
def semantic_definition_issues(bundle: Bundle, definition: MappingDefinition) -> list[str]:
    """Enforce the reviewed Cisco semantic policy without repairing the candidate."""
    rows = bundle.by_parser.get(definition.parser_id, [])
    normalized_fields = {name for row in rows for name in row.result.normalized}
    issues: list[str] = []
    for source, target in DEDICATED_SOURCE_TARGETS.items():
        if source in normalized_fields and not any(rule.source == source and rule.target == target for rule in definition.mappings):
            issues.append(f"semantic_target:{source}:expected={target}")
    for source, prefix in FALLBACK_SOURCE_PREFIXES.items():
        if source in normalized_fields and not any(
            rule.source == source and rule.target.startswith(prefix) for rule in definition.mappings
        ):
            issues.append(f"semantic_fallback:{source}:expected={prefix}*")
    if "event_severity_name" in normalized_fields:
        severity_rules = [rule for rule in definition.mappings if rule.source == "event_severity_name" and rule.target == "importance"]
        if len(severity_rules) != 1 or severity_rules[0].value_map != SEVERITY_IMPORTANCE:
            issues.append("semantic_severity_map:expected_complete_monotonic_policy")
    if "acl_name" in normalized_fields:
        if not any(rule.source == "acl_name" and rule.target == "subject.name" for rule in definition.mappings):
            issues.append("semantic_target:acl_name:expected=subject.name")
        if not any(rule.source_kind == "constant" and rule.target == "subject" and rule.constant == "rule"
                   for rule in definition.mappings):
            issues.append("semantic_subject:expected=rule")
    if "observer_hostname" in normalized_fields:
        for target, condition_format in (("event_src.ip", "ip"), ("event_src.hostname", "hostname")):
            if not any(rule.source == "observer_hostname" and rule.target == target
                       and rule.condition is not None and rule.condition.format == condition_format
                       for rule in definition.mappings):
                issues.append(f"semantic_observer_condition:{target}:{condition_format}")
    return issues


def semantic_event_issues(row: ReplayRow, event: dict[str, Any]) -> list[str]:
    """Check values that structural taxonomy validation cannot prove."""
    issues: list[str] = []
    normalized = row.result.normalized
    severity = normalized.get("event_severity_name")
    if isinstance(severity, str) and severity in SEVERITY_IMPORTANCE:
        expected = SEVERITY_IMPORTANCE[severity]
        if event.get("importance") != expected:
            issues.append(f"semantic_importance:{severity}:expected={expected}:actual={event.get('importance')}")
    expected_category = ACCOUNTING_CATEGORY if row.result.parser_id.startswith("cisco.106100.interval.") else DENY_CATEGORY
    for target, expected in expected_category.items():
        if event.get(target) != expected:
            issues.append(f"semantic_category:{target}:expected={expected}:actual={event.get(target)}")
    for key, value in event.items():
        if key.startswith("datafield") and isinstance(value, str) and value.strip().lower() in PLACEHOLDER_VALUES:
            issues.append(f"semantic_placeholder:{key}:{value}")
    return issues


def validate_definition(bundle: Bundle, base: TaxonomySnapshot, definition: MappingDefinition) -> dict[str, Any]:
    rows = bundle.by_parser.get(definition.parser_id, [])
    normalized_fields = {name for row in rows for name in row.result.normalized}
    definition_issues = [
        *validate_mapping(definition, base, normalized_fields),
        *semantic_definition_issues(bundle, definition),
    ]
    coverage_issues = []
    for row in rows:
        result = apply_mapping(definition, base, bundle.observation(row))
        if result.errors:
            coverage_issues.append({"line": row.line, "issues": result.errors})
    return {
        "ok": bool(rows) and not definition_issues and not coverage_issues, "parser_id": definition.parser_id,
        "observations": len(rows), "definition_issues": definition_issues, "coverage_issues": coverage_issues[:MAX_FAILURES],
        "coverage_issues_truncated": max(0, len(coverage_issues) - MAX_FAILURES)}
def load_definitions(bundle: Bundle, base: TaxonomySnapshot, *, skip: str | None = None) -> tuple[dict[str, MappingDefinition], dict[str, Any]]:
    expected = [parser_id for parser_id in bundle.parser_ids if parser_id != skip]
    paths = {path.stem: path for path in DEFINITIONS.glob("*.json") if path.stem != skip}
    require(set(paths) == set(expected), f"Definition files mismatch: expected {expected}, found {sorted(paths)}")
    definitions, coverage = {}, {}
    for parser_id in expected:
        definition = MappingDefinition.model_validate(read_json(paths[parser_id]))
        require(definition.parser_id == parser_id, f"Definition filename/parser mismatch: {parser_id}")
        require(definition.normalization_release == bundle.fixture["releases"]["normalization"]["version"],
                f"Stale mapping release for {parser_id}")
        coverage[parser_id] = validate_definition(bundle, base, definition)
        require(coverage[parser_id]["ok"], f"Full corpus validation failed: {coverage[parser_id]}")
        definitions[parser_id] = definition
    return definitions, coverage
def combined_snapshot(base: TaxonomySnapshot, bundle: Bundle, definitions: dict[str, MappingDefinition]) -> TaxonomySnapshot:
    require(set(definitions) == set(bundle.parser_ids), "Not all 11 definitions are present")
    return base.model_copy(update={"version": 1, "content_hash": "", "mappings": [definitions[key] for key in bundle.parser_ids]}).identified()
def deterministic_replay(bundle: Bundle, active: TaxonomySnapshot, feedback: dict[str, Any],
                         manifest: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    mappings = {definition.parser_id: definition for definition in active.mappings}
    require(set(mappings) == set(bundle.parser_ids), "Replay mapping parser coverage mismatch")
    required = {field.name for field in active.fields if field.required}
    automatic = {field.name for field in active.fields if field.automatic}
    parser_counts: Counter[str] = Counter()
    failures, digests, accepted, deterministic = [], [], 0, 0
    with REPLAY_OUTPUT.open("w", encoding="utf-8", newline="\n") as stream:
        for row in bundle.rows:
            definition = mappings[row.result.parser_id]
            first = apply_mapping(definition, active, bundle.observation(row))
            second = apply_mapping(definition, active, bundle.observation(row))
            payload = first.model_dump(mode="json")
            same = payload == second.model_dump(mode="json")
            issues = [*first.errors, *semantic_event_issues(row, first.event)]
            missing = sorted(required.difference(first.event))
            automatic_targets, lineage_keys = sorted(automatic.intersection(first.event)), [item.field for item in first.lineage]
            if missing:
                issues.append(f"missing_required_fields:{','.join(missing)}")
            if automatic_targets:
                issues.append(f"automatic_targets:{','.join(automatic_targets)}")
            if len(lineage_keys) != len(first.event) or set(lineage_keys) != set(first.event):
                issues.append("lineage_event_keys_mismatch")
            if not same:
                issues.append("nondeterministic_second_pass")
            parser_counts[row.result.parser_id] += 1
            deterministic, accepted = deterministic + int(same), accepted + int(not issues)
            if issues:
                failures.append({"line": row.line, "parser_id": row.result.parser_id, "issues": issues})
            digest = sha256_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            digests.append(digest)
            stream.write(json.dumps({
                "line": row.line, "parser_id": row.result.parser_id, "raw_sha256": sha256_text(row.result.raw),
                "ok": not issues, "event": first.event, "lineage": [item.model_dump(mode="json") for item in first.lineage],
                "errors": first.errors, "unmapped_normalized": first.unmapped_normalized, "acceptance_errors": issues,
                "deterministic_second_pass": same, "result_sha256": digest}, ensure_ascii=False, default=str) + "\n")
    require(parser_counts == Counter({key: len(value) for key, value in bundle.by_parser.items()}), "Replay counts mismatch")
    summary = {
        "ok": accepted == deterministic == len(bundle.rows) and feedback.get("total") == 0,
        "mode": "deterministic_replay", "normalization_research_calls": 0, "llm_calls": 0,
        "rows": len(bundle.rows), "accepted": accepted, "failed": len(bundle.rows) - accepted,
        "deterministic_second_pass": deterministic, "parser_counts": dict(sorted(parser_counts.items())),
        "required_fields_checked": sorted(required), "automatic_targets_checked": sorted(automatic),
        "semantic_policy_checked": {
            "severity_importance": SEVERITY_IMPORTANCE, "deny_category": DENY_CATEGORY,
            "accounting_category": ACCOUNTING_CATEGORY, "dedicated_source_targets": DEDICATED_SOURCE_TARGETS,
            "placeholder_datafields_forbidden": sorted(PLACEHOLDER_VALUES),
        },
        "exact_lineage_keys": accepted == len(bundle.rows), "open_feedback": feedback,
        "release": release_summary(active), "release_hashes_validated": True, "corpus_hashes_validated": True,
        "model_metrics": zero_metrics(), "duration_seconds": round(time.perf_counter() - started, 3),
        "replay_jsonl_sha256": sha256_file(REPLAY_OUTPUT), "replay_results_sha256": sha256_text("\n".join(digests)),
        "failures": failures[:MAX_FAILURES], "failures_truncated": max(0, len(failures) - MAX_FAILURES)}
    write_json(REPLAY_SUMMARY, summary)
    manifest["artifacts"]["replay.jsonl"] = artifact(REPLAY_OUTPUT, len(bundle.rows))
    manifest["artifacts"]["replay.summary.json"] = artifact(REPLAY_SUMMARY)
    manifest["replay"] = {"accepted": accepted, "deterministic": deterministic, "open_feedback": feedback.get("total"),
                          "results_sha256": summary["replay_results_sha256"], "duration_seconds": summary["duration_seconds"]}
    return summary
@contextmanager
def temporary_taxonomy_database():
    from taxonomy_agent.storage.db import engine_for
    run_id = uuid4().hex
    database = f"taxonomy_acceptance_{run_id}"
    url = f"postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/{database}"
    admin_url = url.rsplit("/", 1)[0] + "/postgres"
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        admin.dispose()
    os.environ["TAXONOMY_DATABASE_URL"] = url
    try:
        yield
    finally:
        engine_for(url).dispose()
def accepted_live_mapping(result: dict[str, Any]) -> MappingDefinition:
    require(result.get("ok") is True, result.get("error") or result.get("message"))
    case = result.get("case") or {}
    require(case.get("status") == "submitted" and case.get("parser_id") == LIVE_PARSER, "Live case was not submitted")
    submitted = case.get("form", {}).get("submitted_result") or {}
    require(submitted.get("verdict") == "new_mapping", "Expected submitted new_mapping")
    require(isinstance(result.get("work"), dict), "Missing agent-local candidate")
    candidate = TaxonomySnapshot.model_validate(result["work"]).identified()
    require(candidate.version == 0 and len(candidate.mappings) == 1, "Invalid live candidate shape")
    definition = candidate.mappings[0]
    require(definition.parser_id == LIVE_PARSER, "Live candidate parser mismatch")
    require(candidate.content_hash == submitted.get("state_hash"), "Candidate/case hash mismatch")
    require(result.get("validation", {}).get("ok") is True, "Candidate validation failed")
    require(result.get("preview", {}).get("ok") is True, "Candidate preview failed")
    return definition
def live_result_summary(result: dict[str, Any], trace: dict[str, Any]) -> dict[str, Any]:
    case = result.get("case") or {}
    submitted = case.get("form", {}).get("submitted_result") or {}
    return {"ok": result.get("ok"), "error": result.get("error"), "run_id": result.get("run_id"),
            "research_id": result.get("research_id"), "case_id": case.get("case_id"), "case_status": case.get("status"),
            "verdict": submitted.get("verdict"), "state_hash": submitted.get("state_hash"), "validation": result.get("validation"),
            "preview": result.get("preview"), "model_metrics": result.get("model_metrics") or zero_metrics(), "trace": trace}
def run_live(bundle: Bundle, initial: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    load_dotenv(ROOT.parent / "parser_agent" / ".env")
    from taxonomy_agent.services.authoring import AuthoringMpTaxonomy
    with temporary_taxonomy_database():
        service = ArtifactTaxonomyService(bundle)
        base = service.load_active()
        require(base.version == 0 and not base.mappings, "Isolated taxonomy must start at the empty seed")
        definitions, coverage = load_definitions(bundle, base, skip=LIVE_PARSER)
        manifest["database"] = {"kind": "run_specific_isolated_postgresql", "persistent_copy_retained": True}
        manifest["releases"]["taxonomy"]["base"] = release_summary(base)
        first, trace_path = bundle.by_parser[LIVE_PARSER][0], TRACES / f"{LIVE_PARSER}.trace.jsonl"
        trace_path.unlink(missing_ok=True)  # TrajectoryRecorder is append-only.
        result, trace_summary = {}, {}
        started = time.perf_counter()
        try:
            with TrajectoryRecorder(trace_path, {
                "acceptance": "taxonomy_cisco_one_live", "parser_id": LIVE_PARSER,
                "replay_line": first.line, "raw_sha256": sha256_text(first.result.raw),
            }) as trajectory:
                result = AuthoringMpTaxonomy(service).research(
                    LIVE_PARSER, first.result.raw, context=first.result.context.model_dump(mode="json"),
                    create_case=True, allow_save=False, allow_publish=False, trajectory=trajectory, recursion_limit=140,
                )
                trace_summary = trajectory.summary()
            candidate = accepted_live_mapping(result)
            coverage[LIVE_PARSER] = validate_definition(bundle, base, candidate)
            require(coverage[LIVE_PARSER]["ok"], f"Live candidate corpus validation failed: {coverage[LIVE_PARSER]}")
            require(service.load_active().version == 0 and service.drafts().get("total") == 0,
                    "Live research persisted taxonomy state")
            write_json(DEFINITIONS / f"{LIVE_PARSER}.json", candidate.model_dump(mode="json"))
            definitions[LIVE_PARSER] = candidate
        finally:
            summary = live_result_summary(result, trace_summary)
            summary["duration_seconds"] = round(time.perf_counter() - started, 3)
            if LIVE_PARSER in coverage:
                summary["corpus_validation"] = coverage[LIVE_PARSER]
            initial["results"][LIVE_PARSER] = summary
        active = combined_snapshot(base, bundle, definitions)
        initial["aggregate_validation"] = {"ok": all(item["ok"] for item in coverage.values()),
                                           "state_hash": active.content_hash, "mappings": len(active.mappings),
                                           "per_parser": coverage}
        initial["live_cases"] = 1
        return deterministic_replay(bundle, active, service.feedback("open"), manifest)
def add_definition_and_trace_artifacts(manifest: dict[str, Any]) -> None:
    for path in sorted(DEFINITIONS.glob("*.json")):
        manifest["artifacts"][f"definitions/{path.name}"] = artifact(path)
    for path in sorted(TRACES.glob("*.trace.jsonl")):
        manifest["artifacts"][f"traces/{path.name}"] = artifact(path)
def write_summaries(initial: dict[str, Any], manifest: dict[str, Any], started: float) -> None:
    initial["model_metrics"] = aggregate_metrics(initial.get("results", {}))
    initial["duration_seconds"] = round(time.perf_counter() - started, 3)
    manifest["model_metrics"] = initial["model_metrics"]
    manifest["duration_seconds"] = initial["duration_seconds"]
    write_json(INITIAL_SUMMARY, initial)
    manifest["artifacts"]["initial.summary.json"] = artifact(INITIAL_SUMMARY)
    write_json(MANIFEST, manifest)
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--metadata-only", action="store_true", help="Validate fixture and replay inputs only")
    modes.add_argument("--replay-only", action="store_true", help="Validate definitions and replay without LLM or DB")
    modes.add_argument("--live", action="store_true", help=f"Run one live case: {LIVE_PARSER}")
    args = parser.parse_args()
    mode = "metadata-only" if args.metadata_only else "replay-only" if args.replay_only else "live"
    DEFINITIONS.mkdir(parents=True, exist_ok=True)
    TRACES.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    initial: dict[str, Any] = {"ok": False, "mode": mode, "status": "loading_artifacts", "results": {}}
    manifest: dict[str, Any] = {"ok": False, "mode": mode, "status": "loading_artifacts", "artifacts": {}}
    replay = None
    try:
        bundle = load_bundle()
        initial.update({
            "ok": mode == "metadata-only", "status": "metadata_validated", "parser_ids": bundle.parser_ids,
            "replay_rows": len(bundle.rows), "normalized_fields": len(bundle.fields), "model_metrics": zero_metrics(),
            "corpus_hashes_validated": True, "release_hashes_validated": True, "inputs": input_summary(bundle)})
        manifest = base_manifest(bundle, mode)
        if mode != "metadata-only":
            if mode == "live":
                replay = run_live(bundle, initial, manifest)
            else:
                base = load_taxonomy()
                definitions, coverage = load_definitions(bundle, base)
                active = combined_snapshot(base, bundle, definitions)
                manifest["releases"]["taxonomy"]["base"] = release_summary(base)
                initial["aggregate_validation"] = {"ok": all(item["ok"] for item in coverage.values()),
                                                   "state_hash": active.content_hash, "mappings": len(active.mappings),
                                                   "per_parser": coverage}
                initial["live_cases"] = 0
                replay = deterministic_replay(bundle, active, {"total": 0, "items": []}, manifest)
            manifest["releases"]["taxonomy"]["active"] = replay["release"]
            manifest["ok"], manifest["status"] = replay["ok"], "accepted" if replay["ok"] else "replay_failed"
            initial["ok"], initial["status"] = replay["ok"], manifest["status"]
            add_definition_and_trace_artifacts(manifest)
        else:
            manifest["ok"], manifest["status"] = True, "metadata_only_accepted"
        write_summaries(initial, manifest, started)
        if replay is not None:
            require(replay["ok"], f"Replay failed: {replay['failures'][:MAX_FAILURES]}; feedback={replay['open_feedback']}")
        console = {"ok": initial["ok"], "mode": mode, "status": initial["status"], "parsers": 11,
                   "replay_rows": len(bundle.rows), "normalized_fields": len(bundle.fields),
                   "corpus_hashes_validated": True, "release_hashes_validated": True,
                   "model_metrics": initial["model_metrics"], "duration_seconds": initial["duration_seconds"],
                   "output": str(OUTPUT)}
        if replay is not None:
            console.update({"accepted": replay["accepted"], "deterministic_second_pass": replay["deterministic_second_pass"],
                            "open_feedback": replay["open_feedback"]["total"], "failures": replay["failures"][:5]})
        print(json.dumps(console, ensure_ascii=False, indent=2))
    except Exception as error:
        initial.update({"ok": False, "status": "failed", "error": {"type": type(error).__name__, "message": str(error)[:2000]}})
        manifest.update({"ok": False, "status": "failed", "error": initial["error"]})
        write_summaries(initial, manifest, started)
        raise
if __name__ == "__main__":
    main()
