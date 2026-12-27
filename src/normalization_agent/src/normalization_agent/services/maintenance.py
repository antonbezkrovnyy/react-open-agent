from collections import defaultdict
from itertools import combinations
from datetime import datetime
import json

from normalization_agent.engine.normalize import expand_profile_rules, normalize, run_transform
from normalization_agent.domain.models.registry import (
    ComponentBinding,
    EvidenceCase,
    FieldDefinition,
    FieldType,
    NormalizationComponent,
    NormalizationSnapshot,
    Rule,
    TransformDefinition,
    TransformExample,
    TransformNegativeExample,
)
from normalization_agent.engine.transforms import TRANSFORM_IMPLEMENTATIONS
from parser_agent.domain import RegistrySnapshot
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.domain.models.primitives import canonical_hash


def cached_normalize(parser_snapshot, snapshot, profile, case, cache: dict, formula_executor=None):
    key = (
        profile.parser_id,
        case.raw,
        json.dumps(case.context.model_dump(mode="json"), sort_keys=True),
    )
    if key not in cache:
        cache[key] = normalize(
            parser_snapshot,
            snapshot,
            profile.parser_id,
            case.raw,
            case.context,
            formula_executor=formula_executor,
        )
    return cache[key]


def semantic_candidates(
    parser_snapshot: RegistrySnapshot,
    snapshot: NormalizationSnapshot,
    evidence_results: dict | None = None,
    formula_executor=None,
) -> list[dict]:
    candidates = []
    evidence_results = evidence_results if evidence_results is not None else {}
    values = defaultdict(set)
    parser_values = defaultdict(set)
    field_types = {field.name: field.type for field in snapshot.normalization_fields}
    for profile in snapshot.normalization_profiles:
        has_timestamp = any(
            field_types.get(rule.field) == "timestamp"
            for rule in expand_profile_rules(snapshot, profile)[0]
        )
        temporal_sources = None
        for case in profile.evidence:
            result = cached_normalize(parser_snapshot, snapshot, profile, case, evidence_results, formula_executor=formula_executor)
            if not result.ok:
                continue
            for field, value in result.normalized.items():
                if isinstance(value, str):
                    values[field].add(value)
                    parser_values[field].add(profile.parser_id)
            sources = {
                name: f"$.{name}"
                for name in ("year", "month", "day", "time")
                if name in result.captures
            }
            if not all(name in sources for name in ("month", "day", "time")):
                continue
            if temporal_sources is None:
                temporal_sources = sources
        if not has_timestamp and temporal_sources is not None:
            candidate = {
                "kind": "missing_event_timestamp",
                "title": "Temporal captures are not combined into an absolute timestamp",
                "entities": [profile.parser_id],
                "reason": "The Parser output contract proves month/day/time captures, but no normalized timestamp field exists.",
                "action": "Apply timestamp_parts_v1 with multi-capture sources and explicit Evidence context through a validated draft.",
                "parser_ids": [profile.parser_id],
                "transform": "timestamp_parts_v1" if "timestamp_parts_v1" in TRANSFORM_IMPLEMENTATIONS else "",
                "sources": temporal_sources,
            }
            candidates.append(candidate)
    for field, field_values in values.items():
        by_lowercase = defaultdict(set)
        for value in field_values:
            by_lowercase[value.lower()].add(value)
        variants = sorted({variant for group in by_lowercase.values() for variant in group})
        if len(variants) > 1 and any(len(group) > 1 for group in by_lowercase.values()):
            candidates.append({
                "kind": "semantic_value_drift",
                "title": "Equivalent normalized values use different casing",
                "entities": [field],
                "reason": f"Values {variants} differ only by letter case and need one canonical form.",
                "action": "Research a reusable canonical lookup and update all affected profiles and Evidence.",
                "parser_ids": sorted(parser_values[field]),
                "field": field,
                "canonical_form": "lowercase",
                "values": variants,
            })
    return candidates


