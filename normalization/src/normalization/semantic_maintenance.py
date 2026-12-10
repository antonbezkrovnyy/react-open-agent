from collections import defaultdict
from itertools import combinations
from datetime import datetime, timezone
import json
import os

from normalization.runtime import expand_profile_rules, normalize, run_transform
from normalization.schemas import (
    ComponentBinding,
    FieldDefinition,
    MappingRule,
    NormalizationComponent,
    NormalizationContext,
    NormalizationSnapshot,
    TransformDefinition,
)
from normalization.transforms import TRANSFORM_IMPLEMENTATIONS
from normalization.workbench import build_normalization_snapshot, normalization_work
from parser_registry.domain import RegistrySnapshot
from parser_registry.domain.primitives import canonical_hash


SEMANTIC_CANDIDATE_KINDS = {"semantic_value_drift", "missing_event_timestamp"}


def cached_normalize(parser_snapshot, snapshot, profile, case, cache: dict):
    key = (
        profile.parser_id,
        case.raw,
        json.dumps(case.context.model_dump(mode="json"), sort_keys=True),
    )
    if key not in cache:
        cache[key] = normalize(parser_snapshot, snapshot, profile.parser_id, case.raw, case.context)
    return cache[key]


def semantic_candidates(parser_snapshot: RegistrySnapshot, snapshot: NormalizationSnapshot, evidence_results: dict | None = None) -> list[dict]:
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
            result = cached_normalize(parser_snapshot, snapshot, profile, case, evidence_results)
            if not result.ok:
                continue
            for field, value in result.normalized.items():
                if isinstance(value, str):
                    values[field].add(value)
                    parser_values[field].add(profile.parser_id)
            if temporal_sources is None:
                sources = {
                    name: f"$.{name}"
                    for name in ("year", "month", "day", "time")
                    if name in result.captures
                }
                if all(name in sources for name in ("month", "day", "time")):
                    temporal_sources = sources
        if not has_timestamp and temporal_sources is not None:
            candidates.append({
                "kind": "missing_event_timestamp",
                "title": "Temporal captures are not combined into an absolute timestamp",
                "entities": [profile.parser_id],
                "reason": "The Parser output contract proves month/day/time captures, but no normalized timestamp field exists.",
                "action": "Research timestamp_parts_v1 with multi-capture sources and explicit timezone through a validated draft.",
                "parser_ids": [profile.parser_id],
                "transform": "timestamp_parts_v1" if "timestamp_parts_v1" in TRANSFORM_IMPLEMENTATIONS else "",
                "sources": temporal_sources,
                "context": {
                    "reference_time": datetime.now(timezone.utc).isoformat(),
                    "timezone": os.getenv("NORMALIZATION_TIMEZONE", "Europe/Moscow"),
                    "timestamp_rollover": "past",
                    "metadata": {},
                },
            })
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
) -> tuple[NormalizationSnapshot, dict]:
    fields = list(snapshot.normalization_fields)
    transforms = list(snapshot.transforms)

    def ensure_transform(name: str, implementation: str, input_type: str, output_type: str, positive: list[dict], negative: list[dict]):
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
            positive_examples=positive,
            negative_examples=negative,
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
            if rule.field in canonical_fields and rule.kind == "capture":
                rule = rule.model_copy(update={"kind": "computed", "transform": lowercase.name})
            elif rule.field in canonical_fields and rule.kind == "constant" and isinstance(rule.source, str):
                rule = rule.model_copy(update={"source": rule.source.lower()})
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
                "input": {"year": "2023", "month": "Feb", "day": "12", "time": "13:21:55"},
                "error": "missing_context:timezone",
            }],
        )
        by_parser = {profile.parser_id: profile for profile in profiles}
        for candidate in timestamp_candidates:
            parser_id = candidate["parser_ids"][0]
            profile = by_parser[parser_id]
            if any(rule.field == "event_timestamp" for rule in profile.rules):
                continue
            context = NormalizationContext.model_validate(candidate["context"])
            sources = candidate["sources"]
            rule = MappingRule(
                name="event_timestamp_parts",
                field="event_timestamp",
                kind="computed",
                source=None,
                sources=sources,
                transform=timestamp_transform.name,
            )
            evidence = []
            for case in profile.evidence:
                before = normalize(parser_snapshot, snapshot, parser_id, case.raw, case.context)
                values = {name: before.captures.get(pointer[2:]) for name, pointer in sources.items()}
                expected = {
                    **case.expected,
                    "event_timestamp": run_transform(timestamp_transform, values, context),
                }
                evidence.append(case.model_copy(update={"context": context, "expected": expected}))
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
            MappingRule.model_validate({**data, "name": f"rule_{index:02d}"})
            for index, (_, data) in enumerate(sorted(unique_rules.items(), key=lambda item: (item[1]["field"], item[1]["name"])), 1)
        ]
        signature = json.dumps([rule.model_dump(mode="json", exclude={"name"}) for rule in rules], sort_keys=True)
        component = component_signatures.get(signature)
        if component is None:
            input_names = set()
            for rule in rules:
                sources = [condition.source for condition in rule.conditions]
                if isinstance(rule.source, str):
                    sources.append(rule.source)
                if rule.sources:
                    sources.extend(rule.sources.values())
                input_names.update(source[2:].split("/", 1)[0] for source in sources if source.startswith("$."))
            component_name = f"shared_{canonical_hash(signature)[:12]}"
            component = NormalizationComponent(
                name=component_name,
                description="Shared normalization rules extracted from equivalent profile rules",
                description_en="Shared normalization rules extracted from equivalent profile rules",
                inputs=[{
                    "name": name,
                    "description": f"Capture input {name}",
                    "description_en": f"Capture input {name}",
                    "type": "string",
                } for name in sorted(input_names)],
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
                inputs={item.name: f"$.{item.name}" for item in component.inputs},
            ))
    if not extracted:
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


