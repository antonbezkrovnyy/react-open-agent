from collections import Counter
import json

from normalization.runtime import expand_profile_rules, normalize, validate_normalization
from normalization.schemas import (
    FieldDefinition,
    LookupDefinition,
    NormalizationComponent,
    NormalizationContext,
    NormalizationProfile,
    NormalizationSnapshot,
    TransformDefinition,
    ValueSet,
)
from parser_registry.engine import validate_snapshot
from parser_registry.domain import RegistrySnapshot
from parser_registry.services.semantic import lexical_score
from parser_registry.services.workbench import component_items


NORMALIZATION_COLLECTIONS = (
    "normalization_fields",
    "value_sets",
    "lookups",
    "transforms",
    "normalization_components",
    "normalization_profiles",
)


def build_normalization_snapshot(
    base: NormalizationSnapshot | None = None,
    normalization_fields: list[FieldDefinition] | None = None,
    value_sets: list[ValueSet] | None = None,
    lookups: list[LookupDefinition] | None = None,
    transforms: list[TransformDefinition] | None = None,
    normalization_components: list[NormalizationComponent] | None = None,
    normalization_profiles: list[NormalizationProfile] | None = None,
) -> NormalizationSnapshot:
    base = base or NormalizationSnapshot()

    def merged(base_items, updates, identifier="name"):
        result = {getattr(item, identifier): item for item in base_items}
        result.update({getattr(item, identifier): item for item in updates or []})
        return result

    return NormalizationSnapshot(
        normalization_fields=sorted(merged(base.normalization_fields, normalization_fields).values(), key=lambda item: item.name),
        value_sets=sorted(merged(base.value_sets, value_sets).values(), key=lambda item: item.name),
        lookups=sorted(merged(base.lookups, lookups).values(), key=lambda item: item.name),
        transforms=sorted(merged(base.transforms, transforms).values(), key=lambda item: item.name),
        normalization_components=sorted(merged(base.normalization_components, normalization_components).values(), key=lambda item: item.name),
        normalization_profiles=sorted(merged(base.normalization_profiles, normalization_profiles, "parser_id").values(), key=lambda item: item.parser_id),
    )


def normalization_work(snapshot: NormalizationSnapshot, parser_id: str) -> dict:
    return {
        **{
            collection: [item.model_dump(mode="json") for item in getattr(snapshot, collection)]
            for collection in NORMALIZATION_COLLECTIONS[:-1]
        },
        "normalization_profiles": [
            profile.model_dump(mode="json")
            for profile in snapshot.normalization_profiles
            if profile.parser_id == parser_id
        ],
    }


