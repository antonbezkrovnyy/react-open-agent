from collections import Counter, defaultdict
import json
import re

from normalization.extraction import raw_literal
from normalization.runtime import expand_profile_rules, normalize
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
    for profile in snapshot.normalization_profiles:
        evidence_results = {}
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
            if rule.kind not in {"capture", "lookup", "computed"} or not rule.source.startswith("$."):
                continue
            source_field = rule.source[2:].split("/", 1)[0]
            cases = []
            for case in profile.evidence:
                evidence_key = (case.raw, _json(case.context.model_dump(mode="json")))
                if evidence_key not in evidence_results:
                    evidence_results[evidence_key] = normalize(parser_snapshot, snapshot, profile.parser_id, case.raw, case.context)
                result = evidence_results[evidence_key]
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
        },
        "candidates": candidates,
        "note": "Объективные сигналы Normalization Registry для review; parser grammar и активные releases не изменяются.",
    }
