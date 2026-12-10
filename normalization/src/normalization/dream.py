from collections import Counter, defaultdict
import json
import re

from sqlalchemy import select

from normalization.extraction import raw_literal
from normalization.runtime import expand_profile_rules, normalize
from normalization.semantic_maintenance import cached_normalize, semantic_candidates
from normalization.schemas import NormalizationSnapshot
from parser_registry.domain.contracts import parser_output_contract
from parser_registry.domain import RegistrySnapshot


def _english_only(description: str) -> bool:
    return bool(re.search(r"[A-Za-z]", description)) and not bool(re.search(r"[А-Яа-я]", description))


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def consolidation_report(parser_snapshot: RegistrySnapshot, snapshot: NormalizationSnapshot) -> dict:
    candidates = []

    def add(kind: str, title: str, entities: list[str], reason: str, action: str, parser_ids: list[str] | None = None):
        parser_ids = sorted(set(parser_ids or []))
        candidates.append({
            "kind": kind,
            "title": title,
            "entities": entities,
            "reason": reason,
            "action": action,
            "parser_ids": parser_ids,
            "references": {
                parser_id: {"parsers": [parser_id], "composites": []}
                for parser_id in parser_ids
            },
        })

    field_usage = defaultdict(list)
    lookup_usage = defaultdict(list)
    transform_usage = defaultdict(list)
    for profile in snapshot.normalization_profiles:
        rules, _ = expand_profile_rules(snapshot, profile)
        for rule in rules:
            field_usage[rule.field].append(profile.parser_id)
            if rule.lookup:
                lookup_usage[rule.lookup].append(profile.parser_id)
            if rule.transform:
                transform_usage[rule.transform].append(profile.parser_id)

    field_signatures = defaultdict(list)
    for field in snapshot.normalization_fields:
        signature = (field.description.strip().lower(), field.type, field.value_set, _json(field.examples))
        field_signatures[signature].append(field.name)
    for names in field_signatures.values():
        if len(names) > 1:
            add(
                "duplicate_field",
                "Одинаковые FieldDefinition",
                sorted(names),
                "Описание, тип, ValueSet и примеры совпадают; имена можно консолидировать только после проверки MappingRule.",
                "Проверить aliases и usage, затем заменить ссылки атомарно через normalization draft.",
                [parser_id for name in names for parser_id in field_usage[name]],
            )
    for field in snapshot.normalization_fields:
        if not field_usage[field.name]:
            add(
                "unused_field",
                "FieldDefinition не используется",
                [field.name],
                "Поле не входит ни в один MappingRule активного Normalization release.",
                "Оставить для документированного будущего reuse или удалить через отдельный draft после review.",
            )

    value_set_usage = {field.value_set for field in snapshot.normalization_fields if field.value_set}
    for value_set in snapshot.value_sets:
        if value_set.name not in value_set_usage:
            add(
                "unused_value_set",
                "ValueSet не используется",
                [value_set.name],
                "Ни один FieldDefinition не ссылается на этот ValueSet.",
                "Подтвердить отсутствие будущего reuse перед удалением.",
            )

    lookup_signatures = defaultdict(list)
    for lookup in snapshot.lookups:
        lookup_signatures[(lookup.on_unknown, _json(lookup.entries))].append(lookup.name)
    for names in lookup_signatures.values():
        if len(names) > 1:
            add(
                "duplicate_lookup",
                "Одинаковые LookupDefinition",
                sorted(names),
                "Entries и on_unknown совпадают полностью.",
                "Сравнить usage и объединить ссылки без изменения unknown behavior.",
                [parser_id for name in names for parser_id in lookup_usage[name]],
            )
    for lookup in snapshot.lookups:
        if not lookup_usage[lookup.name]:
            add(
                "unused_lookup",
                "LookupDefinition не используется",
                [lookup.name],
                "Lookup не связан ни с одним MappingRule.",
                "Удалить только после проверки будущих профилей; автоматического удаления нет.",
            )

    transform_signatures = defaultdict(list)
    for transform in snapshot.transforms:
        signature = (transform.implementation, transform.input_type, transform.output_type, _json(transform.output_fields))
        transform_signatures[signature].append(transform.name)
    for names in transform_signatures.values():
        if len(names) > 1:
            add(
                "duplicate_transform",
                "Одинаковые TransformDefinition",
                sorted(names),
                "Implementation и typed input/output совпадают; examples могут отличаться.",
                "Сравнить Evidence, объединить определения и сохранить все полезные примеры.",
                [parser_id for name in names for parser_id in transform_usage[name]],
            )
    for transform in snapshot.transforms:
        if not transform_usage[transform.name]:
            add(
                "unused_transform",
                "TransformDefinition не используется",
                [transform.name],
                "Transform зарегистрирован, но не вызывается ни одним MappingRule.",
                "Сохранить как документированную capability или удалить через review.",
            )

    component_usage = defaultdict(list)
    for profile in snapshot.normalization_profiles:
        for binding in profile.components:
            component_usage[binding.component].append(profile.parser_id)
    component_signatures = defaultdict(list)
    for component in snapshot.normalization_components:
        signature = (component.description.strip().lower(), _json([item.model_dump(mode="json") for item in component.inputs]), _json([item.model_dump(mode="json") for item in component.rules]))
        component_signatures[signature].append(component.name)
    for names in component_signatures.values():
        if len(names) > 1:
            add(
                "duplicate_component",
                "Одинаковые NormalizationComponent",
                sorted(names),
                "Описание, inputs и MappingRule templates совпадают.",
                "Объединить блоки и обновить bindings через normalization draft после Evidence regression.",
            )
    for component in snapshot.normalization_components:
        if not component_usage[component.name]:
            add(
                "unused_component",
                "NormalizationComponent не используется",
                [component.name],
                "Блок не подключён ни к одному NormalizationProfile.",
                "Оставить для документированного reuse или удалить через draft после review.",
            )
        if not component.component_hash or component.component_hash != component.content_hash():
            add(
                "stale_component",
                "Некорректный hash NormalizationComponent",
                [component.name],
                "Content hash отсутствует или не соответствует текущему определению.",
                "Исправить определение через новый draft; bindings не обновляются автоматически.",
                component_usage[component.name],
            )
        for binding in [binding for profile in snapshot.normalization_profiles for binding in profile.components if binding.component == component.name]:
            if binding.component_hash != component.component_hash:
                add(
                    "stale_component",
                    "Binding ссылается на старый component hash",
                    [component.name],
                    f"Ожидается {component.component_hash}, в binding записан {binding.component_hash or 'пустой hash'}.",
                    "Проверить Evidence и явно обновить binding через draft.",
                    component_usage[component.name],
                )

    profile_rule_signatures = {}
    for profile in snapshot.normalization_profiles:
        profile_rule_signatures[profile.parser_id] = {
            _json({
                "field": rule.field,
                "kind": rule.kind,
                "source": rule.source,
                "lookup": rule.lookup,
                "transform": rule.transform,
                "output": rule.output,
                "conditions": [condition.model_dump(mode="json") for condition in rule.conditions],
                "priority": rule.priority,
                "required": rule.required,
            })
            for rule in profile.rules
        }
    parser_ids = sorted(profile_rule_signatures)
    for left_index, left in enumerate(parser_ids):
        for right in parser_ids[left_index + 1:]:
            shared = profile_rule_signatures[left] & profile_rule_signatures[right]
            if len(shared) >= 2:
                add(
                    "component_candidate",
                    "Повторяющаяся группа MappingRule",
                    [left, right],
                    f"Профили содержат {len(shared)} одинаковых rules, которые ещё не вынесены в NormalizationComponent.",
                    "Проверить смысл и выделить блок с абстрактными inputs; не объединять только похожие имена.",
                    [left, right],
                )

    parsers = {parser.parser_id: parser for parser in parser_snapshot.parsers}
    field_types = {field.name: field.type for field in snapshot.normalization_fields}
    extraction_candidates = {}
    replay_results = {}
    for profile in snapshot.normalization_profiles:
        if profile.parser_id not in parsers or profile.parser_release != parser_snapshot.version:
            add(
                "stale_parser_release",
                "Профиль ссылается на другой parser release",
                [profile.parser_id],
                f"Профиль закреплён на release {profile.parser_release}, активный parser release — {parser_snapshot.version}.",
                "Проверить captures и Evidence на активном release, затем явно обновить parser_release через draft.",
                [profile.parser_id],
            )
        parser = parsers.get(profile.parser_id)
        if parser is not None and profile.parser_release == parser_snapshot.version:
            schema_version = parser_output_contract(parser, parser_snapshot.version).schema_version
            if profile.parser_schema_version != schema_version:
                add(
                    "stale_parser_schema",
                    "Профиль ссылается на другую parser schema",
                    [profile.parser_id],
                    f"Ожидается schema {schema_version}; в профиле записан {profile.parser_schema_version or 'пустой pin'}.",
                    "Проверить captures и Evidence на активной schema, затем явно обновить parser_schema_version через draft.",
                    [profile.parser_id],
                )
        rules, _ = expand_profile_rules(snapshot, profile)
        evidenced = {name for case in profile.evidence for name in case.expected}
        missing = sorted({rule.field for rule in rules} - evidenced)
        if missing:
            add(
                "missing_evidence",
                "Не все mapped fields доказаны Evidence",
                [f"{profile.parser_id}:{name}" for name in missing],
                f"В expected отсутствуют: {', '.join(missing)}.",
                "Добавить positive/negative Evidence и lineage перед публикацией профиля.",
                [profile.parser_id],
            )
        parser = parsers.get(profile.parser_id)
        if parser is None:
            continue
        for rule in rules:
            if rule.kind not in {"capture", "lookup", "computed"} or not isinstance(rule.source, str) or not rule.source.startswith("$."):
                continue
            source_field = rule.source[2:].split("/", 1)[0]
            cases = []
            for case in profile.evidence:
                result = cached_normalize(parser_snapshot, snapshot, profile, case, replay_results)
                pointer = "/" + rule.source[2:] if rule.source.startswith("$.") else rule.source
                marker = f"{rule.name}:missing_source_path:{pointer}"
                if marker not in result.errors or rule.field not in case.expected:
                    continue
                expected = case.expected[rule.field]
                if expected is None or raw_literal(expected) not in case.raw:
                    continue
                cases.append((case, expected))
            if not cases:
                continue
            key = (profile.parser_id, source_field, rule.field)
            requirement = {
                "family_id": parser.family,
                "parser_id": profile.parser_id,
                "field": source_field,
                "expected_contract": {"type": field_types.get(rule.field, "string"), "nullable": False},
                "evidence": {
                    "sample_rows": [case.raw for case, _ in cases],
                    "coverage": len(cases) / len(profile.evidence),
                },
                "golden_tests": [
                    {"raw": case.raw, "expected": {source_field: raw_literal(expected)}}
                    for case, expected in cases
                ],
                "impact": {
                    "blocked_records": len(cases),
                    "family_volume": len(profile.evidence),
                    "consumer": f"normalization_profile:{profile.parser_id}:{rule.field}",
                    "priority": "normal",
                },
                "base_parser_release": parser_snapshot.version,
            }
            if key not in extraction_candidates:
                extraction_candidates[key] = {"cases": cases, "requirement": requirement}

    for (parser_id, source_field, field), item in extraction_candidates.items():
        requirement = item["requirement"]
        add(
            "extraction_requirement",
            "Доказанный missing capture",
            [f"{parser_id}:{source_field}"],
            f"Normalizer Evidence подтверждает missing_source_path для {source_field}; normalized field {field} не может быть построен.",
            "Передать Parser typed requirement с golden tests; новая parser schema обязана сохранить старые captures и пройти полную регрессию.",
            [parser_id],
        )
        candidates[-1]["requirement"] = requirement

    aliases = defaultdict(list)
    for field in snapshot.normalization_fields:
        aliases[field.name].append(field.name)
        for alias in field.aliases:
            aliases[alias].append(field.name)
    for alias, names in aliases.items():
        if len(set(names)) > 1:
            add(
                "field_alias_conflict",
                "Alias используется разными полями",
                sorted(names),
                f"Alias {alias} неоднозначен для reuse и поиска.",
                "Оставить уникальные aliases либо явно документировать общий смысл и объединить поля.",
                [parser_id for name in names for parser_id in field_usage[name]],
            )

    english = []
    for kind, items in (
        ("field", snapshot.normalization_fields),
        ("value_set", snapshot.value_sets),
        ("lookup", snapshot.lookups),
        ("transform", snapshot.transforms),
        ("component", snapshot.normalization_components),
    ):
        english.extend(f"{kind}:{item.name}" for item in items if _english_only(item.description))
    if english:
        add(
            "localization",
            "Описания требуют русской локализации",
            sorted(english),
            f"{len(english)} описаний содержат английский текст без русского пояснения.",
            "Предложить русские описания через normalization draft; технические имена и правила не менять.",
        )

    candidates.extend(semantic_candidates(parser_snapshot, snapshot, replay_results))
    candidates.sort(key=lambda item: (item["kind"], item["entities"], item["title"]))
    candidates = [{"candidate_id": f"NDREAM-{index:03d}", **item} for index, item in enumerate(candidates, 1)]
    counts = Counter(item["kind"] for item in candidates)
    duplicate_count = sum(counts[kind] for kind in ("duplicate_field", "duplicate_lookup", "duplicate_transform", "duplicate_component"))
    unused_count = sum(counts[kind] for kind in ("unused_field", "unused_value_set", "unused_lookup", "unused_transform", "unused_component"))
    return {
        "release": snapshot.version,
        "parser_release": parser_snapshot.version,
        "read_only": True,
        "can_apply": False,
        "summary": {
            "candidates": len(candidates),
            "duplicates": duplicate_count,
            "unused": unused_count,
            "stale_profiles": counts["stale_parser_release"] + counts["stale_parser_schema"] + counts["stale_component"],
            "component_candidates": counts["component_candidate"],
            "missing_evidence": counts["missing_evidence"],
            "english_descriptions": len(english),
            "semantic_drift": counts["semantic_value_drift"],
            "temporal_gaps": counts["missing_event_timestamp"],
        },
        "candidates": candidates,
        "note": "Объективные сигналы Normalization Registry для review; parser grammar и активные releases не изменяются.",
    }


