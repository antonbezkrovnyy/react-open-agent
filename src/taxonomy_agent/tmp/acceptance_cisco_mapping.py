"""Accept all current Cisco mappings, then replay the corpus without normalization or LLM.

Run from src/taxonomy_agent:
    uv run python tmp/acceptance_cisco_mapping.py --metadata-only
    uv run python tmp/acceptance_cisco_mapping.py --live

Only --live invokes the taxonomy LLM and the configured embedding provider. Both modes
reconstruct typed observations exclusively from the normalization acceptance artifacts.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import copy
import hashlib
import json
import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from agent_core.trajectory import TrajectoryRecorder
from dotenv import load_dotenv
from normalization_agent.domain.models.registry import (
    FieldDefinition,
    NormalizationContext,
    NormalizationResult,
    NormalizationSnapshot,
    Provenance,
)
from normalization_agent.services.runtime import NormalizationService
from parser_agent.domain.models.primitives import canonical_hash
from parser_agent.domain.models.registry import RegistrySnapshot
from taxonomy_agent.domain.models.mapping import MappingDefinition, TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mapping import apply_mapping, validate_mapping
from taxonomy_agent.engine.observation import build_observation
from taxonomy_agent.services.cases import TaxonomyCaseService
from taxonomy_agent.services.runtime import TaxonomyService


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp"
NORMALIZATION_ROOT = ROOT.parent / "normalization_agent"
UPSTREAM_TMP = NORMALIZATION_ROOT / "tmp"
UPSTREAM_PREFIX = "normalization-empty-db-cisco"
UPSTREAM_MANIFEST = UPSTREAM_TMP / f"{UPSTREAM_PREFIX}.manifest.json"
REPLAY_JSONL = UPSTREAM_TMP / f"{UPSTREAM_PREFIX}.replay.jsonl"
UPSTREAM_TRACES = UPSTREAM_TMP / f"{UPSTREAM_PREFIX}.traces"
UNUSED_REASONS = UPSTREAM_TMP / f"{UPSTREAM_PREFIX}.unused-reasons.json"
OUTPUT = TMP / "taxonomy-cisco-acceptance"
TRACES = OUTPUT / "traces"
INITIAL_SUMMARY = OUTPUT / "initial.summary.json"
REPLAY_SUMMARY = OUTPUT / "replay.summary.json"
ACCEPTANCE_REPLAY = OUTPUT / "replay.jsonl"
ACCEPTANCE_MANIFEST = OUTPUT / "manifest.json"
DRAFT = OUTPUT / "draft.json"
MAX_FAILURES = 20
REQUIRED_REPLAY_ROWS = 1752


class AcceptanceError(RuntimeError):
    """An acceptance invariant was not satisfied by artifacts or runtime results."""


def require(condition: bool, message: object) -> None:
    if not condition:
        raise AcceptanceError(str(message))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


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


def manifest_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (UPSTREAM_MANIFEST.parent / path).resolve()


def bounded_text(value: object, limit: int = 500) -> str:
    text = str(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def bounded_feedback(feedback: dict[str, Any]) -> dict[str, Any]:
    return {
        "total": feedback.get("total"),
        "items": [
            {
                "id": item.get("id"),
                "category": item.get("category"),
                "status": item.get("status"),
                "summary": bounded_text(item.get("summary", "")),
                "run_id": item.get("run_id"),
                "case_id": item.get("case_id"),
            }
            for item in feedback.get("items", [])[:MAX_FAILURES]
        ],
    }


@dataclass(frozen=True)
class ParserInput:
    parser_id: str
    family: str
    description: str
    parser_release: int
    normalization_release: int
    first_line: int
    inspection: dict[str, Any]
    local_upsert_count: int


@dataclass(frozen=True)
class ReplayRow:
    line: int
    result: NormalizationResult

    @property
    def parser_id(self) -> str:
        return self.result.parser_id

    @property
    def raw(self) -> str:
        return self.result.raw


@dataclass
class Bundle:
    upstream: dict[str, Any]
    parser_ids: list[str]
    fields: list[FieldDefinition]
    field_sources: dict[str, dict[str, str]]
    parser_inputs: dict[str, ParserInput]
    rows: list[ReplayRow]
    by_parser: dict[str, list[ReplayRow]]
    unused_reasons: dict[str, dict[str, str]]
    corpus: dict[str, dict[str, Any]]

    def observation(self, row: ReplayRow) -> TaxonomyObservation:
        parser = self.parser_inputs[row.parser_id]
        built = build_observation(
            row.result,
            parser_description=parser.description,
            family=parser.family,
            parser_release=parser.parser_release,
            normalization_release=parser.normalization_release,
            field_metadata=self.fields,
            unused_capture_reasons=self.unused_reasons[row.parser_id],
        )
        require(built.ok and built.observation is not None, {"line": row.line, "errors": built.errors})
        return built.observation


class ArtifactTaxonomyService(TaxonomyService):
    """Serve only reconstructed first observations; never run normalization research."""

    def __init__(self, bundle: Bundle) -> None:
        self._bundle = bundle
        self._inspections = {parser_id: parser.inspection for parser_id, parser in bundle.parser_inputs.items()}
        upstream = bundle.upstream
        normalization = NormalizationService(
            RegistrySnapshot(version=upstream["parser_release"]),
            NormalizationSnapshot(
                version=upstream["normalization_release"],
                normalization_fields=bundle.fields,
            ).identified(),
        )
        super().__init__(normalization)

    def inspect_normalization(self, parser_id: str, raw: str, context: dict | None = None) -> dict:
        require(parser_id in self._inspections, f"Unexpected taxonomy research parser: {parser_id}")
        first = self._bundle.by_parser[parser_id][0]
        require(raw == first.raw, f"Taxonomy research escaped its first observation for {parser_id}")
        if context is not None:
            expected = first.result.context.model_dump(mode="json")
            actual = NormalizationContext.model_validate(context).model_dump(mode="json")
            require(actual == expected, f"Taxonomy research context mismatch for {parser_id}")
        return copy.deepcopy(self._inspections[parser_id])


def _tool_trace(path: Path) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    require(all(isinstance(row, dict) for row in rows), f"Malformed trace: {path}")
    return rows


def _inspect_parser(trace: list[dict[str, Any]], parser_id: str) -> dict[str, Any]:
    inspected: list[dict[str, Any]] = []
    for event in trace:
        if event.get("event") != "message" or event.get("message_type") != "tool":
            continue
        if event.get("name") != "inspect_parser" or not isinstance(event.get("content"), str):
            continue
        payload = json.loads(event["content"])
        if isinstance(payload, dict) and payload.get("ok") is True:
            inspected.append(payload)
    require(inspected, f"No successful inspect_parser tool result for {parser_id}")
    latest = inspected[-1]
    parser = latest.get("parser")
    require(isinstance(parser, dict), f"inspect_parser has no parser object for {parser_id}")
    require(parser.get("parser_id") == parser_id, f"inspect_parser scope mismatch for {parser_id}")
    require(isinstance(parser.get("family"), str) and parser["family"].strip(), f"Missing family for {parser_id}")
    require(
        isinstance(parser.get("description"), str) and parser["description"].strip(),
        f"Missing ParserDefinition.description for {parser_id}",
    )
    return latest


def _upserts(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        event
        for event in trace
        if event.get("event") == "tool_call" and event.get("name") == "upsert_definitions"
    ]


def _validate_corpus(upstream: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    corpus: dict[str, dict[str, Any]] = {}
    for name in ("source", "research", "replay"):
        path = manifest_path(upstream[f"{name}_corpus"])
        require(path.is_file(), f"Missing {name} corpus: {path}")
        raw_bytes = path.read_bytes()
        byte_hash = hashlib.sha256(raw_bytes).hexdigest()
        lf_bytes = raw_bytes.replace(b"\r\n", b"\n")
        content_hash = hashlib.sha256(lf_bytes).hexdigest()
        expected_hash = upstream[f"{name}_sha256"]
        require(
            expected_hash in {byte_hash, content_hash},
            f"{name} corpus hash mismatch (including LF normalization): {path}",
        )
        lines = lf_bytes.decode("utf-8").splitlines()
        entry: dict[str, Any] = {
            "path": str(path),
            "sha256": expected_hash,
            "byte_sha256": byte_hash,
            "hash_semantics": "verbatim" if byte_hash == expected_hash else "lf_normalized",
            "lines": len(lines),
        }
        if name in {"research", "replay"}:
            require(len(lines) == upstream[f"{name}_lines"], f"{name} corpus line count mismatch")
        corpus[name] = entry
        if name == "research":
            research_lines = lines
        if name == "replay":
            replay_lines = lines
    require(REPLAY_JSONL.is_file(), f"Missing replay results: {REPLAY_JSONL}")
    corpus["normalization_replay"] = {
        "path": str(REPLAY_JSONL),
        "sha256": sha256_file(REPLAY_JSONL),
        "lines": sum(1 for line in REPLAY_JSONL.open(encoding="utf-8") if line.strip()),
    }
    require(corpus["normalization_replay"]["lines"] == upstream["replay_lines"], "Replay JSONL line count mismatch")
    require(len(research_lines) == len(set(research_lines)), "Normalization research corpus contains duplicates")
    require(len(replay_lines) == len(set(replay_lines)), "Replay corpus contains duplicate RAW lines")
    require(not set(research_lines).intersection(replay_lines), "Normalization research/replay corpora are not disjoint")
    return corpus, replay_lines


def _normalization_result(payload: dict[str, Any], expected_line: int, expected_raw: str) -> NormalizationResult:
    require(payload.get("line") == expected_line, f"Replay line identity mismatch at {expected_line}")
    require(payload.get("raw") == expected_raw, f"Replay RAW/corpus mismatch at line {expected_line}")
    require(payload.get("status") == "covered", f"Uncovered normalization replay row {expected_line}")
    require(not payload.get("errors"), f"Normalization errors at replay row {expected_line}: {payload.get('errors')}")
    require(not payload.get("problems"), f"Normalization problems at replay row {expected_line}: {payload.get('problems')}")
    parser_id = payload.get("parser_id")
    normalized = payload.get("normalized")
    lineage_payload = payload.get("lineage")
    unused = payload.get("unused_captures")
    require(isinstance(parser_id, str) and parser_id, f"Missing parser_id at replay row {expected_line}")
    require(isinstance(normalized, dict) and normalized, f"Empty normalized result at replay row {expected_line}")
    require(isinstance(lineage_payload, list), f"Missing lineage at replay row {expected_line}")
    require(isinstance(unused, dict), f"Missing unused_captures at replay row {expected_line}")
    lineage = [Provenance.model_validate(item) for item in lineage_payload]
    lineage_fields = [item.field for item in lineage]
    require(len(lineage_fields) == len(set(lineage_fields)), f"Duplicate lineage at replay row {expected_line}")
    require(set(lineage_fields) == set(normalized), f"Lineage/normalized keys differ at replay row {expected_line}")
    require(all(item.parser_id == parser_id for item in lineage), f"Lineage parser mismatch at replay row {expected_line}")
    for item in lineage:
        require(
            type(item.value) is type(normalized[item.field]) and item.value == normalized[item.field],
            f"Lineage value mismatch at replay row {expected_line}: {item.field}",
        )
    contexts = {json.dumps(item.context, sort_keys=True, default=str) for item in lineage}
    require(len(contexts) == 1, f"Missing or inconsistent lineage context at replay row {expected_line}")
    context = NormalizationContext.model_validate(lineage[0].context)
    return NormalizationResult(
        ok=True,
        parser_id=parser_id,
        raw=expected_raw,
        context=context,
        captures={},
        normalized=normalized,
        lineage=lineage,
        unused_captures=unused,
        errors=[],
        parser_trace=[],
    )


def load_bundle() -> Bundle:
    require(UPSTREAM_MANIFEST.is_file(), f"Missing normalization manifest: {UPSTREAM_MANIFEST}")
    upstream = read_json(UPSTREAM_MANIFEST)
    require(upstream.get("parser_release") == 1, "This acceptance requires parser release 1")
    require(upstream.get("normalization_release") == 1, "This acceptance requires normalization release 1")
    require(upstream.get("replay_lines") == REQUIRED_REPLAY_ROWS, "Unexpected replay corpus size")
    require(upstream.get("replay_not_in_parser_evidence") is True, "Upstream parser-evidence disjointness is not asserted")
    require(upstream.get("replay_not_in_inspect_parser_payload") is True, "Upstream inspect disjointness is not asserted")
    parser_ids = upstream.get("expected_parser_ids")
    require(isinstance(parser_ids, list) and len(parser_ids) == 11, "Expected exactly 11 parser ids")
    require(len(set(parser_ids)) == 11 and all(isinstance(item, str) and item for item in parser_ids), "Invalid parser ids")
    corpus, replay_lines = _validate_corpus(upstream)

    replay_payloads = [json.loads(line) for line in REPLAY_JSONL.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = [
        _normalization_result(payload, index, replay_lines[index - 1])
        for index, payload in enumerate(replay_payloads, start=1)
    ]
    rows = [ReplayRow(line=index, result=result) for index, result in enumerate(rows, start=1)]
    by_parser: dict[str, list[ReplayRow]] = {parser_id: [] for parser_id in parser_ids}
    for row in rows:
        require(row.parser_id in by_parser, f"Unexpected replay parser at line {row.line}: {row.parser_id}")
        by_parser[row.parser_id].append(row)
    require(all(by_parser[parser_id] for parser_id in parser_ids), "At least one expected parser has no replay rows")
    require({row.parser_id for row in rows} == set(parser_ids), "Replay parser coverage mismatch")

    latest_fields: dict[str, tuple[tuple[str, int], FieldDefinition]] = {}
    field_sources: dict[str, dict[str, str]] = {}
    inspections: dict[str, dict[str, Any]] = {}
    local_upsert_counts: dict[str, int] = {}
    replay_raws = {row.raw for row in rows}
    sequence = 0
    for parser_id in parser_ids:
        trace_path = UPSTREAM_TRACES / f"{parser_id}.trace.jsonl"
        require(trace_path.is_file(), f"Missing normalization trace: {trace_path}")
        trace = _tool_trace(trace_path)
        inspected = _inspect_parser(trace, parser_id)
        inspections[parser_id] = inspected
        require(inspected.get("parser_release") == upstream["parser_release"], f"Parser release mismatch for {parser_id}")
        serialized_inspection = json.dumps(inspected, ensure_ascii=False)
        leaked = next((raw for raw in replay_raws if raw in serialized_inspection), None)
        require(leaked is None, f"Replay RAW leaked into inspect_parser payload for {parser_id}")
        upserts = _upserts(trace)
        local_upsert_counts[parser_id] = len(upserts)
        for event in upserts:
            arguments = event.get("arguments")
            definitions = arguments.get("definitions") if isinstance(arguments, dict) else None
            fields = definitions.get("normalization_fields", []) if isinstance(definitions, dict) else None
            require(isinstance(fields, list), f"Malformed upsert_definitions for {parser_id}")
            for raw_field in fields:
                sequence += 1
                field = FieldDefinition.model_validate(raw_field).identified()
                marker = (str(event.get("at", "")), sequence)
                previous = latest_fields.get(field.name)
                if previous is None or marker > previous[0]:
                    latest_fields[field.name] = (marker, field)
                    field_sources[field.name] = {
                        "source_parser_id": parser_id,
                        "trace_event_at": marker[0],
                    }

    # Several parsers only call upsert_profile and reuse fields. The final registry is
    # therefore the latest traced version of each field, not a lineage-inferred schema.
    fields = [latest_fields[name][1] for name in sorted(latest_fields)]
    used_fields = {name for row in rows for name in row.result.normalized}
    missing = sorted(used_fields.difference(latest_fields))
    require(not missing, f"Normalized fields missing from all upsert_definitions artifacts: {missing}")

    unused_reasons_payload = read_json(UNUSED_REASONS)
    require(set(unused_reasons_payload) == set(parser_ids), "Unused-capture reasons parser coverage mismatch")
    unused_reasons: dict[str, dict[str, str]] = {}
    for parser_id in parser_ids:
        reasons = unused_reasons_payload[parser_id]
        require(isinstance(reasons, dict), f"Malformed unused-capture reasons for {parser_id}")
        require(
            all(isinstance(name, str) and isinstance(reason, str) and reason.strip() for name, reason in reasons.items()),
            f"Blank unused-capture reason for {parser_id}",
        )
        required_reasons = {name for row in by_parser[parser_id] for name in row.result.unused_captures}
        require(required_reasons <= set(reasons), f"Missing unused-capture reasons for {parser_id}: {required_reasons - set(reasons)}")
        unused_reasons[parser_id] = reasons

    bundle = Bundle(
        upstream=upstream,
        parser_ids=parser_ids,
        fields=fields,
        field_sources=field_sources,
        parser_inputs={},
        rows=rows,
        by_parser=by_parser,
        unused_reasons=unused_reasons,
        corpus=corpus,
    )
    parser_inputs: dict[str, ParserInput] = {}
    for parser_id in parser_ids:
        first = by_parser[parser_id][0]
        inspected = inspections[parser_id]
        parser = inspected["parser"]
        built = build_observation(
            first.result,
            parser_description=parser["description"],
            family=parser["family"],
            parser_release=upstream["parser_release"],
            normalization_release=upstream["normalization_release"],
            field_metadata=fields,
            unused_capture_reasons=unused_reasons[parser_id],
        )
        require(built.ok and built.observation is not None, {parser_id: built.errors})
        observation = built.observation
        metadata = [field for field in fields if field.name in first.result.normalized]
        require(
            {field.name for field in metadata} == set(first.result.normalized),
            f"Incomplete first-observation metadata for {parser_id}",
        )
        inspection = {
            "ok": True,
            "errors": [],
            "normalization": first.result.model_dump(mode="json"),
            "parser": {
                "parser_id": parser_id,
                "family": parser["family"],
                "description": parser["description"],
                "parser_release": upstream["parser_release"],
                "normalization_release": upstream["normalization_release"],
            },
            "field_metadata": [field.model_dump(mode="json") for field in metadata],
            "observation": observation.model_dump(mode="json"),
        }
        parser_inputs[parser_id] = ParserInput(
            parser_id=parser_id,
            family=parser["family"],
            description=parser["description"],
            parser_release=upstream["parser_release"],
            normalization_release=upstream["normalization_release"],
            first_line=first.line,
            inspection=inspection,
            local_upsert_count=local_upsert_counts[parser_id],
        )
    bundle.parser_inputs = parser_inputs

    # Validate every replay observation during metadata-only mode too. No typed result
    # or observation is deferred to the live LLM phase.
    for row in rows:
        observation = bundle.observation(row)
        require(observation.raw_evidence == row.raw, f"Observation RAW mismatch at line {row.line}")
        require(observation.parser.parser_id == row.parser_id, f"Observation parser mismatch at line {row.line}")
        require(
            observation.parser.parser_release == upstream["parser_release"]
            and observation.parser.normalization_release == upstream["normalization_release"],
            f"Observation release mismatch at line {row.line}",
        )
    return bundle


def _input_summary(bundle: Bundle) -> list[dict[str, Any]]:
    return [
        {
            "parser_id": parser_id,
            "family": bundle.parser_inputs[parser_id].family,
            "description": bounded_text(bundle.parser_inputs[parser_id].description, 240),
            "first_replay_line": bundle.parser_inputs[parser_id].first_line,
            "first_raw_sha256": sha256_text(bundle.by_parser[parser_id][0].raw),
            "replay_rows": len(bundle.by_parser[parser_id]),
            "normalized_fields": len(bundle.by_parser[parser_id][0].result.normalized),
            "local_upsert_definitions_calls": bundle.parser_inputs[parser_id].local_upsert_count,
        }
        for parser_id in bundle.parser_ids
    ]


def _base_manifest(bundle: Bundle, mode: str) -> dict[str, Any]:
    upstream = bundle.upstream
    return {
        "schema_version": 1,
        "mode": mode,
        "ok": False,
        "status": "metadata_validated",
        "expected_parser_ids": bundle.parser_ids,
        "rows": {
            "normalization_research": upstream["research_lines"],
            "taxonomy_research_observations": len(bundle.parser_ids),
            "replay": len(bundle.rows),
        },
        "corpus": bundle.corpus,
        "upstream_manifest": {
            "path": str(UPSTREAM_MANIFEST),
            "sha256": sha256_file(UPSTREAM_MANIFEST),
        },
        "normalized_field_registry": {
            "count": len(bundle.fields),
            "content_sha256": canonical_hash([field.model_dump(mode="json") for field in bundle.fields]),
            "latest_upsert_sources": bundle.field_sources,
        },
        "releases": {
            "parser": {
                "version": upstream["parser_release"],
                "content_hash": upstream["parser_content_hash"],
            },
            "normalization": {
                "version": upstream["normalization_release"],
                "content_hash": upstream["normalization_content_hash"],
            },
            "taxonomy": {
                "base_version": 0,
                "base_content_hash": None,
                "draft_content_hash": None,
                "active_version": None,
                "active_content_hash": None,
            },
        },
        "research": {
            "one_first_observation_per_parser": True,
            "observation_lines": {
                parser_id: bundle.parser_inputs[parser_id].first_line for parser_id in bundle.parser_ids
            },
            "observation_raw_sha256": {
                parser_id: sha256_text(bundle.by_parser[parser_id][0].raw) for parser_id in bundle.parser_ids
            },
            "upstream_research_replay_disjoint": True,
            "replay_raw_in_upstream_inspect_parser": False,
            "additional_replay_raw_allowed": False,
        },
        "artifacts": {},
    }


def _write_initial(summary: dict[str, Any], manifest: dict[str, Any]) -> None:
    write_json(INITIAL_SUMMARY, summary)
    write_json(ACCEPTANCE_MANIFEST, manifest)


def _result_summary(result: dict[str, Any], trace: dict[str, Any], definition: MappingDefinition | None) -> dict[str, Any]:
    case = result.get("case") or {}
    submitted = case.get("form", {}).get("submitted_result") or {}
    preview = result.get("preview") or {}
    response = result.get("response") or {}
    return {
        "ok": result.get("ok"),
        "error": result.get("error"),
        "run_id": result.get("run_id"),
        "research_id": result.get("research_id"),
        "case_id": case.get("case_id"),
        "case_status": case.get("status"),
        "case_research_id": case.get("research_id"),
        "verdict": submitted.get("verdict"),
        "response_decision": response.get("decision"),
        "state_hash": submitted.get("state_hash"),
        "validation": result.get("validation"),
        "preview": {
            "ok": preview.get("ok"),
            "errors": preview.get("errors"),
            "event_fields": len(preview.get("event") or {}),
            "lineage_fields": len(preview.get("lineage") or []),
            "unmapped_normalized": preview.get("unmapped_normalized"),
        },
        "definition": None
        if definition is None
        else {
            "rules": len(definition.mappings),
            "evidence": len(definition.evidence),
            "targets": [rule.target for rule in definition.mappings],
            "unused_normalized_reasons": sorted(definition.unused_normalized_reasons),
        },
        "model_metrics": result.get("model_metrics"),
        "trace": trace,
    }


def _validate_research_result(
    service: ArtifactTaxonomyService,
    bundle: Bundle,
    parser_id: str,
    result: dict[str, Any],
) -> tuple[TaxonomySnapshot, MappingDefinition]:
    require(result.get("ok") is True, {parser_id: result.get("error"), "message": result.get("message")})
    case = result.get("case")
    require(isinstance(case, dict), f"Missing case for {parser_id}")
    require(case.get("status") == "submitted", f"Case is not submitted for {parser_id}")
    require(case.get("parser_id") == parser_id, f"Case parser mismatch for {parser_id}")
    research_id = result.get("research_id")
    require(isinstance(research_id, int), f"Missing research id for {parser_id}")
    require(case.get("research_id") == research_id, f"Case/research id mismatch for {parser_id}")
    research = service.research(research_id)
    require(research is not None, f"Missing durable research {research_id} for {parser_id}")
    require(research.get("case_id") == case.get("case_id"), f"Research/case id mismatch for {parser_id}")
    require(research.get("run_id") == result.get("run_id"), f"Research/run id mismatch for {parser_id}")
    require(research.get("parser_id") == parser_id, f"Research parser mismatch for {parser_id}")
    require(research.get("status") == "completed", f"Research is not completed for {parser_id}")
    research_response = research.get("response") or {}
    require(research_response.get("research_id") == research_id, f"Research response id mismatch for {parser_id}")
    require(research_response.get("run_id") == result.get("run_id"), f"Research response run mismatch for {parser_id}")
    require(
        (research_response.get("case") or {}).get("case_id") == case.get("case_id"),
        f"Research response case mismatch for {parser_id}",
    )
    require(research.get("draft_id") is None, f"Agent unexpectedly saved a draft for {parser_id}")
    require("draft" not in result and "publish" not in result, f"Agent persistence flags were not isolated for {parser_id}")

    submitted = case.get("form", {}).get("submitted_result")
    require(isinstance(submitted, dict), f"Missing submitted case result for {parser_id}")
    require(submitted.get("verdict") == "new_mapping", f"Expected code-derived new_mapping for {parser_id}")
    require(submitted.get("draft_id") is None, f"Unexpected submitted draft id for {parser_id}")
    response = result.get("response") or {}
    require(response.get("decision") == "new_mapping", f"Response decision mismatch for {parser_id}")
    require(response.get("state_hash") == submitted.get("state_hash"), f"Response/case state mismatch for {parser_id}")

    work = result.get("work")
    require(isinstance(work, dict), f"Missing agent-local candidate for {parser_id}")
    candidate = TaxonomySnapshot.model_validate(work).identified()
    require(candidate.version == 0, f"Candidate is not version zero for {parser_id}")
    require(len(candidate.mappings) == 1, f"Expected one parser-local mapping for {parser_id}")
    definition = candidate.mappings[0]
    require(definition.parser_id == parser_id, f"Candidate mapping scope mismatch for {parser_id}")
    require(definition.normalization_release == bundle.upstream["normalization_release"], f"Mapping release mismatch for {parser_id}")
    require(candidate.content_hash == submitted.get("state_hash"), f"Candidate/case state mismatch for {parser_id}")
    require(result.get("validation", {}).get("ok") is True, f"Candidate validation failed for {parser_id}")
    require(result.get("validation", {}).get("state_hash") == candidate.content_hash, f"Validation hash mismatch for {parser_id}")
    require(result.get("preview", {}).get("ok") is True, f"Candidate preview failed for {parser_id}")

    first = bundle.by_parser[parser_id][0]
    observation = bundle.observation(first)
    replay_raws = {row.raw for row in bundle.rows}
    require(definition.evidence, f"No mapping evidence for {parser_id}")
    for evidence in definition.evidence:
        require(evidence.input.raw_evidence == first.raw, f"Evidence escaped the first observation for {parser_id}")
        require(
            evidence.input.raw_evidence not in replay_raws or evidence.input.raw_evidence == first.raw,
            f"Additional replay RAW appeared in evidence for {parser_id}",
        )
    require(any(evidence.input == observation for evidence in definition.evidence), f"No exact artifact evidence for {parser_id}")
    allowed_sources = {name for row in bundle.by_parser[parser_id] for name in row.result.normalized}
    mapping_sources = {rule.source for rule in definition.mappings if rule.source_kind == "normalized_field"}
    require(mapping_sources <= allowed_sources, f"Unknown normalized mapping sources for {parser_id}: {mapping_sources - allowed_sources}")

    derived = TaxonomyCaseService(service).derive_verdict(
        case,
        candidate=candidate,
        observation=observation,
        validation=result["validation"],
        preview=result["preview"],
    )
    require(derived.get("verdict") == "new_mapping", f"Independent verdict derivation failed for {parser_id}: {derived}")
    require(derived.get("state_hash") == submitted.get("state_hash"), f"Derived/submitted hash mismatch for {parser_id}")
    return candidate, definition


def _full_candidate_validation(
    bundle: Bundle,
    candidate: TaxonomySnapshot,
) -> dict[str, Any]:
    require(candidate.version == 0, "Aggregate draft must have version zero")
    require(len(candidate.mappings) == len(bundle.parser_ids), "Aggregate draft does not contain all mappings")
    require(
        {definition.parser_id for definition in candidate.mappings} == set(bundle.parser_ids),
        "Aggregate draft parser coverage mismatch",
    )
    per_parser: dict[str, Any] = {}
    all_issues: list[str] = []
    for definition in candidate.mappings:
        normalized_fields = {
            name for row in bundle.by_parser[definition.parser_id] for name in row.result.normalized
        }
        issues = validate_mapping(definition, candidate, normalized_fields)
        per_parser[definition.parser_id] = {
            "ok": not issues,
            "issues": issues,
            "rules": len(definition.mappings),
            "evidence": len(definition.evidence),
        }
        all_issues.extend(f"{definition.parser_id}:{issue}" for issue in issues)
    return {
        "ok": not all_issues,
        "state_hash": candidate.content_hash,
        "mappings": len(candidate.mappings),
        "evidence": sum(len(definition.evidence) for definition in candidate.mappings),
        "issues": all_issues,
        "per_parser": per_parser,
    }


def _write_draft(
    candidate: TaxonomySnapshot,
    validation: dict[str, Any],
    saved: dict[str, Any] | None = None,
    published: dict[str, Any] | None = None,
) -> None:
    write_json(DRAFT, {
        "snapshot": candidate.model_dump(mode="json"),
        "validation": validation,
        "save_result": saved,
        "publish_result": published,
    })


def _release_summary(active: TaxonomySnapshot) -> dict[str, Any]:
    return {
        "version": active.version,
        "content_hash": active.content_hash,
        "taxonomy": active.taxonomy,
        "mappings": len(active.mappings),
        "evidence": sum(len(definition.evidence) for definition in active.mappings),
        "fields": len(active.fields),
        "values": len(active.values),
        "categories": len(active.categories),
    }


def _validate_replay_identities(
    bundle: Bundle,
    manifest: dict[str, Any],
    active: TaxonomySnapshot,
) -> None:
    # Re-read and re-hash all corpus inputs immediately before deterministic replay.
    require(
        sha256_file(UPSTREAM_MANIFEST) == manifest["upstream_manifest"]["sha256"],
        "Upstream manifest identity changed before replay",
    )
    require(read_json(UPSTREAM_MANIFEST) == bundle.upstream, "Upstream manifest content changed before replay")
    current_corpus, replay_lines = _validate_corpus(bundle.upstream)
    require(current_corpus == manifest["corpus"], "Corpus identities changed before replay")
    require(
        canonical_hash([field.model_dump(mode="json") for field in bundle.fields])
        == manifest["normalized_field_registry"]["content_sha256"],
        "Normalized field registry identity changed before replay",
    )
    require(len(replay_lines) == len(bundle.rows) == REQUIRED_REPLAY_ROWS, "Replay row count changed")
    require([row.raw for row in bundle.rows] == replay_lines, "Replay RAW order/content changed")
    require(
        bundle.upstream["parser_release"] == manifest["releases"]["parser"]["version"]
        and bundle.upstream["parser_content_hash"] == manifest["releases"]["parser"]["content_hash"],
        "Parser release identity changed before replay",
    )
    require(
        bundle.upstream["normalization_release"] == manifest["releases"]["normalization"]["version"]
        and bundle.upstream["normalization_content_hash"]
        == manifest["releases"]["normalization"]["content_hash"],
        "Normalization release identity changed before replay",
    )
    taxonomy_identity = manifest["releases"]["taxonomy"]
    require(active.version == taxonomy_identity["active_version"] == 1, "Active taxonomy release is not version 1")
    require(active.content_hash == taxonomy_identity["active_content_hash"], "Active taxonomy hash mismatch")
    require(active.content_hash == taxonomy_identity["draft_content_hash"], "Draft/active taxonomy hash mismatch")
    require(active.compute_content_hash() == active.content_hash, "Active taxonomy content hash is not canonical")
    require(len(active.mappings) == len(bundle.parser_ids), "Active taxonomy mapping count mismatch")
    for row in bundle.rows:
        observation = bundle.observation(row)
        require(observation.parser.parser_release == manifest["releases"]["parser"]["version"], "Replay parser release mismatch")
        require(
            observation.parser.normalization_release == manifest["releases"]["normalization"]["version"],
            "Replay normalization release mismatch",
        )


def _mapping_lookup(active: TaxonomySnapshot, bundle: Bundle) -> dict[str, MappingDefinition]:
    mappings: dict[str, MappingDefinition] = {}
    for parser_id in bundle.parser_ids:
        candidates = [
            definition
            for definition in active.mappings
            if definition.parser_id == parser_id
            and definition.normalization_release == bundle.upstream["normalization_release"]
        ]
        require(len(candidates) == 1, f"Expected one active mapping for {parser_id}")
        mappings[parser_id] = candidates[0]
    return mappings


def deterministic_replay(
    service: ArtifactTaxonomyService,
    bundle: Bundle,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    active = service.load_active()
    _validate_replay_identities(bundle, manifest, active)
    mappings = _mapping_lookup(active, bundle)
    required = {field.name for field in active.fields if field.required}
    automatic = {field.name for field in active.fields if field.automatic}
    parser_counts: Counter[str] = Counter()
    failures: list[dict[str, Any]] = []
    accepted = 0
    deterministic = 0
    result_digests: list[str] = []

    with ACCEPTANCE_REPLAY.open("w", encoding="utf-8", newline="\n") as stream:
        for row in bundle.rows:
            observation = bundle.observation(row)
            first = apply_mapping(mappings[row.parser_id], active, observation)
            second_observation = bundle.observation(row)
            second = apply_mapping(mappings[row.parser_id], active, second_observation)
            first_payload = first.model_dump(mode="json")
            second_payload = second.model_dump(mode="json")
            same = first_payload == second_payload
            issues: list[str] = []
            if not first.ok:
                issues.append("mapping_not_ok")
            if not same:
                issues.append("nondeterministic_second_pass")
            missing_required = sorted(
                name for name in required if name not in first.event or first.event[name] is None or first.event[name] == ""
            )
            if missing_required:
                issues.extend(f"missing_required_field:{name}" for name in missing_required)
            automatic_present = sorted(automatic.intersection(first.event))
            if automatic_present:
                issues.extend(f"automatic_field_forbidden:{name}" for name in automatic_present)
            lineage_fields = [item.field for item in first.lineage]
            if len(lineage_fields) != len(first.event) or set(lineage_fields) != set(first.event):
                issues.append("lineage_keys_do_not_equal_event_keys")
            parser_counts[row.parser_id] += 1
            deterministic += int(same)
            accepted += int(not issues)
            if issues:
                failures.append({
                    "line": row.line,
                    "parser_id": row.parser_id,
                    "acceptance_errors": issues,
                    "mapping_errors": first.errors,
                })
            digest = sha256_text(json.dumps(first_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            result_digests.append(digest)
            record = {
                "line": row.line,
                "parser_id": row.parser_id,
                "raw_sha256": sha256_text(row.raw),
                "ok": not issues,
                "event": first.event,
                "lineage": [item.model_dump(mode="json") for item in first.lineage],
                "errors": first.errors,
                "unmapped_normalized": first.unmapped_normalized,
                "acceptance_errors": issues,
                "deterministic_second_pass": same,
                "result_sha256": digest,
            }
            stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    feedback = service.feedback("open")
    summary = {
        "ok": accepted == len(bundle.rows) and deterministic == len(bundle.rows) and feedback.get("total") == 0,
        "mode": "deterministic_replay",
        "normalization_research_calls": 0,
        "llm_calls": 0,
        "rows": len(bundle.rows),
        "accepted": accepted,
        "failed": len(bundle.rows) - accepted,
        "deterministic_second_pass": deterministic,
        "parser_counts": dict(sorted(parser_counts.items())),
        "parser_ids": sorted(parser_counts),
        "required_fields": sorted(required),
        "automatic_fields_checked": len(automatic),
        "release": _release_summary(active),
        "release_hashes_validated": True,
        "corpus_hashes_validated": True,
        "replay_jsonl_sha256": sha256_file(ACCEPTANCE_REPLAY),
        "replay_results_sha256": sha256_text("\n".join(result_digests)),
        "open_feedback": bounded_feedback(feedback),
        "failures": failures[:MAX_FAILURES],
        "failures_truncated": max(0, len(failures) - MAX_FAILURES),
    }
    write_json(REPLAY_SUMMARY, summary)
    manifest["artifacts"]["replay.jsonl"] = {
        "path": str(ACCEPTANCE_REPLAY),
        "sha256": summary["replay_jsonl_sha256"],
        "lines": len(bundle.rows),
    }
    manifest["artifacts"]["replay.summary.json"] = {
        "path": str(REPLAY_SUMMARY),
        "sha256": sha256_file(REPLAY_SUMMARY),
    }
    manifest["replay"] = {
        "accepted": accepted,
        "deterministic": deterministic,
        "results_sha256": summary["replay_results_sha256"],
        "open_feedback": feedback.get("total"),
    }
    manifest["ok"] = summary["ok"]
    manifest["status"] = "accepted" if summary["ok"] else "replay_failed"
    write_json(ACCEPTANCE_MANIFEST, manifest)
    require(parser_counts == Counter({parser_id: len(bundle.by_parser[parser_id]) for parser_id in bundle.parser_ids}), "Replay parser counts mismatch")
    require(set(parser_counts) == set(bundle.parser_ids), "Replay did not cover all 11 parser ids")
    require(accepted == len(bundle.rows), f"Deterministic replay failures: {failures[:MAX_FAILURES]}")
    require(deterministic == len(bundle.rows), "Second-pass replay was not deterministic")
    require(feedback.get("total") == 0, f"Open taxonomy feedback: {bounded_feedback(feedback)}")
    return summary


def _accepted_definition_from_trace(bundle: Bundle, parser_id: str, base: TaxonomySnapshot) -> MappingDefinition | None:
    path = TRACES / f"{parser_id}.trace.jsonl"
    if not path.exists():
        return None
    events = _tool_trace(path)
    completed = any(event.get("event") == "trace_end" and event.get("ok") is True for event in events)
    research_finished = any(event.get("event") == "research_finish" and event.get("ok") is True for event in events)
    if not completed or not research_finished:
        return None
    normalized_fields = {name for row in bundle.by_parser[parser_id] for name in row.result.normalized}
    mapping_calls = [
        event for event in events
        if event.get("event") == "tool_call" and event.get("name") == "upsert_mapping"
    ]
    for event in reversed(mapping_calls):
        definition = MappingDefinition.model_validate(event["arguments"]["mapping"])
        if not validate_mapping(definition, base, normalized_fields):
            return definition
    return None


@contextmanager
def _temporary_taxonomy_database():
    from taxonomy_agent.storage.db import engine_for

    with TemporaryDirectory(prefix="taxonomy-cisco-acceptance-db-", dir=TMP) as temporary:
        database = Path(temporary) / "acceptance.sqlite3"
        url = f"sqlite:///{database.as_posix()}"
        os.environ["TAXONOMY_DATABASE_URL"] = url
        try:
            yield database
        finally:
            # SQLAlchemy pools keep SQLite handles open on Windows; close them
            # before TemporaryDirectory removes the isolated database file.
            engine_for(url).dispose()


def run_live(bundle: Bundle, initial: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    load_dotenv(ROOT.parent / "parser_agent" / ".env")
    os.environ.pop("TAXONOMY_SEMANTIC_MODE", None)
    os.environ.pop("PARSER_SEMANTIC_MODE", None)
    from taxonomy_agent import agent

    resume = bool(manifest.get("resume"))
    with _temporary_taxonomy_database():
        service = ArtifactTaxonomyService(bundle)
        base = service.load_active()
        require(base.version == 0 and not base.mappings, "Isolated taxonomy must start at the empty version-zero seed")
        manifest["releases"]["taxonomy"]["base_content_hash"] = base.content_hash
        manifest["database"] = {
            "kind": "temporary_isolated_sqlite",
            "postgres_used": False,
            "persistent_copy_retained": False,
        }
        initial["base_release"] = _release_summary(base)
        previous_results = initial.get("results", {}) if resume else {}
        definitions: dict[str, MappingDefinition] = {
            parser_id: MappingDefinition.model_validate(item["definition"])
            for parser_id, item in previous_results.items()
            if item.get("verdict") == "new_mapping" and item.get("definition", {}).get("mappings")
        }
        if resume and not definitions:
            for parser_id in bundle.parser_ids:
                restored = _accepted_definition_from_trace(bundle, parser_id, base)
                if restored is not None:
                    definitions[parser_id] = restored
        if resume:
            require(definitions, "Resume requested but no accepted mappings were found")
        initial["results"] = previous_results
        initial["completed_cases"] = len(initial["results"])
        initial["accepted_mappings"] = len(definitions)
        _write_initial(initial, manifest)

        for parser_id in bundle.parser_ids:
            if parser_id in definitions:
                continue
            first = bundle.by_parser[parser_id][0]
            trace_path = TRACES / f"{parser_id}.trace.jsonl"
            trace_path.unlink(missing_ok=True)
            result: dict[str, Any] = {}
            trace_summary: dict[str, Any] = {}
            definition: MappingDefinition | None = None
            try:
                with TrajectoryRecorder(trace_path, {
                    "acceptance": "taxonomy_cisco_mapping",
                    "parser_id": parser_id,
                    "replay_line": first.line,
                    "raw_sha256": sha256_text(first.raw),
                }) as trajectory:
                    result = agent.suggest(
                        service,
                        parser_id,
                        first.raw,
                        context=first.result.context.model_dump(mode="json"),
                        create_case=True,
                        allow_save=False,
                        allow_publish=False,
                        trajectory=trajectory,
                        recursion_limit=140,
                    )
                    trace_summary = trajectory.summary()
                _, definition = _validate_research_result(service, bundle, parser_id, result)
                definitions[parser_id] = definition
            finally:
                initial["results"][parser_id] = _result_summary(result, trace_summary, definition)
                initial["completed_cases"] = len(initial["results"])
                initial["accepted_mappings"] = len(definitions)
                manifest["artifacts"][f"traces/{parser_id}.trace.jsonl"] = {
                    "path": str(trace_path),
                    "sha256": sha256_file(trace_path) if trace_path.exists() else None,
                }
                _write_initial(initial, manifest)
            require(service.load_active().version == 0, f"Research changed active release for {parser_id}")
            require(service.drafts().get("total") == 0, f"Research saved a draft for {parser_id}")

        require(set(definitions) == set(bundle.parser_ids), "Not all mapping cases completed")
        repairs = []
        severity_importance = {
            "emergency": "high",
            "alert": "high",
            "critical": "high",
            "error": "medium",
            "warning": "medium",
            "notice": "low",
            "informational": "low",
            "debug": "info",
        }
        for parser_id, definition in list(definitions.items()):
            for index, rule in enumerate(definition.mappings):
                if rule.target == "importance" and rule.source == "event_severity_name" and rule.value_map is not None:
                    if rule.value_map == severity_importance:
                        continue
                    updated_rules = list(definition.mappings)
                    updated_rules[index] = rule.model_copy(update={"value_map": severity_importance})
                    updated_definition = definition.model_copy(update={"mappings": updated_rules})
                    updated_evidence = [
                        case.model_copy(update={"expected_event": apply_mapping(updated_definition, base, case.input).event})
                        for case in updated_definition.evidence
                    ]
                    updated_definition = updated_definition.model_copy(update={"evidence": updated_evidence})
                    repairs.append({
                        "parser_id": parser_id,
                        "target": "importance",
                        "reason": "Complete all eight severity labels and align warning/error with R028 severity semantics",
                        "previous_value_map": rule.value_map,
                        "value_map": severity_importance,
                    })
                    definitions[parser_id] = updated_definition
        if repairs:
            manifest["controller_repairs"] = repairs
        candidate = base.model_copy(update={
            "version": 0,
            "mappings": [definitions[parser_id] for parser_id in bundle.parser_ids],
            "content_hash": "",
        }).identified()
        validation = _full_candidate_validation(bundle, candidate)
        initial["aggregate_validation"] = validation
        initial["open_feedback"] = bounded_feedback(service.feedback("open"))
        initial["ok"] = validation["ok"] and initial["open_feedback"]["total"] == 0
        initial["status"] = "all_cases_validated" if initial["ok"] else "initial_validation_failed"
        manifest["releases"]["taxonomy"]["draft_content_hash"] = candidate.content_hash
        manifest["initial"] = {
            "cases": len(initial["results"]),
            "submitted_new_mapping": sum(
                item.get("verdict") == "new_mapping" for item in initial["results"].values()
            ),
            "aggregate_validation_ok": validation["ok"],
        }
        _write_initial(initial, manifest)
        _write_draft(candidate, validation)
        manifest["artifacts"]["draft.json"] = {"path": str(DRAFT), "sha256": sha256_file(DRAFT)}
        write_json(ACCEPTANCE_MANIFEST, manifest)
        require(validation["ok"], f"Aggregate candidate validation failed: {validation['issues']}")
        require(initial["open_feedback"]["total"] == 0, f"Open feedback before save: {initial['open_feedback']}")

        saved = service.save_draft(
            candidate,
            normalization_release=bundle.upstream["normalization_release"],
            base_release=base.version,
        )
        _write_draft(candidate, validation, saved=saved)
        manifest["artifacts"]["draft.json"]["sha256"] = sha256_file(DRAFT)
        write_json(ACCEPTANCE_MANIFEST, manifest)
        require(saved.get("ok") and saved.get("draft_id"), f"Aggregate draft save failed: {saved}")
        drafts = service.drafts()
        require(drafts.get("total") == 1, f"Controller must save exactly one draft: {drafts}")
        stored = service.get_draft(saved["draft_id"])
        require(stored is not None and stored["status"] == "draft", "Saved aggregate draft is unavailable")
        require(stored["snapshot"].content_hash == candidate.content_hash, "Saved draft content changed")

        published = service.publish_draft(saved["draft_id"])
        _write_draft(candidate, validation, saved=saved, published=published)
        manifest["artifacts"]["draft.json"]["sha256"] = sha256_file(DRAFT)
        write_json(ACCEPTANCE_MANIFEST, manifest)
        require(published.get("ok") is True, f"Aggregate publication failed: {published}")
        require(published.get("version") == 1 and published.get("status") == "published", f"Unexpected publication: {published}")
        active = service.load_active()
        require(active.version == 1, "Active taxonomy release is not 1")
        require(active.content_hash == candidate.content_hash, "Published content differs from aggregate draft")
        require(len(active.mappings) == len(bundle.parser_ids), "Published mapping count mismatch")
        require({item.parser_id for item in active.mappings} == set(bundle.parser_ids), "Published parser coverage mismatch")
        releases = service.releases()
        require(releases.get("total") == 2, f"Expected seed plus exactly one published release: {releases}")
        stored = service.get_draft(saved["draft_id"])
        require(stored is not None and stored["status"] == "published", "Draft was not marked published")
        manifest["releases"]["taxonomy"]["active_version"] = active.version
        manifest["releases"]["taxonomy"]["active_content_hash"] = active.content_hash
        manifest["publication"] = {
            "draft_id": saved["draft_id"],
            "save_calls": 1,
            "publish_calls": 1,
            "release": _release_summary(active),
        }
        initial["publication"] = manifest["publication"]
        initial["status"] = "published"
        _write_initial(initial, manifest)
        return deterministic_replay(service, bundle, manifest)


def _prepare_output(live: bool) -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    TRACES.mkdir(parents=True, exist_ok=True)
    if live:
        for path in (INITIAL_SUMMARY, REPLAY_SUMMARY, ACCEPTANCE_REPLAY, ACCEPTANCE_MANIFEST, DRAFT):
            path.unlink(missing_ok=True)
        for path in TRACES.glob("*.trace.jsonl"):
            path.unlink()


def _console_summary(mode: str, initial: dict[str, Any], replay: dict[str, Any] | None = None) -> dict[str, Any]:
    summary = {
        "ok": initial.get("ok") if replay is None else replay.get("ok"),
        "mode": mode,
        "parsers": len(initial.get("inputs", [])),
        "replay_rows": initial.get("replay_rows"),
        "normalized_fields": initial.get("normalized_fields"),
        "research_observations": len(initial.get("results") or initial.get("inputs", [])),
        "output": str(OUTPUT),
    }
    if replay is not None:
        summary.update({
            "accepted": replay.get("accepted"),
            "deterministic_second_pass": replay.get("deterministic_second_pass"),
            "llm_calls_during_replay": replay.get("llm_calls"),
            "failures": replay.get("failures", [])[:5],
        })
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--metadata-only", action="store_true", help="Validate all reconstructed inputs without LLM or DB")
    mode.add_argument("--live", action="store_true", help="Run 11 live mapping cases, publish once, and replay")
    parser.add_argument("--resume", action="store_true", help="Keep accepted mappings and continue pending cases")
    args = parser.parse_args()
    live = bool(args.live)
    resume = bool(args.resume)
    require(not resume or live, "--resume requires --live")
    selected_mode = "live-resume" if resume else "live" if live else "metadata-only"
    _prepare_output(live and not resume)
    initial: dict[str, Any] = {
        "ok": False,
        "mode": selected_mode,
        "status": "loading_artifacts",
        "inputs": [],
        "results": {},
    }
    manifest: dict[str, Any] = {"ok": False, "mode": selected_mode, "status": "loading_artifacts"}
    replay: dict[str, Any] | None = None
    try:
        bundle = load_bundle()
        initial = {
            "ok": not live,
            "mode": selected_mode,
            "status": "metadata_validated",
            "parser_ids": bundle.parser_ids,
            "replay_rows": len(bundle.rows),
            "normalized_fields": len(bundle.fields),
            "normalization_research_replay_disjoint": True,
            "taxonomy_research_input": "one first replay observation per parser; no additional replay RAW",
            "inputs": _input_summary(bundle),
            "results": {},
            "open_feedback": {"total": 0, "items": []} if not live else None,
        }
        if resume:
            previous = read_json(INITIAL_SUMMARY)
            initial["results"] = previous.get("results", {})
        manifest = _base_manifest(bundle, selected_mode)
        manifest["resume"] = resume
        manifest["ok"] = not live
        if not live:
            manifest["status"] = "metadata_only_accepted"
        _write_initial(initial, manifest)
        if live:
            replay = run_live(bundle, initial, manifest)
        else:
            print(json.dumps(_console_summary(selected_mode, initial), ensure_ascii=False, indent=2))
            return
        initial["ok"] = replay["ok"]
        initial["status"] = "accepted" if replay["ok"] else "replay_failed"
        write_json(INITIAL_SUMMARY, initial)
        manifest["artifacts"]["initial.summary.json"] = {
            "path": str(INITIAL_SUMMARY),
            "sha256": sha256_file(INITIAL_SUMMARY),
        }
        write_json(ACCEPTANCE_MANIFEST, manifest)
        print(json.dumps(_console_summary(selected_mode, initial, replay), ensure_ascii=False, indent=2))
    except Exception as error:
        initial["ok"] = False
        initial["status"] = "failed"
        initial["error"] = {"type": type(error).__name__, "message": bounded_text(error, 2000)}
        manifest["ok"] = False
        manifest["status"] = "failed"
        manifest["error"] = initial["error"]
        _write_initial(initial, manifest)
        raise


if __name__ == "__main__":
    main()
