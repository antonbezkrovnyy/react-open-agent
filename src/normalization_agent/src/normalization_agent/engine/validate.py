"""Валидация релиза нормализации против active release парсеров.

Каждый evidence-кейс прогоняется через normalize: профиль валиден, только если его же
правила дают ожидаемый выход; ссылки (field/lookup/transform/value_set) проверяются
по реестру. Возвращает список issues (пусто = ок), чаты и БД не трогает.
"""
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.engine.normalize import (
    coerce_type,
    expand_profile_rules,
    normalize,
    run_transform,
    same_value,
)
from normalization_agent.engine.transforms import TRANSFORM_IMPLEMENTATIONS, TransformError
from parser_agent.domain import RegistrySnapshot
from parser_agent.domain.models.contracts import parser_output_contract


def validate_normalization(parser_snapshot: RegistrySnapshot, normalization_snapshot: NormalizationSnapshot) -> list[dict]:
    issues = []

    def add(error: str, **details):
        issues.append({"kind": "normalization", "error": error, **details})

    fields = {item.name: item for item in normalization_snapshot.normalization_fields}
    value_sets = {item.name: item for item in normalization_snapshot.value_sets}
    lookups = {item.name: item for item in normalization_snapshot.lookups}
    transforms = {item.name: item for item in normalization_snapshot.transforms}
    components = {item.name: item for item in normalization_snapshot.normalization_components}
    parsers = {item.parser_id: item for item in parser_snapshot.parsers}
    for collection_name, collection, mapping in (
        ("normalization_fields", normalization_snapshot.normalization_fields, fields),
        ("value_sets", normalization_snapshot.value_sets, value_sets),
        ("lookups", normalization_snapshot.lookups, lookups),
        ("transforms", normalization_snapshot.transforms, transforms),
        ("normalization_components", normalization_snapshot.normalization_components, components),
    ):
        if len(collection) != len(mapping):
            add(f"duplicate_{collection_name}")
    profile_ids = [profile.parser_id for profile in normalization_snapshot.normalization_profiles]
    duplicate_parser_ids = {parser_id for parser_id in profile_ids if profile_ids.count(parser_id) > 1}
    if duplicate_parser_ids:
        add("duplicate_normalization_profile", parser_ids=sorted(duplicate_parser_ids))
    for component in normalization_snapshot.normalization_components:
        if not component.component_hash or component.component_hash != component.content_hash():
            add("invalid_component_hash", name=component.name)
    for kind, collection in (
        ("field", normalization_snapshot.normalization_fields),
        ("value_set", normalization_snapshot.value_sets),
        ("lookup", normalization_snapshot.lookups),
        ("transform", normalization_snapshot.transforms),
    ):
        for item in collection:
            if not item.id or item.id != item.identified().id:
                add("brick_id_mismatch", kind=kind, name=item.name)
    aliases = {}
    field_names = set(fields)
    for field in normalization_snapshot.normalization_fields:
        if field.value_set is not None and field.value_set not in value_sets:
            add("unknown_value_set", field=field.name, name=field.value_set)
        for alias in field.aliases:
            if alias in field_names or (alias in aliases and aliases[alias] != field.name):
                add("field_alias_conflict", field=field.name, name=alias)
            aliases[alias] = field.name
        if field.value_set in value_sets:
            for item in value_sets[field.value_set].values:
                try:
                    coerce_type(field.type, item.value)
                except TransformError:
                    add("value_set_type_mismatch", field=field.name, name=field.value_set)
    for transform in normalization_snapshot.transforms:
        if transform.implementation not in TRANSFORM_IMPLEMENTATIONS:
            add("unsupported_transform", name=transform.name)
            continue
        for case in transform.positive_examples:
            try:
                actual = run_transform(transform, case.input, case.context)
            except TransformError as error:
                add("transform_positive_evidence", name=transform.name, error_detail=str(error))
            else:
                if not same_value(actual, case.expected):
                    add("transform_positive_mismatch", name=transform.name, expected=case.expected, actual=actual)
        for case in transform.negative_examples:
            try:
                run_transform(transform, case.input, case.context)
            except TransformError as error:
                if str(error) != case.error:
                    add("transform_negative_error_mismatch", name=transform.name, expected=case.error, actual=str(error))
            else:
                add("transform_negative_evidence", name=transform.name)
    for profile in normalization_snapshot.normalization_profiles:
        if profile.parser_id in duplicate_parser_ids:
            continue
        if profile.parser_id not in parsers:
            add("normalization_parser_not_found", parser_id=profile.parser_id)
            continue
        if profile.parser_release != parser_snapshot.version:
            add(
                "parser_release_mismatch",
                parser_id=profile.parser_id,
                expected=profile.parser_release,
                actual=parser_snapshot.version,
            )
            continue
        schema_version = parser_output_contract(parsers[profile.parser_id], parser_snapshot.version).schema_version
        if not profile.parser_schema_version:
            add("parser_schema_version_required", parser_id=profile.parser_id)
            continue
        if profile.parser_schema_version != schema_version:
            add(
                "parser_schema_version_mismatch",
                parser_id=profile.parser_id,
                expected=profile.parser_schema_version,
                actual=schema_version,
            )
            continue
        rules, expansion_errors = expand_profile_rules(normalization_snapshot, profile)
        if expansion_errors:
            for error in expansion_errors:
                add("component_binding_error", parser_id=profile.parser_id, error_detail=error)
            continue
        mapped_fields = set()
        for rule in rules:
            mapped_fields.add(rule.field)
            field = fields.get(rule.field)
            if field is None:
                add("unknown_field", parser_id=profile.parser_id, field=rule.field)
                continue
            if rule.lookup is not None and rule.lookup not in lookups:
                add("unknown_lookup", parser_id=profile.parser_id, field=rule.field, name=rule.lookup)
            if rule.transform is not None and rule.transform not in transforms:
                add("unknown_transform", parser_id=profile.parser_id, field=rule.field, name=rule.transform)
            if rule.transform in transforms and rule.output is not None:
                transform = transforms[rule.transform]
                if rule.output not in transform.output_fields:
                    add("unknown_transform_output", parser_id=profile.parser_id, field=rule.field, name=rule.output)
                elif transform.output_fields[rule.output] != field.type:
                    add("transform_field_type_mismatch", parser_id=profile.parser_id, field=rule.field)
            if profile.allowed_fields and rule.field not in profile.allowed_fields:
                add("forbidden_normalized_field", parser_id=profile.parser_id, field=rule.field)
        for required in profile.required_fields:
            if required not in mapped_fields:
                add("required_field_has_no_mapping", parser_id=profile.parser_id, field=required)
        for allowed in profile.allowed_fields:
            if allowed not in fields:
                add("unknown_allowed_field", parser_id=profile.parser_id, field=allowed)
        evidenced_fields = {
            name
            for case in profile.evidence
            for name in case.expected
        }
        for field in sorted(mapped_fields - evidenced_fields):
            add("missing_normalized_evidence", parser_id=profile.parser_id, field=field)
        for case in profile.evidence:
            result = normalize(parser_snapshot, normalization_snapshot, profile.parser_id, case.raw, case.context)
            if not result.ok:
                add("normalization_positive_evidence", parser_id=profile.parser_id, raw=case.raw, errors=result.errors)
                continue
            for name, expected in case.expected.items():
                if name not in result.normalized or not same_value(result.normalized[name], expected):
                    add(
                        "normalized_value_mismatch",
                        parser_id=profile.parser_id,
                        raw=case.raw,
                        field=name,
                        expected=expected,
                        actual=result.normalized.get(name),
                    )
            if case.exact:
                for name in sorted(set(result.normalized) - set(case.expected)):
                    add("unexpected_normalized_field", parser_id=profile.parser_id, raw=case.raw, field=name)
            if case.lineage_required:
                lineage_fields = {item.field for item in result.lineage}
                for name in result.normalized:
                    if name not in lineage_fields:
                        add("missing_lineage", parser_id=profile.parser_id, raw=case.raw, field=name)
        for raw in profile.negative_evidence:
            result = normalize(parser_snapshot, normalization_snapshot, profile.parser_id, raw)
            if result.ok:
                add("normalization_negative_evidence", parser_id=profile.parser_id, raw=raw)
    return issues