def compact_semantic_structures(
    parser_snapshot: RegistrySnapshot,
    snapshot: NormalizationSnapshot,
    candidates: list[dict],
    formula_executor=None,
) -> tuple[NormalizationSnapshot, dict]:
    fields = list(snapshot.normalization_fields)
    transforms = list(snapshot.transforms)

    def ensure_transform(name: str, implementation: str, input_type: FieldType, output_type: FieldType, positive: list[dict], negative: list[dict]):
        existing = next((item for item in transforms if item.implementation == implementation), None)
        if existing is not None:
            return existing
        created = TransformDefinition(
            name=name,
            description=f"Shared {implementation} normalization",
            description_en=f"Shared {implementation} normalization",
            input_type=input_type,
            output_type=output_type,
            implementation=implementation,
            positive_examples=[TransformExample.model_validate(item) for item in positive],
            negative_examples=[TransformNegativeExample.model_validate(item) for item in negative],
        )
        transforms.append(created)
        return created

    canonical_fields = sorted({candidate["field"] for candidate in candidates if candidate["kind"] == "semantic_value_drift"})
    lowercase = None
    if canonical_fields:
        lowercase = ensure_transform(
            "lowercase",
            "lowercase_v1",
            "string",
            "string",
            [{"input": "TCP", "expected": "tcp"}],
            [{"input": 1, "error": "invalid_field_type:expected=string"}],
        )
    profiles = []
    for profile in snapshot.normalization_profiles:
        rules = []
        for rule in profile.rules:
            # lowercase заведён всегда, когда canonical_fields непустые; pyright этого не знает
            if lowercase is not None and rule.field in canonical_fields and rule.kind == "capture":
                path = rule.source_path()
                if path is not None:
                    rule = rule.model_copy(update={"source": f"transform:{lowercase.name}:{path}"})
            elif rule.field in canonical_fields and rule.kind == "constant":
                parts = rule.source.split(":", 1)
                if len(parts) == 2:
                    rule = rule.model_copy(update={"source": f"const:{parts[1].lower()}"})
            rules.append(rule)
        evidence = []
        for case in profile.evidence:
            expected = {
                name: value.lower() if name in canonical_fields and isinstance(value, str) else value
                for name, value in case.expected.items()
            }
            evidence.append(case.model_copy(update={"expected": expected}))
        profiles.append(profile.model_copy(update={"rules": rules, "evidence": evidence}))

    timestamp_candidates = [candidate for candidate in candidates if candidate["kind"] == "missing_event_timestamp"]
    if timestamp_candidates:
        if not any(field.name == "event_timestamp" for field in fields):
            fields.append(FieldDefinition(
                name="event_timestamp",
                description="Absolute event timestamp derived from proven temporal captures",
                description_en="Absolute event timestamp derived from proven temporal captures",
                type="timestamp",
            ))
        timestamp_transform = ensure_transform(
            "timestamp_parts",
            "timestamp_parts_v1",
            "json",
            "timestamp",
            [{
                "input": {"year": "2023", "month": "Feb", "day": "12", "time": "13:21:55"},
                "expected": "2023-02-12T13:21:55+03:00",
                "context": {"timezone": "Europe/Moscow"},
            }],
            [{
                "input": {"year": "2023", "month": "Feb", "day": "32", "time": "13:21:55"},
                "error": "invalid_timestamp_parts",
            }],
        )
        by_parser = {profile.parser_id: profile for profile in profiles}
        for candidate in timestamp_candidates:
            parser_id = candidate["parser_ids"][0]
            profile = by_parser[parser_id]
            if any(rule.field == "event_timestamp" for rule in profile.rules):
                continue
            sources = candidate["sources"]
            rule = Rule(
                name="event_timestamp_parts",
                field="event_timestamp",
                source=f"transform:{timestamp_transform.name}:$.timestamp_parts",
                sources=sources,
            )
            evidence = []
            for case in profile.evidence:
                before = normalize(
                    parser_snapshot,
                    snapshot,
                    parser_id,
                    case.raw,
                    case.context,
                    formula_executor=formula_executor,
                )
                values = {name: before.captures.get(pointer[2:]) for name, pointer in sources.items()}
                expected = {
                    **case.expected,
                    "event_timestamp": run_transform(timestamp_transform, values, case.context),
                }
                evidence.append(case.model_copy(update={"expected": expected}))
            by_parser[parser_id] = profile.model_copy(update={
                "rules": [*profile.rules, rule],
                "required_fields": sorted({*profile.required_fields, "event_timestamp"}),
                "allowed_fields": sorted({*profile.allowed_fields, "event_timestamp"}) if profile.allowed_fields else [],
                "evidence": evidence,
            })
        profiles = list(by_parser.values())
    candidate = snapshot.model_copy(update={
        "normalization_fields": fields,
        "transforms": transforms,
        "normalization_profiles": profiles,
    })
    return candidate, {
        "ok": True,
        "status": "compacted" if canonical_fields or timestamp_candidates else "unchanged",
        "canonical_fields": canonical_fields,
        "timestamp_profiles": len(timestamp_candidates),
    }