def _behavioral_signature(item, kind: str) -> str:
    if kind == "lookup":
        payload = {"entries": item.entries, "on_unknown": item.on_unknown}
    elif kind == "transform":
        payload = {
            "implementation": item.implementation,
            "input_type": item.input_type,
            "output_type": item.output_type,
            "output_fields": item.output_fields,
        }
    else:
        payload = {
            "inputs": [{"name": value.name, "type": value.type} for value in item.inputs],
            "rules": [value.model_dump(mode="json") for value in item.rules],
        }
    return _json(payload)


def compact_definitions(snapshot: NormalizationSnapshot) -> tuple[NormalizationSnapshot, dict]:
    replacements = {"lookup": {}, "transform": {}, "component": {}}
    removed = {"lookup": [], "transform": [], "component": []}
    collections = {
        "lookup": snapshot.lookups,
        "transform": snapshot.transforms,
        "component": snapshot.normalization_components,
    }
    for kind, items in collections.items():
        groups = defaultdict(list)
        for item in items:
            groups[_behavioral_signature(item, kind)].append(item.name)
        for names in groups.values():
            if len(names) < 2:
                continue
            canonical = sorted(names)[0]
            for name in sorted(names):
                if name != canonical:
                    replacements[kind][name] = canonical
                    removed[kind].append(name)
    if not any(replacements.values()):
        return snapshot, {"status": "unchanged", "removed": removed, "count": 0}
    transforms = []
    for item in snapshot.transforms:
        if item.name in replacements["transform"]:
            continue
        duplicates = [name for name, canonical in replacements["transform"].items() if canonical == item.name]
        if not duplicates:
            transforms.append(item)
            continue
        by_name = {value.name: value for value in snapshot.transforms}
        positive = []
        negative = []
        for name in [item.name, *sorted(duplicates)]:
            positive.extend(by_name[name].positive_examples)
            negative.extend(by_name[name].negative_examples)
        positive = list({_json(value.model_dump(mode="json")): value for value in positive}.values())
        negative = list({_json(value.model_dump(mode="json")): value for value in negative}.values())
        transforms.append(item.model_copy(update={"positive_examples": positive, "negative_examples": negative}))
    profiles = []
    for profile in snapshot.normalization_profiles:
        rules = [
            rule.model_copy(update={
                "lookup": replacements["lookup"].get(rule.lookup, rule.lookup),
                "transform": replacements["transform"].get(rule.transform, rule.transform),
            })
            for rule in profile.rules
        ]
        components = {item.name: item for item in snapshot.normalization_components}
        bindings = []
        for binding in profile.components:
            name = replacements["component"].get(binding.component, binding.component)
            bindings.append(binding.model_copy(update={
                "component": name,
                "component_hash": components[name].component_hash,
            }))
        profiles.append(profile.model_copy(update={"rules": rules, "components": bindings}))
    candidate = snapshot.model_copy(update={
        "lookups": [item for item in snapshot.lookups if item.name not in replacements["lookup"]],
        "transforms": transforms,
        "normalization_components": [item for item in snapshot.normalization_components if item.name not in replacements["component"]],
        "normalization_profiles": profiles,
    })
    return candidate, {
        "status": "compacted",
        "removed": removed,
        "count": sum(len(items) for items in removed.values()),
    }


