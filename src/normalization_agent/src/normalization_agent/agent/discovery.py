"""Discovery-стадия dream: LLM ищет доказанные семантические проблемы вObservations.

Observations строятся детерминированно (engine.normalize), модель только
объясняет находки в закрытой схеме DreamDiscoveryResponse; находки без
подтверждения наблюдениями отбрасываются, кандидаты дедуплицируются.
"""
from collections import defaultdict
import json

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from normalization_agent.domain.models.dream import DreamDiscoveryResponse
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.engine.normalize import normalize
from normalization_agent.services.maintenance import semantic_candidates
from agent_core.metrics import make_model_metrics, record_model_metrics
from agent_core.prompting import unwrap_json_fence
from agent_core.trajectory import TrajectoryRecorder
from parser_agent.domain import RegistrySnapshot


DISCOVERY_PROMPT = """You are the Discovery stage of Normalizer Dream.
Inspect the supplied normalized observations and identify only evidence-backed semantic problems: inconsistent values for the same concept, missing higher-level normalized concepts that are provable from captures, or contract ambiguity. Do not assume vendor semantics, do not propose Parser grammar changes, and do not request more fields just for quantity. Do not repeat issues already resolved in the observations.
Use semantic_value_drift for inconsistent values, missing_event_timestamp only when temporal captures exist without an absolute timestamp, and contract_issue for other problems. Return only a valid DreamDiscoveryResponse JSON object with concise English findings and concrete evidence."""


def semantic_observations(
    parser_snapshot: RegistrySnapshot,
    snapshot: NormalizationSnapshot,
    formula_executor=None,
) -> dict:
    field_types = {field.name: field.type for field in snapshot.normalization_fields}
    profiles = []
    for profile in snapshot.normalization_profiles:
        normalized_values = defaultdict(set)
        captures = set()
        for case in profile.evidence:
            result = normalize(
                parser_snapshot,
                snapshot,
                profile.parser_id,
                case.raw,
                case.context,
                formula_executor=formula_executor,
            )
            if not result.ok:
                continue
            captures.update(result.captures)
            for name, value in result.normalized.items():
                normalized_values[name].add(json.dumps(value, ensure_ascii=False, sort_keys=True))
        profiles.append({
            "parser_id": profile.parser_id,
            "captures": sorted(captures),
            "normalized": {
                name: {
                    "type": field_types.get(name),
                    "values": sorted(values)[:20],
                }
                for name, values in sorted(normalized_values.items())
            },
        })
    return {"release": snapshot.version, "profiles": profiles}


def _parse(
    model,
    observations: dict,
    metrics: dict,
    trajectory: TrajectoryRecorder | None = None,
) -> DreamDiscoveryResponse:
    schema = json.dumps(DreamDiscoveryResponse.model_json_schema(), ensure_ascii=False)
    messages = [
        SystemMessage(content=DISCOVERY_PROMPT + "\nResponse schema:\n" + schema),
        HumanMessage(content=json.dumps(observations, ensure_ascii=False)),
    ]
    if trajectory is not None:
        trajectory.record_message("system", messages[0])
        trajectory.record_message("model", messages[1])
    error = None
    for _ in range(3):
        response = model.invoke(messages)
        record_model_metrics(metrics, response)
        if trajectory is not None:
            trajectory.record_message("model", response)
        content = response.content if isinstance(response.content, str) else json.dumps(response.content, ensure_ascii=False)
        try:
            return DreamDiscoveryResponse.model_validate_json(unwrap_json_fence(content))
        except ValidationError as validation_error:
            error = validation_error
            recovery = HumanMessage(content=json.dumps({
                "ok": False,
                "error": "invalid_discovery_response",
                "details": json.loads(validation_error.json()),
            }, ensure_ascii=False))
            messages.append(recovery)
            if trajectory is not None:
                trajectory.record_message("model", recovery)
    raise ValueError(f"invalid_discovery_response:{error}")


def discover_semantic_issues(
    parser_snapshot: RegistrySnapshot,
    snapshot: NormalizationSnapshot,
    model=None,
    *,
    trajectory: TrajectoryRecorder | None = None,
    formula_executor=None,
) -> dict:
    metrics = make_model_metrics()
    observations = semantic_observations(parser_snapshot, snapshot, formula_executor=formula_executor)
    if model is None:
        from normalization_agent.agent.model import make_model
        model = make_model()
    try:
        response = _parse(model, observations, metrics, trajectory)
        candidates = []
        temporal_defaults = {
            candidate["parser_ids"][0]: candidate
            for candidate in semantic_candidates(parser_snapshot, snapshot, formula_executor=formula_executor)
            if candidate["kind"] == "missing_event_timestamp"
        }
        for finding in response.findings:
            if finding.kind == "missing_event_timestamp":
                parser_ids = [parser_id for parser_id in finding.parser_ids if parser_id in temporal_defaults]
                if not parser_ids:
                    continue
                for parser_id in parser_ids:
                    default = temporal_defaults[parser_id]
                    candidates.append({
                        **default,
                        "title": finding.summary,
                        "reason": "; ".join(finding.evidence),
                        "action": finding.action,
                    })
                continue
            if finding.kind == "semantic_value_drift":
                values = set()
                for profile in observations["profiles"]:
                    if profile["parser_id"] not in finding.parser_ids or finding.field not in profile["normalized"]:
                        continue
                    values.update(json.loads(value) for value in profile["normalized"][finding.field]["values"])
                if not any(value.lower() != value for value in values if isinstance(value, str)):
                    continue
                candidates.append({
                    "kind": finding.kind,
                    "title": finding.summary,
                    "entities": [finding.field],
                    "reason": "; ".join(finding.evidence),
                    "action": finding.action,
                    "parser_ids": finding.parser_ids,
                    "field": finding.field,
                    "canonical_form": finding.canonical_form or "lowercase",
                    "values": sorted(values),
                })
                continue
            candidates.append({
                "kind": "contract_issue",
                "title": finding.summary,
                "entities": [finding.field or finding.parser_ids[0]],
                "reason": "; ".join(finding.evidence),
                "action": finding.action,
                "parser_ids": finding.parser_ids,
                "field": finding.field,
            })
        return {"ok": True, "summary": response.summary, "candidates": candidates, **metrics}
    except Exception as error:
        return {"ok": False, "error": f"discovery_failed:{type(error).__name__}: {error}", "candidates": [], **metrics}


def merge_candidates(analysis: dict, discovered: list[dict]) -> None:
    candidates = [*analysis["candidates"], *discovered]
    unique = {}
    for candidate in candidates:
        key = (
            candidate["kind"],
            candidate.get("field", ""),
            tuple(candidate.get("parser_ids", [])),
            tuple(candidate.get("entities", [])),
        )
        unique[key] = candidate
    ordered = sorted(unique.values(), key=lambda item: (item["kind"], item["entities"], item["title"]))
    analysis["candidates"] = [
        {"candidate_id": f"NDREAM-{index:03d}", **candidate}
        for index, candidate in enumerate(ordered, 1)
    ]
    analysis["summary"]["candidates"] = len(ordered)
    analysis["summary"]["semantic_drift"] = sum(item["kind"] == "semantic_value_drift" for item in ordered)
    analysis["summary"]["temporal_gaps"] = sum(item["kind"] == "missing_event_timestamp" for item in ordered)