def _research_task(candidate: dict, parser_id: str) -> str:
    if candidate["kind"] == "semantic_value_drift":
        return (
            f"Dream semantic maintenance for {parser_id}: normalize every MappingRule for field "
            f"{candidate['field']} to {candidate['canonical_form']} form. Reuse or create a finite LookupDefinition "
            "and ValueSet instead of hardcoding parser-specific renames. Preserve all other fields and rules. "
            "Update every positive Evidence expected value for this field to canonical form and keep negative Evidence. "
            "Use upsert_definitions with exact collection keys normalization_fields, value_sets, lookups, transforms, normalization_components and normalization_profiles; shorthand fields/profile/components is invalid. Preview all changed Evidence, run validate_draft and return its exact state_hash."
        )
    return (
        f"Dream temporal maintenance for {parser_id}: add or reuse event_timestamp of type timestamp. "
        "Use TransformDefinition timestamp_parts_v1 with a computed MappingRule source=null and the supplied multi-capture sources. "
        f"Sources: {json.dumps(candidate['sources'], sort_keys=True)}. "
        f"Use this exact context for every positive Evidence item: {json.dumps(candidate['context'], sort_keys=True)}. "
        "Compute expected event_timestamp through preview for every positive Evidence item, preserve all existing fields and negative Evidence. "
        "Use upsert_definitions with exact collection keys normalization_fields, value_sets, lookups, transforms, normalization_components and normalization_profiles; shorthand fields/profile/components is invalid. Preview all changed Evidence, run validate_draft and return its exact state_hash."
    )