def inspect_parser(parser_snapshot: RegistrySnapshot, normalization_snapshot: NormalizationSnapshot, parser_id: str) -> dict:
    parser = next((item for item in parser_snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
    components = {item.name: item for item in parser_snapshot.composites}
    expanded = {layer.composite for layer in parser.layers if layer.composite}
    pending = list(expanded)
    while pending:
        name = pending.pop()
        composite = components.get(name)
        if composite is None:
            continue
        for dependency in composite.dependencies:
            if dependency not in expanded:
                expanded.add(dependency)
                pending.append(dependency)
    items = []
    for kind, collection in (("literal", parser_snapshot.literals), ("atom", parser_snapshot.atoms), ("composite", parser_snapshot.composites)):
        for component in collection:
            if component.name in expanded:
                items.append(component_items(parser_snapshot, component.name, kind))
    profile = next((item for item in normalization_snapshot.normalization_profiles if item.parser_id == parser_id), None)
    parser_data = parser.model_dump(mode="json")
    parser_data["record_schema"] = [{
        key: value
        for key, value in field.model_dump(mode="json").items()
        if key in {"name", "source", "required", "type", "description", "category", "value"}
        or (key in {"allowed_when", "required_when"} and value not in (None, "", [], {}))
    } for field in parser.record_schema]
    from parser_registry.domain.contracts import parser_output_contract
    return {
        "ok": True,
        "parser": parser_data,
        "parser_release": parser_snapshot.version,
        "output_contract": parser_output_contract(parser, parser_snapshot.version).model_dump(mode="json"),
        "components": items,
        "normalization_profile": profile.model_dump(mode="json") if profile else None,
    }


def field_usage(snapshot: NormalizationSnapshot) -> dict[str, list[str]]:
    usage = {field.name: [] for field in snapshot.normalization_fields}
    for profile in snapshot.normalization_profiles:
        rules, _ = expand_profile_rules(snapshot, profile)
        for field in {rule.field for rule in rules}:
            usage.setdefault(field, []).append(profile.parser_id)
    return {name: sorted(items) for name, items in usage.items()}


def search_fields(snapshot: NormalizationSnapshot, query: str, mode: str = "hybrid", limit: int = 12) -> dict:
    query = query.strip()
    if not query:
        return {"mode": mode, "provider_mode": "lexical", "items": []}
    if mode not in {"exact", "semantic", "hybrid"}:
        return {"ok": False, "error": "invalid_search_mode"}
    usage = field_usage(snapshot)
    items = []
    for field in snapshot.normalization_fields:
        text = json.dumps(field.model_dump(mode="json"), ensure_ascii=False).lower()
        lowered = query.lower()
        if lowered == field.name.lower() or lowered in field.aliases:
            exact = 1.0
        elif lowered in field.name.lower() or any(lowered in alias.lower() for alias in field.aliases):
            exact = 0.95
        elif lowered in text:
            exact = 0.75
        else:
            exact = lexical_score(query, text, field.name)
        semantic_score = lexical_score(query, text, field.name) if mode in {"semantic", "hybrid"} else None
        if mode == "exact" and exact <= 0:
            continue
        if mode == "semantic" and semantic_score <= 0:
            continue
        if mode == "hybrid" and exact <= 0 and semantic_score <= 0:
            continue
        score = max(exact, semantic_score if semantic_score is not None else float("-inf"))
        items.append({
            **field.model_dump(mode="json"),
            "score": round(score, 6),
            "exact_score": round(exact, 6),
            "semantic_score": semantic_score,
            "match": "exact" if exact > 0 and not semantic_score else "semantic" if exact <= 0 else "hybrid",
            "parser_ids": usage.get(field.name, []),
        })
    items.sort(key=lambda item: (-item["score"], item["name"]))
    return {"mode": mode, "provider_mode": "lexical", "items": items[:limit]}


def component_usage(snapshot: NormalizationSnapshot) -> dict[str, list[str]]:
    usage = {component.name: [] for component in snapshot.normalization_components}
    for profile in snapshot.normalization_profiles:
        for binding in profile.components:
            usage.setdefault(binding.component, []).append(profile.parser_id)
    return {name: sorted(items) for name, items in usage.items()}


def search_components(snapshot: NormalizationSnapshot, query: str, mode: str = "hybrid", limit: int = 12) -> dict:
    if mode not in {"exact", "semantic", "hybrid"}:
        return {"ok": False, "error": "invalid_search_mode"}
    usage = component_usage(snapshot)
    lowered = query.strip().lower()
    items = []
    for component in snapshot.normalization_components:
        text = json.dumps(component.model_dump(mode="json"), ensure_ascii=False).lower()
        exact = 1.0 if lowered and lowered == component.name.lower() else 0.75 if lowered and lowered in text else 0.0
        semantic = lexical_score(query, text, component.name) if mode in {"semantic", "hybrid"} else None
        if not lowered:
            score = 0.0
        else:
            score = max(exact, semantic if semantic is not None else float("-inf"))
        if lowered and score <= 0:
            continue
        items.append({
            **component.model_dump(mode="json"),
            "parser_ids": usage.get(component.name, []),
            "score": round(score, 6),
        })
    items.sort(key=lambda item: (-item["score"], item["name"]))
    return {"mode": mode if lowered else "list", "provider_mode": "lexical", "items": items[:limit]}


def preview(
    parser_snapshot: RegistrySnapshot,
    normalization_snapshot: NormalizationSnapshot,
    work: dict,
    parser_id: str,
    raw: str,
    context: NormalizationContext | dict | None = None,
) -> dict:
    candidate = build_normalization_snapshot(
        normalization_snapshot,
        normalization_fields=[FieldDefinition.model_validate(item) for item in work.get("normalization_fields", [])],
        value_sets=[ValueSet.model_validate(item) for item in work.get("value_sets", [])],
        lookups=[LookupDefinition.model_validate(item) for item in work.get("lookups", [])],
        transforms=[TransformDefinition.model_validate(item) for item in work.get("transforms", [])],
        normalization_components=[NormalizationComponent.model_validate(item) for item in work.get("normalization_components", [])],
        normalization_profiles=[NormalizationProfile.model_validate(item) for item in work.get("normalization_profiles", [])],
    )
    result = normalize(parser_snapshot, candidate, parser_id, raw, context=context)
    return {
        "state_hash": candidate.content_hash(),
        "parser_id": parser_id,
        "parser_release": parser_snapshot.version,
        "raw": raw,
        "captures": result.captures,
        "normalized": result.normalized,
        "lineage": [item.model_dump(mode="json") for item in result.lineage],
        "unused_captures": result.unused_captures,
        "errors": result.errors,
        "ok": result.ok,
        "fields": {
            rule.field: next(
                (
                    {
                        "description": field.description,
                        "type": field.type,
                        "source": rule.source,
                        "kind": rule.kind,
                    }
                    for field in candidate.normalization_fields
                    if field.name == rule.field
                ),
                None,
            )
            for profile in candidate.normalization_profiles
            if profile.parser_id == parser_id
            for rule in expand_profile_rules(candidate, profile)[0]
        },
    }


def validate_work(parser_snapshot: RegistrySnapshot, normalization_snapshot: NormalizationSnapshot, work: dict) -> dict:
    candidate = build_normalization_snapshot(
        normalization_snapshot,
        normalization_fields=[FieldDefinition.model_validate(item) for item in work.get("normalization_fields", [])],
        value_sets=[ValueSet.model_validate(item) for item in work.get("value_sets", [])],
        lookups=[LookupDefinition.model_validate(item) for item in work.get("lookups", [])],
        transforms=[TransformDefinition.model_validate(item) for item in work.get("transforms", [])],
        normalization_components=[NormalizationComponent.model_validate(item) for item in work.get("normalization_components", [])],
        normalization_profiles=[NormalizationProfile.model_validate(item) for item in work.get("normalization_profiles", [])],
    )
    parser_report = validate_snapshot(parser_snapshot)
    normalization_issues = validate_normalization(parser_snapshot, candidate)
    return {
        "ok": parser_report["ok"] and not normalization_issues,
        "issues": [*parser_report["issues"], *normalization_issues],
        "evidence": parser_report["evidence"],
        "normalization_evidence": sum(len(profile.evidence) for profile in candidate.normalization_profiles),
        "scopes": {
            "parser": parser_report["scopes"],
            "normalization": {
                "ok": not normalization_issues,
                "checks": ["definitions", "transform_examples", "normalized_evidence", "lineage", "component_bindings", "parser_release", "parser_schema_version"],
            },
        },
    }


def save_work(parser_snapshot: RegistrySnapshot, normalization_snapshot: NormalizationSnapshot, work: dict) -> dict:
    from normalization import storage as normalization_storage

    validation = validate_work(parser_snapshot, normalization_snapshot, work)
    if not validation["ok"]:
        return {"ok": False, "error": "normalization_validation_failed", **validation}
    candidate = build_normalization_snapshot(
        normalization_snapshot,
        normalization_fields=[FieldDefinition.model_validate(item) for item in work.get("normalization_fields", [])],
        value_sets=[ValueSet.model_validate(item) for item in work.get("value_sets", [])],
        lookups=[LookupDefinition.model_validate(item) for item in work.get("lookups", [])],
        transforms=[TransformDefinition.model_validate(item) for item in work.get("transforms", [])],
        normalization_components=[NormalizationComponent.model_validate(item) for item in work.get("normalization_components", [])],
        normalization_profiles=[NormalizationProfile.model_validate(item) for item in work.get("normalization_profiles", [])],
    )
    return normalization_storage.save_draft(candidate, parser_release=parser_snapshot.version)


def publish_work(parser_snapshot: RegistrySnapshot, draft_id: str) -> dict:
    from normalization import storage as normalization_storage
    return normalization_storage.publish_draft(draft_id, parser_snapshot=parser_snapshot)


def diff_snapshots(active: NormalizationSnapshot, candidate: NormalizationSnapshot, identifier: str) -> dict:
    entries = []
    groups = (
        ("normalization_field", active.normalization_fields, candidate.normalization_fields, "name"),
        ("value_set", active.value_sets, candidate.value_sets, "name"),
        ("lookup", active.lookups, candidate.lookups, "name"),
        ("transform", active.transforms, candidate.transforms, "name"),
        ("normalization_component", active.normalization_components, candidate.normalization_components, "name"),
        ("normalization_profile", active.normalization_profiles, candidate.normalization_profiles, "parser_id"),
    )
    for kind, before_items, after_items, key in groups:
        before_map = {getattr(item, key): item for item in before_items}
        after_map = {getattr(item, key): item for item in after_items}
        for name in sorted(set(before_map) | set(after_map)):
            before = before_map.get(name)
            after = after_map.get(name)
            if before is None:
                status = "added"
            elif after is None:
                status = "removed"
            elif before.model_dump(mode="json") != after.model_dump(mode="json"):
                status = "changed"
            else:
                continue
            entries.append({
                "kind": kind,
                "name": name,
                "status": status,
                "before": before.model_dump(mode="json") if before else None,
                "after": after.model_dump(mode="json") if after else None,
            })
    counts = Counter(entry["status"] for entry in entries)
    return {"ok": True, "draft_id": identifier, "counts": dict(counts), "entries": entries}