def refresh_parser_pins(parser_snapshot: RegistrySnapshot, snapshot: NormalizationSnapshot) -> tuple[NormalizationSnapshot, list[str]]:
    parsers = {item.parser_id: item for item in parser_snapshot.parsers}
    refreshed = []
    profiles = []
    for profile in snapshot.normalization_profiles:
        parser = parsers.get(profile.parser_id)
        if parser is None:
            profiles.append(profile)
            continue
        schema = parser_output_contract(parser, parser_snapshot.version).schema_version
        if profile.parser_release != parser_snapshot.version or profile.parser_schema_version != schema:
            refreshed.append(profile.parser_id)
            profile = profile.model_copy(update={
                "parser_release": parser_snapshot.version,
                "parser_schema_version": schema,
            })
        profiles.append(profile)
    return snapshot.model_copy(update={"normalization_profiles": profiles}), sorted(refreshed)


def _replay_cases(snapshot: NormalizationSnapshot) -> list[tuple[str, object]]:
    from normalization.research import list_evidence
    cases = []
    for profile in snapshot.normalization_profiles:
        cases.extend((profile.parser_id, case) for case in profile.evidence)
    profile_ids = {profile.parser_id for profile in snapshot.normalization_profiles}
    for evidence in list_evidence(limit=100000):
        if evidence["parser_id"] not in profile_ids:
            continue
        from normalization.schemas import NormalizationEvidence
        cases.append((evidence["parser_id"], NormalizationEvidence(
            raw=evidence["raw"],
            context=evidence["context"],
            expected=evidence["expected"],
            exact=bool(evidence["expected"]),
        )))
    unique = {}
    for parser_id, case in cases:
        unique[(parser_id, case.raw, _json(case.context.model_dump(mode="json")))] = (parser_id, case)
    return list(unique.values())