def extract_shared_components(snapshot: NormalizationSnapshot) -> tuple[NormalizationSnapshot, dict]:
    pair_groups = []
    for left, right in combinations(snapshot.normalization_profiles, 2):
        shared = {}
        for rule in left.rules:
            shared[json.dumps(rule.model_dump(mode="json", exclude={"name"}), sort_keys=True)] = rule
        items = []
        for right_rule in right.rules:
            signature = json.dumps(right_rule.model_dump(mode="json", exclude={"name"}), sort_keys=True)
            if signature in shared:
                items.append((left.parser_id, shared[signature].model_dump(mode="json")))
                items.append((right.parser_id, right_rule.model_dump(mode="json")))
        if len(items) >= 4:
            pair_groups.append(items)
    ordered = sorted(
        pair_groups,
        key=lambda items: (-len({parser_id for parser_id, _ in items}), json.dumps(items, sort_keys=True)),
    )
    components = list(snapshot.normalization_components)
    component_signatures = {
        json.dumps([rule.model_dump(mode="json", exclude={"name"}) for rule in component.rules], sort_keys=True): component
        for component in components
    }
    used = defaultdict(set)
    bindings = defaultdict(list)
    extracted = 0
    for items in ordered:
        profiles = sorted({parser_id for parser_id, _ in items})
        if any(data["name"] in used[parser_id] for parser_id, data in items):
            continue
        unique_rules = {
            json.dumps({key: value for key, value in data.items() if key != "name"}, sort_keys=True): data
            for _, data in items
        }
        rules = [
            Rule.model_validate({**data, "name": f"rule_{index:02d}"})
            for index, (_, data) in enumerate(sorted(unique_rules.items(), key=lambda item: (item[1]["field"], item[1]["name"])), 1)
        ]
        signature = json.dumps([rule.model_dump(mode="json", exclude={"name"}) for rule in rules], sort_keys=True)
        component = component_signatures.get(signature)
        if component is None:
            input_names = set()
            for rule in rules:
                sources = [condition.field for condition in rule.conditions]
                path = rule.source_path()
                if path is not None:
                    sources.append(path)
                if rule.sources:
                    sources.extend(rule.sources.values())
                input_names.update(source[2:].split("/", 1)[0] for source in sources if source.startswith("$."))
            component_name = f"shared_{canonical_hash(signature)[:12]}"
            component = NormalizationComponent(
                name=component_name,
                description="Shared normalization rules extracted from equivalent profile rules",
                description_en="Shared normalization rules extracted from equivalent profile rules",
                inputs=sorted(input_names),
                rules=rules,
            ).identified()
            components.append(component)
            component_signatures[signature] = component
            extracted += 1
        for parser_id, data in items:
            used[parser_id].add(data["name"])
        for parser_id in profiles:
            bindings[parser_id].append(ComponentBinding(
                name=component.name,
                component=component.name,
                component_hash=component.component_hash,
                inputs={name: f"$.{name}" for name in component.inputs},
            ))
    if not bindings:
        return snapshot, {"status": "unchanged", "extracted": 0, "bindings": 0}
    profiles = []
    for profile in snapshot.normalization_profiles:
        profiles.append(profile.model_copy(update={
            "rules": [rule for rule in profile.rules if rule.name not in used[profile.parser_id]],
            "components": [*profile.components, *bindings[profile.parser_id]],
        }))
    return snapshot.model_copy(update={
        "normalization_components": components,
        "normalization_profiles": profiles,
    }), {"status": "compacted", "extracted": extracted, "bindings": sum(len(items) for items in bindings.values())}