def research_semantic_candidates(
    parser_snapshot: RegistrySnapshot,
    snapshot: NormalizationSnapshot,
    candidates: list[dict],
    researcher=None,
    journal: bool = True,
    resume: bool = True,
    default_context=None,
) -> tuple[NormalizationSnapshot, dict]:
    current = snapshot
    metrics = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    results = []
    selected = [candidate for candidate in candidates if candidate["kind"] in SEMANTIC_CANDIDATE_KINDS]
    if not selected:
        return current, {"ok": True, "status": "unchanged", "results": [], **metrics}
    for candidate in selected:
        for parser_id in candidate["parser_ids"]:
            if candidate["kind"] == "missing_event_timestamp" and not candidate.get("transform"):
                results.append({"parser_id": parser_id, "ok": False, "error": "unsupported_transform:timestamp_parts_v1"})
                continue
            if researcher is None:
                from normalization import agent as normalization_agent
                researcher = normalization_agent.suggest
            context = candidate.get("context") or default_context
            task = _research_task(candidate, parser_id)
            raw = next(case.raw for profile in current.normalization_profiles if profile.parser_id == parser_id for case in profile.evidence)
            result = None
            research_id = None
            if journal and resume:
                from normalization.research import find_reusable_research
                lookup_task = f"Dream temporal maintenance for {parser_id}:" if candidate["kind"] == "missing_event_timestamp" else task
                result = find_reusable_research(
                    lookup_task,
                    parser_id,
                    current.version,
                    prefix=candidate["kind"] == "missing_event_timestamp",
                )
                if result is not None:
                    research_id = result["research_id"]
            if result is None:
                if journal:
                    from normalization.research import capture_evidence, start_research
                    captured = capture_evidence(parser_snapshot, parser_id, raw, context=context, source="dream")
                    if not captured["ok"]:
                        return current, {"ok": False, "status": "evidence_failed", "error": captured["error"], "results": results, **metrics}
                    research_id = start_research(captured["evidence"], task, current.version)["research_id"]
                try:
                    result = researcher(
                        task,
                        raw,
                        parser_id,
                        normalization_work(current, parser_id),
                        parser_snapshot=parser_snapshot,
                        normalization_snapshot=current,
                        context=context,
                    )
                except Exception as error:
                    if research_id is not None:
                        from normalization.research import fail_research
                        fail_research(research_id, error)
                    raise
                if research_id is not None:
                    from normalization.research import finish_research
                    finish_research(research_id, result)
            item_metrics = {} if result.get("reused") else result.get("model_metrics", {})
            for key in metrics:
                metrics[key] += item_metrics.get(key, 0)
            results.append({
                "kind": candidate["kind"],
                "parser_id": parser_id,
                "research_id": research_id,
                "reused": result.get("reused", False),
                "ok": result.get("ok", False),
                "error": result.get("error"),
                "response": result.get("response"),
                "completion_attempts": result.get("completion_attempts"),
                "model_metrics": item_metrics,
            })
            if not result.get("ok") or not result.get("work"):
                return current, {"ok": False, "status": "failed", "results": results, **metrics}
            produced = NormalizationSnapshot.model_validate(result["work"])
            current = build_normalization_snapshot(
                current,
                normalization_fields=produced.normalization_fields,
                value_sets=produced.value_sets,
                lookups=produced.lookups,
                transforms=produced.transforms,
                normalization_components=produced.normalization_components,
                normalization_profiles=produced.normalization_profiles,
            )
    return current, {"ok": True, "status": "researched", "results": results, **metrics}


def _cases(parser_snapshot: RegistrySnapshot, snapshot: NormalizationSnapshot):
    cases = {}
    for profile in snapshot.normalization_profiles:
        for case in profile.evidence:
            key = (profile.parser_id, case.raw, json.dumps(case.context.model_dump(mode="json"), sort_keys=True))
            cases[key] = (profile.parser_id, case)
    return list(cases.values())


def semantic_replay_equivalence(
    parser_snapshot: RegistrySnapshot,
    before: NormalizationSnapshot,
    after: NormalizationSnapshot,
    require_timestamps: bool = False,
    default_context=None,
    canonical_fields: set[str] | None = None,
) -> dict:
    checks = 0
    issues = []
    after_contexts = {
        (profile.parser_id, case.raw): case.context
        for profile in after.normalization_profiles
        for case in profile.evidence
    }
    for parser_id, case in _cases(parser_snapshot, before):
        current_context = after_contexts.get((parser_id, case.raw), default_context or case.context)
        previous = normalize(parser_snapshot, before, parser_id, case.raw, current_context)
        current = normalize(parser_snapshot, after, parser_id, case.raw, current_context)
        checks += 1
        if not previous.ok:
            if current.ok:
                continue
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "semantic_replay_failed", "before": previous.errors, "after": current.errors})
            continue
        if not current.ok:
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "semantic_replay_failed", "before": previous.errors, "after": current.errors})
            continue
        canonical_fields = canonical_fields or {"network_protocol"}
        excluded = {*canonical_fields, "event_timestamp"}
        previous_values = {name: value for name, value in previous.normalized.items() if name not in excluded}
        current_values = {name: value for name, value in current.normalized.items() if name not in excluded}
        if previous_values != current_values:
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "unexpected_normalized_change"})
        for field in canonical_fields:
            if field in previous.normalized and current.normalized.get(field) != previous.normalized[field].lower():
                issues.append({"parser_id": parser_id, "raw": case.raw, "error": f"value_not_canonical:{field}"})
        if require_timestamps and "event_timestamp" not in current.normalized:
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "missing_event_timestamp"})
        if current.normalized.get("event_timestamp") is not None:
            timestamp = current.normalized["event_timestamp"]
            try:
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if parsed.utcoffset() is None:
                    raise ValueError("timezone_required")
            except (ValueError, TypeError):
                issues.append({"parser_id": parser_id, "raw": case.raw, "error": "invalid_event_timestamp"})
    return {"ok": not issues, "checks": checks, "issues": issues}