def replay_equivalence(
    parser_snapshot: RegistrySnapshot,
    before: NormalizationSnapshot,
    after: NormalizationSnapshot,
) -> dict:
    checks = 0
    issues = []
    for parser_id, case in _replay_cases(before):
        previous = normalize(parser_snapshot, before, parser_id, case.raw, case.context)
        current = normalize(parser_snapshot, after, parser_id, case.raw, case.context)
        checks += 1
        if not previous.ok:
            if current.ok:
                continue
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "inactive_baseline_changed", "before": previous.errors, "after": current.errors})
            continue
        comparable_before = previous.model_dump(mode="json", exclude={"lineage"})
        comparable_after = current.model_dump(mode="json", exclude={"lineage"})
        if comparable_before != comparable_after:
            issues.append({"parser_id": parser_id, "raw": case.raw, "error": "normalization_behavior_changed"})
    return {"ok": not issues, "checks": checks, "issues": issues}


def cleanup_published_drafts() -> dict:
    from normalization.database import NormalizationDraftRecord, NormalizationReleaseRecord, session_scope
    with session_scope() as session:
        records = session.scalars(select(NormalizationDraftRecord).where(
            NormalizationDraftRecord.status == "published",
        )).all()
        deleted = []
        for record in records:
            version = record.report.get("version")
            release = session.get(NormalizationReleaseRecord, version)
            if release is None:
                continue
            draft_hash = NormalizationSnapshot.model_validate(record.payload).content_hash()
            if release.content_hash != draft_hash:
                continue
            deleted.append(record.draft_id)
            session.delete(record)
        return {"ok": True, "deleted": len(deleted), "draft_ids": deleted}