def _cases(snapshot: NormalizationSnapshot):
    from normalization_agent.storage.research import list_evidence

    cases = {}
    profile_ids = {profile.parser_id for profile in snapshot.normalization_profiles}
    for profile in snapshot.normalization_profiles:
        for case in profile.evidence:
            key = (profile.parser_id, case.raw, json.dumps(case.context.model_dump(mode="json"), sort_keys=True))
            cases[key] = (profile.parser_id, case)
    for evidence in list_evidence(limit=100000):
        if evidence["parser_id"] not in profile_ids:
            continue
        case = EvidenceCase(
            raw=evidence["raw"],
            context=evidence["context"],
            expected=evidence["expected"],
            exact=bool(evidence["expected"]),
        )
        key = (evidence["parser_id"], case.raw, json.dumps(case.context.model_dump(mode="json"), sort_keys=True))
        cases[key] = (evidence["parser_id"], case)
    return list(cases.values())


def _replay_baseline(parser_snapshot: RegistrySnapshot, snapshot: NormalizationSnapshot) -> NormalizationSnapshot:
    parsers = {parser.parser_id: parser for parser in parser_snapshot.parsers}
    profiles = []
    for profile in snapshot.normalization_profiles:
        parser = parsers.get(profile.parser_id)
        if parser is not None:
            profile = profile.model_copy(update={
                "parser_release": parser_snapshot.version,
                "parser_schema_version": parser_output_contract(parser, parser_snapshot.version).schema_version,
            })
        profiles.append(profile)
    return snapshot.model_copy(update={"normalization_profiles": profiles})


def _semantic_lineage(result, excluded: set[str]) -> dict:
    return {
        item.field: {
            "source_kind": item.source_kind,
            "source_values": item.source_values,
            "input_type": item.input_type,
            "output_type": item.output_type,
        }
        for item in result.lineage
        if item.field not in excluded
    }


def semantic_replay_equivalence(
    parser_snapshot: RegistrySnapshot,
    before: NormalizationSnapshot,
    after: NormalizationSnapshot,
    require_timestamps: bool = False,
    canonical_fields: set[str] | None = None,
    formula_executor=None,
) -> dict:
    checks = 0
    issues = []
    canonical_fields = set() if canonical_fields is None else canonical_fields
    excluded = canonical_fields | ({"event_timestamp"} if require_timestamps else set())
    baseline = _replay_baseline(parser_snapshot, before)
    for parser_id, case in _cases(before):
        previous = normalize(
            parser_snapshot,
            baseline,
            parser_id,
            case.raw,
            case.context,
            formula_executor=formula_executor,
        )
        current = normalize(
            parser_snapshot,
            after,
            parser_id,
            case.raw,
            case.context,
            formula_executor=formula_executor,
        )
        checks += 1
        if not previous.ok or not current.ok:
            if previous.ok != current.ok or previous.errors != current.errors or previous.normalized != current.normalized:
                issues.append({
                    "parser_id": parser_id,
                    "raw": case.raw,
                    "error": "semantic_replay_failed",
                    "before": previous.errors,
                    "after": current.errors,
                })
            continue
        previous_values = {name: value for name, value in previous.normalized.items() if name not in excluded}
        current_values = {name: value for name, value in current.normalized.items() if name not in excluded}
        if previous_values != current_values:
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "unexpected_normalized_change"})
        if _semantic_lineage(previous, excluded) != _semantic_lineage(current, excluded):
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "unexpected_lineage_change"})
        for field in canonical_fields:
            if field in previous.normalized:
                previous_value = previous.normalized[field]
                # normalized типизирован object; не-строка не канонична по определению (падать на данных движок не должен)
                if not isinstance(previous_value, str) or current.normalized.get(field) != previous_value.lower():
                    issues.append({"parser_id": parser_id, "raw": case.raw, "error": f"value_not_canonical:{field}"})
        if require_timestamps and "event_timestamp" not in current.normalized:
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "missing_event_timestamp"})
        if current.normalized.get("event_timestamp") is not None:
            timestamp = current.normalized["event_timestamp"]
            try:
                if not isinstance(timestamp, str):
                    raise ValueError("timestamp_requires_string")
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if parsed.utcoffset() is None:
                    raise ValueError("invalid_event_timestamp")
            except (ValueError, TypeError):
                issues.append({"parser_id": parser_id, "raw": case.raw, "error": "invalid_event_timestamp"})
    return {"ok": not issues, "checks": checks, "issues": issues}