def process_feedback(parser_snapshot: RegistrySnapshot, normalization_snapshot: NormalizationSnapshot | None = None) -> dict:
    from normalization.feedback import list_feedback, resolve_feedback
    from normalization.storage import get_requirement
    resolved = []
    deferred = []
    for item in list_feedback("open"):
        requirement_id = item.get("details", {}).get("requirement_id")
        stored = get_requirement(requirement_id) if item["category"] == "extraction_requirement" and requirement_id else None
        requirement = stored["requirement"] if stored else None
        if requirement is not None and requirement.status == "active" and requirement.parser_release == parser_snapshot.version:
            result = resolve_feedback(item["id"], f"Extraction requirement is active on Parser release {parser_snapshot.version}.")
            if result.get("ok"):
                resolved.append(item["id"])
                continue
        if item["category"] == "unsupported_transform" and normalization_snapshot is not None and "timestamp" in item["summary"].lower():
            remaining = [item for item in semantic_candidates(parser_snapshot, normalization_snapshot) if item["kind"] == "missing_event_timestamp"]
            if not remaining:
                result = resolve_feedback(item["id"], "Dream added timestamp_parts_v1 and verified absolute timestamps on replay.")
                if result.get("ok"):
                    resolved.append(item["id"])
                    continue
        deferred.append({
            "feedback_id": item["id"],
            "category": item["category"],
            "reason": "No safe automatic Normalizer action; feedback remains open.",
        })
    return {"ok": True, "resolved": resolved, "deferred": deferred}


def _record_run(parser_snapshot: RegistrySnapshot, snapshot: NormalizationSnapshot, report: dict) -> None:
    from normalization.database import NormalizationDreamRunRecord, session_scope, utcnow
    with session_scope() as session:
        session.add(NormalizationDreamRunRecord(
            applied=bool(report.get("application")),
            base_release=snapshot.version,
            parser_release=parser_snapshot.version,
            status="passed" if report.get("application", {}).get("ok", True) else "failed",
            report=report,
            created_at=utcnow(),
        ))


def run_dream(
    parser_snapshot: RegistrySnapshot,
    snapshot: NormalizationSnapshot,
    apply: bool = False,
    localization_model=None,
    researcher=None,
    discovery_model=None,
    force_discovery: bool = False,
) -> dict:
    from normalization.batch import normalization_queue
    from normalization.localization import apply_localization
    from normalization.research import list_evidence, list_research
    from normalization.runtime import validate_normalization
    from normalization.storage import load_active, save_draft, publish_draft
    from parser_registry.engine import validate_snapshot

    analysis = consolidation_report(parser_snapshot, snapshot)
    analysis["summary"]["stored_evidence"] = len(list_evidence(limit=100000))
    analysis["summary"]["research_records"] = len(list_research(limit=100000))
    analysis["summary"]["research_queue"] = len(normalization_queue(parser_snapshot, snapshot))
    if not apply:
        return analysis

    from normalization.discovery import discover_semantic_issues, merge_candidates
    has_semantic_signal = any(item["kind"] in {"semantic_value_drift", "missing_event_timestamp"} for item in analysis["candidates"])
    if force_discovery or has_semantic_signal:
        discovery = discover_semantic_issues(parser_snapshot, snapshot, discovery_model or localization_model)
    else:
        discovery = {
            "ok": True,
            "status": "skipped_no_semantic_signal",
            "candidates": [],
            "model_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
    if not discovery["ok"]:
        analysis["read_only"] = False
        analysis["can_apply"] = True
        analysis["application"] = {
            "ok": False,
            "discovery": discovery,
            "publication": {"ok": True, "status": "unchanged", "version": snapshot.version},
            "deferred_research": normalization_queue(parser_snapshot, snapshot),
        }
        analysis["summary"]["applied_ok"] = False
        _record_run(parser_snapshot, snapshot, analysis)
        return analysis
    merge_candidates(analysis, discovery["candidates"])

    candidate, compaction = compact_definitions(snapshot)
    candidate, refreshed = refresh_parser_pins(parser_snapshot, candidate)
    compaction["refreshed_profiles"] = refreshed
    from normalization.semantic_maintenance import compact_semantic_structures, semantic_replay_equivalence
    selected_semantic = [item for item in analysis["candidates"] if item["kind"] in {"semantic_value_drift", "missing_event_timestamp"}]
    candidate, semantic = compact_semantic_structures(
        parser_snapshot,
        candidate,
        selected_semantic,
    )
    from normalization.semantic_maintenance import extract_shared_components
    candidate, semantic["components"] = extract_shared_components(candidate)
    candidate, localization = apply_localization(candidate, localization_model)
    if selected_semantic:
        equivalence = semantic_replay_equivalence(
            parser_snapshot,
            snapshot,
            candidate,
            require_timestamps=any(item["kind"] == "missing_event_timestamp" for item in selected_semantic),
            default_context=next((item.get("context") for item in selected_semantic if item["kind"] == "missing_event_timestamp"), None),
            canonical_fields={item["field"] for item in selected_semantic if item["kind"] == "semantic_value_drift"},
        )
    else:
        temporal_context = next(
            (
                case.context
                for profile in snapshot.normalization_profiles
                for case in profile.evidence
                if case.context.timezone
            ),
            None,
        )
        equivalence = semantic_replay_equivalence(
            parser_snapshot,
            snapshot,
            candidate,
            default_context=temporal_context,
            canonical_fields=set(),
        )
    parser_report = validate_snapshot(parser_snapshot)
    issues = validate_normalization(parser_snapshot, candidate)
    publication = {"ok": True, "status": "unchanged", "version": snapshot.version}
    if semantic["ok"] and localization["ok"] and equivalence["ok"] and parser_report["ok"] and not issues and candidate.content_hash() != snapshot.content_hash():
        saved = save_draft(candidate.model_copy(update={"version": 0}), base_release=snapshot.version, parser_release=parser_snapshot.version)
        publication = publish_draft(saved["draft_id"], parser_snapshot) if saved.get("ok") else saved
    elif issues or not parser_report["ok"]:
        publication = {"ok": False, "error": "normalization_validation_failed", "issues": [*parser_report["issues"], *issues]}
    feedback = process_feedback(parser_snapshot, load_active())
    cleanup = cleanup_published_drafts()
    application = {
        "ok": all([semantic["ok"], localization["ok"], equivalence["ok"], publication.get("ok", False), feedback["ok"], cleanup["ok"]]),
        "compaction": compaction,
        "discovery": discovery,
        "semantic_compaction": semantic,
        "localization": localization,
        "equivalence": equivalence,
        "publication": publication,
        "feedback": feedback,
        "draft_cleanup": cleanup,
        "deferred_research": normalization_queue(parser_snapshot, snapshot),
    }
    analysis["read_only"] = False
    analysis["can_apply"] = True
    analysis["application"] = application
    analysis["summary"]["applied_ok"] = application["ok"]
    _record_run(parser_snapshot, snapshot, analysis)
    return analysis
