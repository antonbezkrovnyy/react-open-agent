"""Pure deterministic executor for Factory Core and declarative subject-matter modules."""

import copy
import ipaddress
import json
import math
import re
from datetime import datetime, timezone
from typing import Iterable, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from taxonomy_agent.domain.models.factory import (
    FACTORY_CORE_SCHEMA_VERSION,
    FACTORY_ORIGIN_MODULE,
    FactoryAppliedModule,
    FactoryCondition,
    FactoryCore,
    FactoryEventType,
    FactoryEventTypeDictionary,
    FactoryExecutionResult,
    FactoryInput,
    FactoryLineage,
    FactoryMappingDefinition,
    FactoryMappingRule,
    FactoryModuleDefinition,
    FactoryPublicationResult,
    FactoryRegistryDraft,
    FactoryReleaseIdentities,
    FactoryResult,
    FactorySnapshot,
)
from taxonomy_agent.domain.models.mapping import ObservedNormalizedField, TaxonomyObservation
from taxonomy_agent.engine.mapping import same_value


_CORE_TARGET_TYPES = {
    "event_timestamp": "timestamp",
    "event_type": "event_type",
    "event_severity": "severity",
    "message": "string",
}
_CORE_OPTIONAL_ORDER = ("event_timestamp", "event_type", "event_severity", "message")
_SEVERITIES = frozenset({"debug", "info", "warning", "error", "critical"})
_SEVERITY_RANK = {name: index for index, name in enumerate(("debug", "info", "warning", "error", "critical"))}
_TRANSFORMS = frozenset({"lowercase", "strip_trailing_dot"})
_MISSING = object()


def _unique(errors: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(errors))


def _value_map_key(value: object) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return f"<{type(value).__name__}>"


def _invalid_type(target: str, expected: str, value: object) -> str:
    return f"factory_invalid_field_type:{target}:{expected}:{_value_map_key(value)}"


def _parse_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _convert_value(
    value: object,
    field_type: str,
    target: str,
    mapping_timezone: str | None,
    *,
    timestamp_string: bool,
) -> tuple[object | None, str | None]:
    """Apply only documented representation conversions, never semantic coercion."""
    if field_type == "timestamp":
        parsed = _parse_datetime(value)
        if parsed is None:
            return None, f"invalid_datetime:{target}"
        if parsed.utcoffset() is None:
            if mapping_timezone is None:
                return None, f"naive_datetime_requires_timezone:{target}"
            try:
                parsed = parsed.replace(tzinfo=ZoneInfo(mapping_timezone))
            except ZoneInfoNotFoundError:
                return None, f"invalid_mapping_timezone:{target}:{mapping_timezone}"
        converted = parsed.astimezone(timezone.utc)
        if timestamp_string:
            return converted.isoformat().replace("+00:00", "Z"), None
        return converted, None
    if field_type == "string":
        return (value, None) if isinstance(value, str) else (None, _invalid_type(target, field_type, value))
    if field_type == "integer":
        valid = type(value) is int and -(2**63) <= value <= 2**63 - 1
        return (value, None) if valid else (None, _invalid_type(target, field_type, value))
    if field_type == "number":
        valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        return (value, None) if valid else (None, _invalid_type(target, field_type, value))
    if field_type == "boolean":
        return (value, None) if type(value) is bool else (None, _invalid_type(target, field_type, value))
    if field_type == "ip":
        if not isinstance(value, str):
            return None, _invalid_type(target, field_type, value)
        try:
            converted_ip = str(ipaddress.ip_address(value))
        except ValueError:
            return None, f"invalid_ip:{target}:{value}"
        return converted_ip, None
    if field_type == "json":
        if not isinstance(value, (dict, list)):
            return None, _invalid_type(target, field_type, value)
        try:
            json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            return None, _invalid_type(target, field_type, value)
        return copy.deepcopy(value), None
    return None, _invalid_type(target, field_type, value)


def _resolve_event_types(
    value: object,
    dictionary: FactoryEventTypeDictionary,
) -> tuple[list[str] | None, list[str], list[str]]:
    raw_candidates = value if isinstance(value, list) else [value]
    if any(not isinstance(item, str) for item in raw_candidates):
        return None, [], [_invalid_type("event_type", "string_or_string_list", value)]
    candidates = [item for item in raw_candidates if isinstance(item, str)]
    canonical_by_alias: dict[str, str] = {}
    for item in dictionary.values:
        canonical_by_alias[item.value] = item.value
        for alias in item.aliases:
            canonical_by_alias[alias] = item.value
    resolved: set[str] = set()
    aliases: set[str] = set()
    errors: list[str] = []
    for candidate in candidates:
        canonical = canonical_by_alias.get(candidate)
        if canonical is None:
            errors.append(f"factory_event_type_unknown:event_type:{candidate}")
            continue
        resolved.add(canonical)
        if canonical != candidate:
            aliases.add(candidate)
    if errors:
        return None, [], sorted(errors)
    return sorted(resolved), sorted(aliases), []


def _apply_generic_transforms(value: object, transforms: Iterable[str], target: str) -> tuple[object, str | None]:
    for transform in transforms:
        if transform not in _TRANSFORMS:
            return None, f"factory_unsupported_transform:{target}:{transform}"
        if not isinstance(value, str):
            return None, _invalid_type(target, "string", value)
        if transform == "lowercase":
            value = value.lower()
        else:
            value = value.removesuffix(".")
    return value, None


def _produce_rule(
    rule: FactoryMappingRule,
    *,
    target: str,
    field_type: str,
    normalized: dict[str, ObservedNormalizedField],
    dictionary: FactoryEventTypeDictionary,
    timestamp_string: bool,
) -> tuple[object, FactoryLineage | None, list[str]]:
    if rule.source_kind == "normalized_field":
        if rule.source is None:
            return None, None, [f"factory_invalid_mapping_source:{target}"]
        observed = normalized.get(rule.source)
        if observed is None:
            return _MISSING, None, []
        source_value = copy.deepcopy(observed.value)
        upstream = observed.lineage
    else:
        if rule.constant is None:
            return None, None, [f"factory_invalid_mapping_source:{target}"]
        source_value = copy.deepcopy(rule.constant)
        upstream = None
    value = copy.deepcopy(source_value)
    value, transform_error = _apply_generic_transforms(value, rule.transforms, target)
    if transform_error is not None:
        return None, None, [transform_error]
    value_map_key: str | None = None
    if rule.value_map is not None:
        value_map_key = _value_map_key(value)
        if value_map_key not in rule.value_map:
            return None, None, [f"unmapped_value:{target}:{value_map_key}"]
        value = copy.deepcopy(rule.value_map[value_map_key])
    aliases: list[str] = []
    if field_type == "event_type":
        resolved, aliases, errors = _resolve_event_types(value, dictionary)
        if errors:
            return None, None, errors
        value = resolved
    elif field_type == "severity":
        if not isinstance(value, str) or value not in _SEVERITIES:
            return None, None, [_invalid_type(target, field_type, value)]
    else:
        converted, error = _convert_value(
            value,
            field_type,
            target,
            rule.timezone,
            timestamp_string=timestamp_string,
        )
        if error is not None:
            return None, None, [error]
        value = converted
    lineage = FactoryLineage(
        field=target,
        value=copy.deepcopy(value),
        source_kind=rule.source_kind,
        source_value=source_value,
        normalized_field=rule.source if rule.source_kind == "normalized_field" else None,
        constant=copy.deepcopy(rule.constant) if rule.source_kind == "constant" else None,
        value_map=copy.deepcopy(rule.value_map),
        value_map_key=value_map_key,
        transforms=list(rule.transforms),
        timezone=rule.timezone if field_type == "timestamp" else None,
        normalized_lineage=upstream,
        resolved_event_type_aliases=aliases,
    )
    return value, lineage, []


def _rule_errors(rule: FactoryMappingRule, target: str) -> list[str]:
    errors: list[str] = []
    if rule.source_kind == "normalized_field":
        if rule.source is None or rule.constant is not None:
            errors.append(f"factory_invalid_mapping_source:{target}")
    elif rule.source is not None or rule.constant is None:
        errors.append(f"factory_invalid_mapping_source:{target}")
    for transform in rule.transforms:
        if transform not in _TRANSFORMS:
            errors.append(f"factory_unsupported_transform:{target}:{transform}")
    if rule.timezone is not None:
        try:
            ZoneInfo(rule.timezone)
        except ZoneInfoNotFoundError:
            errors.append(f"invalid_mapping_timezone:{target}:{rule.timezone}")
    return errors


def _core_definition_errors(definition: FactoryMappingDefinition) -> list[str]:
    errors: list[str] = []
    targets = [rule.target for rule in definition.mappings]
    for target in sorted({target for target in targets if targets.count(target) > 1}):
        errors.append(f"factory_duplicate_mapping_target:{target}")
    for rule in definition.mappings:
        if rule.target not in _CORE_TARGET_TYPES:
            errors.append(f"factory_unknown_core_field:{rule.target}")
            continue
        errors.extend(_rule_errors(rule, rule.target))
    return errors


def _value_map_domain_errors(
    rule: FactoryMappingRule,
    target: str,
    normalized: dict[str, ObservedNormalizedField],
) -> list[str]:
    if rule.source_kind != "normalized_field" or rule.source is None or rule.value_map is None:
        return []
    observed = normalized.get(rule.source)
    if observed is None:
        return []
    if observed.allowed_values is None:
        return [f"factory_value_map_domain_required:{target}:{rule.source}"]
    expected_keys = set()
    for allowed in observed.allowed_values:
        transformed, error = _apply_generic_transforms(copy.deepcopy(allowed), rule.transforms, target)
        if error is not None:
            return [f"factory_value_map_domain_mismatch:{target}:{rule.source}"]
        expected_keys.add(_value_map_key(transformed))
    if set(rule.value_map) != expected_keys:
        return [f"factory_value_map_domain_mismatch:{target}:{rule.source}"]
    return []


def _severity_map_errors(
    rule: FactoryMappingRule,
    target: str,
    normalized: dict[str, ObservedNormalizedField],
    check_direct_domain: bool,
) -> list[str]:
    if target != "event_severity":
        return []
    if rule.value_map is None:
        if not check_direct_domain:
            return []
        observed = normalized.get(rule.source) if rule.source_kind == "normalized_field" and rule.source is not None else None
        if observed is not None and observed.allowed_values is not None and any(
            not isinstance(value, str) or value not in _SEVERITIES
            for value in observed.allowed_values
        ):
            return [f"factory_value_map_domain_required:{target}:{rule.source}"]
        return []
    errors = [
        _invalid_type(target, "severity", value)
        for value in rule.value_map.values()
        if not isinstance(value, str) or value not in _SEVERITIES
    ]
    if errors:
        return errors
    numeric_keys = []
    for key in rule.value_map:
        try:
            value = json.loads(key)
        except json.JSONDecodeError:
            return []
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return []
        numeric_keys.append(float(value))
    ranks = [_SEVERITY_RANK[cast(str, rule.value_map[key])] for key in rule.value_map]
    ordered = sorted(zip(numeric_keys, ranks, strict=True))
    if any(current[1] < previous[1] for previous, current in zip(ordered, ordered[1:])):
        errors.append(f"factory_severity_map_nonmonotonic:{target}:{rule.source}")
    return errors


def _condition_errors(module: str, group: str, index: int, condition: FactoryCondition) -> list[str]:
    operators = [condition.equals is not None, condition.one_of is not None, condition.present is not None,
                 condition.field_type is not None]
    if sum(operators) != 1:
        return [f"factory_condition_invalid:{module}:{group}:{index}:{condition.field}"]
    return []


def _module_definition_errors(module: FactoryModuleDefinition) -> list[str]:
    errors: list[str] = []
    if module.content_hash != module.compute_content_hash():
        errors.append("factory_content_hash_mismatch")
    field_names = [field.name for field in module.fields]
    for name in sorted({name for name in field_names if field_names.count(name) > 1}):
        errors.append(f"factory_module_definition_invalid:{module.name}:duplicate_field:{name}")
    canonical_fields = set(field_names)
    for field in sorted(module.fields, key=lambda item: item.name):
        aliases = field.aliases
        for alias in sorted(set(aliases)):
            if aliases.count(alias) > 1 or alias in canonical_fields:
                errors.append(f"factory_module_definition_invalid:{module.name}:field_alias_conflict:{alias}")
    targets = [rule.target for rule in module.mappings]
    for target in sorted({target for target in targets if targets.count(target) > 1}):
        errors.append(f"factory_duplicate_mapping_target:{module.name}.{target}")
    for rule in module.mappings:
        qualified = f"{module.name}.{rule.target}"
        if rule.target not in canonical_fields:
            errors.append(f"factory_module_definition_invalid:{module.name}:unknown_target:{rule.target}")
        else:
            errors.extend(_rule_errors(rule, qualified))
    for name in sorted(canonical_fields.difference(targets)):
        errors.append(f"factory_module_definition_invalid:{module.name}:missing_mapping:{name}")
    for group, conditions in (("all_of", module.applicability.all_of), ("none_of", module.applicability.none_of)):
        for index, condition in enumerate(conditions):
            errors.extend(_condition_errors(module.name, group, index, condition))
    return errors


def _dictionary_token(value: str) -> str:
    """Normalize spelling only for duplicate detection, never for emitted dictionary values."""
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")


def _registry_errors(snapshot: FactorySnapshot) -> list[str]:
    errors: list[str] = []
    if snapshot.content_hash != snapshot.compute_content_hash():
        errors.append("factory_content_hash_mismatch")
    if snapshot.event_types.content_hash != snapshot.event_types.compute_content_hash():
        errors.append("factory_content_hash_mismatch")
    values = snapshot.event_types.values
    canonical_values = [item.value for item in values]
    for value in sorted({value for value in canonical_values if canonical_values.count(value) > 1}):
        errors.append(f"factory_dictionary_conflict:{value}")
    canonical_set = set(canonical_values)
    for item in sorted(values, key=lambda entry: entry.value):
        for alias in sorted(set(item.aliases)):
            if item.aliases.count(alias) > 1 or alias in canonical_set:
                errors.append(f"factory_dictionary_conflict:{alias}")
        for ref in sorted(set(item.module_refs)):
            if item.module_refs.count(ref) > 1:
                errors.append(f"factory_dictionary_conflict:{item.value}:module_ref:{ref}")
    aliases_to_types = [(alias, item.value) for item in values for alias in item.aliases]
    for alias in sorted({alias for alias, _ in aliases_to_types}):
        owners = {value for candidate, value in aliases_to_types if candidate == alias}
        if len(owners) > 1:
            errors.append(f"factory_dictionary_conflict:{alias}")
    spelling_variants = [(item.value, item.value) for item in values]
    spelling_variants.extend((alias, item.value) for item in values for alias in item.aliases)
    tokens = {_dictionary_token(surface) for surface, _ in spelling_variants}
    for token in sorted(tokens):
        matching = [(surface, owner) for surface, owner in spelling_variants if _dictionary_token(surface) == token]
        if len(matching) > 1:
            errors.append(f"factory_dictionary_conflict:{token}")
    module_names = [module.name for module in snapshot.modules]
    if FACTORY_ORIGIN_MODULE not in module_names:
        errors.append(f"factory_required_module_missing:{FACTORY_ORIGIN_MODULE}")
    for name in sorted({name for name in module_names if module_names.count(name) > 1}):
        errors.append(f"factory_module_definition_invalid:{name}:duplicate_name")
    canonical_modules = set(module_names)
    for item in sorted(values, key=lambda entry: entry.value):
        for ref in sorted(set(item.module_refs).difference(canonical_modules)):
            errors.append(f"factory_module_reference_unknown:{item.value}:{ref}")
    for module in sorted(snapshot.modules, key=lambda item: item.name):
        errors.extend(_module_definition_errors(module))
        for alias in sorted(set(module.aliases)):
            if module.aliases.count(alias) > 1 or alias in canonical_modules:
                errors.append(f"factory_module_definition_invalid:{module.name}:alias_conflict:{alias}")
    module_aliases = [(alias, module.name) for module in snapshot.modules for alias in module.aliases]
    for alias in sorted({alias for alias, _ in module_aliases}):
        owners = {name for candidate, name in module_aliases if candidate == alias}
        if len(owners) > 1:
            errors.append(f"factory_module_definition_invalid:{sorted(owners)[0]}:alias_conflict:{alias}")
    mapping_keys = [(item.parser_id, item.normalization_release) for item in snapshot.mappings]
    for parser_id, release in sorted(set(mapping_keys)):
        if mapping_keys.count((parser_id, release)) > 1:
            errors.append(f"factory_mapping_conflict:{parser_id}:{release}")
    for definition in sorted(snapshot.mappings, key=lambda item: (item.parser_id, item.normalization_release)):
        errors.extend(_core_definition_errors(definition))
    return _unique(errors)


def _condition_matches(condition: FactoryCondition, normalized: dict[str, ObservedNormalizedField]) -> bool:
    observed = normalized.get(condition.field)
    if condition.present is not None:
        return (observed is not None and observed.value is not None) == condition.present
    if observed is None:
        return False
    if condition.field_type is not None:
        return observed.type == condition.field_type
    if condition.one_of is not None:
        return any(same_value(observed.value, candidate) for candidate in condition.one_of)
    if condition.equals is not None:
        return same_value(observed.value, condition.equals)
    return False


def _module_applicable(module: FactoryModuleDefinition, observation: TaxonomyObservation) -> bool:
    parser = observation.parser
    if module.applicability.parser_ids and parser.parser_id not in module.applicability.parser_ids:
        return False
    if module.applicability.families and parser.family not in module.applicability.families:
        return False
    normalized = {item.name: item for item in observation.normalized}
    if not all(_condition_matches(condition, normalized) for condition in module.applicability.all_of):
        return False
    return not any(_condition_matches(condition, normalized) for condition in module.applicability.none_of)


def _apply_module(
    module: FactoryModuleDefinition,
    observation: TaxonomyObservation,
    dictionary: FactoryEventTypeDictionary,
) -> tuple[bool, FactoryAppliedModule | None, list[FactoryLineage], list[str]]:
    """Apply one candidate generically and discard the entire module on any field error."""
    if not _module_applicable(module, observation):
        return False, None, [], []
    normalized = {item.name: item for item in observation.normalized}
    rules = {rule.target: rule for rule in module.mappings}
    values: dict[str, object] = {}
    lineage: list[FactoryLineage] = []
    errors: list[str] = []
    for rule in module.mappings:
        errors.extend(_value_map_domain_errors(rule, f"{module.name}.{rule.target}", normalized))
    if errors:
        return True, None, [], errors
    for field in sorted(module.fields, key=lambda item: item.name):
        target = f"{module.name}.{field.name}"
        value, provenance, field_errors = _produce_rule(
            rules[field.name],
            target=target,
            field_type=field.type,
            normalized=normalized,
            dictionary=dictionary,
            timestamp_string=True,
        )
        errors.extend(field_errors)
        if value is _MISSING:
            if field.required:
                errors.append(f"factory_module_incomplete:{module.name}:{field.name}")
            continue
        if not field_errors:
            values[field.name] = value
            if provenance is not None:
                lineage.append(provenance)
    if errors:
        return True, None, [], errors
    applied = FactoryAppliedModule(
        name=module.name,
        description=module.description,
        fields=[field.model_copy(deep=True) for field in sorted(module.fields, key=lambda item: item.name)],
        content_hash=module.content_hash,
        values=values,
    )
    return True, applied, lineage, []


def _base_core_and_lineage(record: FactoryInput) -> tuple[FactoryCore, list[FactoryLineage]]:
    received = record.received_timestamp.astimezone(timezone.utc)
    core = FactoryCore(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        schema_version=FACTORY_CORE_SCHEMA_VERSION,
        received_timestamp=received,
        raw_reference=record.raw_reference,
        event_modules=[],
    )
    lineage = [
        FactoryLineage(field=f"core.{name}", value=value, source_kind="record_metadata", source_value=value)
        for name, value in (
            ("record_id", record.record_id),
            ("tenant_id", record.tenant_id),
            ("received_timestamp", received),
            ("raw_reference", record.raw_reference),
        )
    ]
    lineage.insert(2, FactoryLineage(
        field="core.schema_version",
        value=FACTORY_CORE_SCHEMA_VERSION,
        source_kind="constant",
        source_value=FACTORY_CORE_SCHEMA_VERSION,
        constant=FACTORY_CORE_SCHEMA_VERSION,
    ))
    return core, lineage


def _execution_result(
    snapshot: FactorySnapshot,
    record: FactoryInput,
    core: FactoryCore,
    modules: list[FactoryAppliedModule],
    lineage: list[FactoryLineage],
    errors: list[str],
) -> FactoryExecutionResult:
    errors = _unique(errors)
    return FactoryExecutionResult(
        ok=not errors,
        result=FactoryResult(
            core=core,
            applied_modules=modules,
            lineage=lineage,
            releases=FactoryReleaseIdentities(
                parser_release=record.observation.parser.parser_release,
                normalization_release=record.observation.parser.normalization_release,
                factory_release=snapshot.version,
                factory_content_hash=snapshot.content_hash,
                event_type_dictionary_version=snapshot.event_types.version,
                event_type_dictionary_content_hash=snapshot.event_types.content_hash,
            ),
        ),
        errors=errors,
    )


def _active_release_errors(snapshot: FactorySnapshot) -> list[str]:
    if snapshot.version == 0 or snapshot.event_types.version == 0:
        return ["factory_draft_version_invalid"]
    return []


def _normalized_coverage_errors(
    definition: FactoryMappingDefinition,
    snapshot: FactorySnapshot,
    record: FactoryInput,
    applied_names: set[str],
) -> list[str]:
    """Reject uncovered distinct values only from actually applied Core and module projections."""
    used_sources = {
        rule.source
        for rule in definition.mappings
        if rule.source_kind == "normalized_field" and rule.source is not None
    }
    for module in snapshot.modules:
        if module.name not in applied_names:
            continue
        used_sources.update(
            rule.source
            for rule in module.mappings
            if rule.source_kind == "normalized_field" and rule.source is not None
        )
        used_sources.update(
            condition.field
            for condition in [*module.applicability.all_of, *module.applicability.none_of]
        )
    reasons = definition.unused_normalized_reasons or {}
    errors = []
    for observed in record.observation.normalized:
        if observed.name in used_sources:
            continue
        exact_duplicate_emitted = any(
            other.name != observed.name
            and other.name in used_sources
            and same_value(other.value, observed.value)
            for other in record.observation.normalized
        )
        if not reasons.get(observed.name) or not exact_duplicate_emitted:
            errors.append(f"factory_unused_normalized_reasons_required:{observed.name}")
    return errors


def apply_factory_mapping(
    definition: FactoryMappingDefinition,
    snapshot: FactorySnapshot,
    record: FactoryInput,
    *,
    check_severity_domain: bool = True,
) -> FactoryExecutionResult:
    """Apply Core and referenced ordinary modules without I/O, defaults or RAW mapping."""
    core, lineage = _base_core_and_lineage(record)
    errors = _active_release_errors(snapshot)
    errors.extend(_registry_errors(snapshot))
    errors.extend(_core_definition_errors(definition))
    normalized = {item.name: item for item in record.observation.normalized}
    for rule in definition.mappings:
        errors.extend(_value_map_domain_errors(rule, rule.target, normalized))
        errors.extend(_severity_map_errors(rule, rule.target, normalized, check_severity_domain))
    if definition.parser_id != record.observation.parser.parser_id:
        errors.append(f"parser_id_mismatch:expected={definition.parser_id}:actual={record.observation.parser.parser_id}")
    if definition.normalization_release != record.observation.parser.normalization_release:
        errors.append(
            "normalization_release_mismatch:"
            f"expected={definition.normalization_release}:actual={record.observation.parser.normalization_release}"
        )
    if errors:
        return _execution_result(snapshot, record, core, [], lineage, errors)
    rules = {rule.target: rule for rule in definition.mappings}
    for target in _CORE_OPTIONAL_ORDER:
        rule = rules.get(target)
        if rule is None:
            continue
        value, provenance, field_errors = _produce_rule(
            rule,
            target=target,
            field_type=_CORE_TARGET_TYPES[target],
            normalized=normalized,
            dictionary=snapshot.event_types,
            timestamp_string=False,
        )
        errors.extend(field_errors)
        if value is not _MISSING and not field_errors:
            setattr(core, target, value)
            if provenance is not None:
                provenance.field = f"core.{target}"
                lineage.append(provenance)
    candidate_names = {
        ref
        for item in snapshot.event_types.values
        if item.value in core.event_type
        for ref in item.module_refs
    }
    modules: list[FactoryAppliedModule] = []
    for module in sorted(snapshot.modules, key=lambda item: item.name):
        if module.name not in candidate_names:
            continue
        _, applied, module_lineage, module_errors = _apply_module(module, record.observation, snapshot.event_types)
        errors.extend(module_errors)
        if applied is not None:
            modules.append(applied)
            lineage.extend(module_lineage)
    module_names = [module.name for module in modules]
    core.event_modules = module_names
    if module_names:
        lineage.append(FactoryLineage(
            field="core.event_modules",
            value=module_names,
            source_kind="constant",
            source_value=module_names,
            constant=module_names,
        ))
    if not errors:
        errors.extend(_normalized_coverage_errors(
            definition,
            snapshot,
            record,
            {module.name for module in modules},
        ))
    return _execution_result(snapshot, record, core, modules, lineage, errors)


def apply_factory(snapshot: FactorySnapshot, record: FactoryInput) -> FactoryExecutionResult:
    """Select the uniquely pinned Core mapping and execute the same generic module path."""
    core, lineage = _base_core_and_lineage(record)
    registry_errors = [*_active_release_errors(snapshot), *_registry_errors(snapshot)]
    if registry_errors:
        return _execution_result(snapshot, record, core, [], lineage, registry_errors)
    parser = record.observation.parser
    candidates = [
        item for item in snapshot.mappings
        if item.parser_id == parser.parser_id and item.normalization_release == parser.normalization_release
    ]
    if not candidates:
        return _execution_result(
            snapshot,
            record,
            core,
            [],
            lineage,
            [f"factory_mapping_not_found:{parser.parser_id}:{parser.normalization_release}"],
        )
    return apply_factory_mapping(candidates[0], snapshot, record)


def factory_core_matches(actual: FactoryCore, expected: FactoryCore) -> bool:
    """Compare Core values while allowing the additive event_modules field to be absent in Core v1."""
    if actual.schema_version != expected.schema_version and expected.schema_version != 1:
        return False
    actual_payload = actual.model_dump(mode="json")
    expected_payload = expected.model_dump(mode="json")
    if expected.schema_version == 1:
        actual_payload["schema_version"] = 1
        actual_payload.pop("event_modules", None)
        expected_payload.pop("event_modules", None)
    return same_value(actual_payload, expected_payload)


def factory_result_matches(actual: FactoryResult, expected: FactoryResult) -> bool:
    """Compare exact replay payloads while reading legacy archives that predate module semantic metadata."""
    if not factory_core_matches(actual.core, expected.core):
        return False
    actual_payload = actual.model_dump(mode="json")
    expected_payload = expected.model_dump(mode="json")
    actual_modules = actual_payload["applied_modules"]
    expected_modules = expected_payload["applied_modules"]
    if len(actual_modules) != len(expected_modules):
        return False
    for actual_module, expected_module, expected_definition in zip(
        actual_modules,
        expected_modules,
        expected.applied_modules,
        strict=True,
    ):
        if expected_definition.description is None:
            actual_module.pop("description", None)
        if expected_definition.fields is None:
            actual_module.pop("fields", None)
        if not same_value(actual_module, expected_module):
            return False
    actual_payload["applied_modules"] = []
    expected_payload["applied_modules"] = []
    actual_payload.pop("core")
    expected_payload.pop("core")
    return same_value(actual_payload, expected_payload)


def _evidence_diagnostic(diagnostics: list[dict] | None, payload: dict) -> None:
    """Keep model-facing evidence diagnostics bounded without hiding the original error code."""
    if diagnostics is not None and len(diagnostics) < 100:
        diagnostics.append(payload)


def validate_factory_snapshot(snapshot: FactorySnapshot, *, diagnostics: list[dict] | None = None) -> list[str]:
    """Replay exact evidence and optionally attach bounded expected/actual diagnostics to the same pass."""
    errors = _registry_errors(snapshot)
    origin = next((module for module in snapshot.modules if module.name == FACTORY_ORIGIN_MODULE), None)
    origin_sources = {
        rule.source
        for rule in (origin.mappings if origin is not None else [])
        if rule.source_kind == "normalized_field" and rule.source is not None
    }
    modules_by_name = {module.name: module for module in snapshot.modules}
    for definition in sorted(snapshot.mappings, key=lambda item: (item.parser_id, item.normalization_release)):
        for index, case in enumerate(definition.evidence):
            normalized = {item.name: item for item in case.input.observation.normalized}
            for rule in definition.mappings:
                errors.extend(_value_map_domain_errors(rule, rule.target, normalized))
                errors.extend(_severity_map_errors(rule, rule.target, normalized, False))
            actual = apply_factory_mapping(definition, snapshot, case.input, check_severity_domain=False)
            actual_modules = {module.name: module.values for module in actual.result.applied_modules}
            origin_projecting_modules = sorted(
                module.name
                for module in actual.result.applied_modules
                if module.name != FACTORY_ORIGIN_MODULE
                and any(
                    rule.source_kind == "normalized_field" and rule.source in origin_sources
                    for rule in modules_by_name[module.name].mappings
                )
            )
            if (
                snapshot.core_schema_version == FACTORY_CORE_SCHEMA_VERSION
                and actual.result.core.event_type
                and FACTORY_ORIGIN_MODULE not in actual_modules
                and origin_projecting_modules
            ):
                code = f"factory_required_module_missing:{FACTORY_ORIGIN_MODULE}"
                errors.append(code)
                _evidence_diagnostic(diagnostics, {
                    "code": code,
                    "parser_id": definition.parser_id,
                    "evidence_index": index,
                    "event_type": actual.result.core.event_type,
                    "origin_projecting_modules": origin_projecting_modules,
                    "actual_modules": actual_modules,
                })
            errors.extend(actual.errors)
            if (
                not actual.ok
                or not factory_core_matches(actual.result.core, case.expected_core)
                or not same_value(actual_modules, case.expected_modules)
            ):
                code = f"factory_mapping_evidence_mismatch:{definition.parser_id}:{index}"
                errors.append(code)
                actual_core = actual.result.core.model_dump(mode="json")
                expected_core = case.expected_core.model_dump(mode="json")
                _evidence_diagnostic(diagnostics, {
                    "code": code,
                    "parser_id": definition.parser_id,
                    "evidence_index": index,
                    "core_diff": [
                        {"field": field, "expected": expected_core.get(field), "actual": actual_core.get(field)}
                        for field in sorted(set(expected_core) | set(actual_core))
                        if not same_value(expected_core.get(field), actual_core.get(field))
                    ],
                    "expected_modules": case.expected_modules,
                    "actual_modules": actual_modules,
                    "errors": list(actual.errors),
                })
    for module in sorted(snapshot.modules, key=lambda item: item.name):
        for index, case in enumerate(module.positive_evidence):
            normalized = {item.name: item for item in case.input.normalized}
            for rule in module.mappings:
                errors.extend(_value_map_domain_errors(rule, f"{module.name}.{rule.target}", normalized))
            applicable, applied, _, replay_errors = _apply_module(module, case.input, snapshot.event_types)
            if (
                not applicable
                or replay_errors
                or applied is None
                or not same_value(applied.values, case.expected_values)
            ):
                code = f"factory_module_evidence_mismatch:{module.name}:{index}"
                errors.append(code)
                _evidence_diagnostic(diagnostics, {
                    "code": code,
                    "module": module.name,
                    "evidence_index": index,
                    "applicable": applicable,
                    "expected_values": case.expected_values,
                    "actual_values": None if applied is None else applied.values,
                    "errors": list(replay_errors),
                })
        for index, case in enumerate(module.negative_evidence):
            applicable, applied, _, replay_errors = _apply_module(module, case.input, snapshot.event_types)
            if applicable or applied is not None or replay_errors:
                errors.append(f"factory_module_negative_evidence_mismatch:{module.name}:{index}")
    return _unique(errors)


def _genesis_release(snapshot: FactorySnapshot) -> FactorySnapshot:
    candidate = snapshot.model_copy(update={
        "version": 1,
        "core_schema_version": FACTORY_CORE_SCHEMA_VERSION,
        "event_types": snapshot.event_types.model_copy(update={"version": 1}),
        "content_hash": "",
    })
    return candidate.identified()


def validate_factory_genesis(snapshot: FactorySnapshot) -> list[str]:
    """Validate a model-authored initial release without inventing a base registry or reuse comparison."""
    errors: list[str] = []
    if snapshot.version != 0 or snapshot.event_types.version != 0:
        errors.append("factory_draft_version_invalid")
    errors.extend(_registry_errors(snapshot))
    candidate = _genesis_release(snapshot)
    errors.extend(validate_factory_snapshot(candidate))
    errors.extend(_dictionary_evidence_errors(candidate, {}))
    return _unique(errors)


def publish_factory_genesis(snapshot: FactorySnapshot) -> FactoryPublicationResult:
    """Return the first identified release after complete genesis validation; never perform persistence."""
    errors = validate_factory_genesis(snapshot)
    if errors:
        return FactoryPublicationResult(ok=False, release=None, errors=errors)
    return FactoryPublicationResult(ok=True, release=_genesis_release(snapshot), errors=[])


def _draft_release(draft: FactoryRegistryDraft, active: FactorySnapshot) -> FactorySnapshot:
    candidate = draft.candidate.model_copy(update={
        "version": active.version + 1,
        "core_schema_version": FACTORY_CORE_SCHEMA_VERSION,
        "event_types": draft.candidate.event_types.model_copy(update={"version": active.event_types.version + 1}),
        "content_hash": "",
    })
    return candidate.identified()


def _dictionary_evidence_errors(
    candidate: FactorySnapshot,
    active_values: dict[str, FactoryEventType],
) -> list[str]:
    """Require exact replay for every dictionary value, alias and relation absent from the base."""
    errors: list[str] = []
    candidate_values = {item.value: item for item in candidate.event_types.values}
    replays = [
        apply_factory_mapping(definition, candidate, case.input, check_severity_domain=False)
        for definition in sorted(candidate.mappings, key=lambda item: (item.parser_id, item.normalization_release))
        for case in definition.evidence
    ]
    for value in sorted(set(candidate_values).difference(active_values)):
        if not any(execution.ok and value in execution.result.core.event_type for execution in replays):
            errors.append(f"factory_dictionary_evidence_required:{value}")
    for value in sorted(candidate_values):
        current = candidate_values[value]
        previous = active_values.get(value)
        previous_aliases = set(previous.aliases) if previous is not None else set()
        for alias in sorted(set(current.aliases).difference(previous_aliases)):
            proven = any(
                execution.ok
                and value in execution.result.core.event_type
                and any(
                    item.field == "core.event_type" and alias in item.resolved_event_type_aliases
                    for item in execution.result.lineage
                )
                for execution in replays
            )
            if not proven:
                errors.append(f"factory_dictionary_alias_evidence_required:{value}:{alias}")
        previous_refs = set(previous.module_refs) if previous is not None else set()
        for ref in sorted(set(current.module_refs).difference(previous_refs)):
            proven = any(
                execution.ok
                and value in execution.result.core.event_type
                and ref in {module.name for module in execution.result.applied_modules}
                for execution in replays
            )
            if not proven:
                errors.append(f"factory_module_reference_evidence_required:{value}:{ref}")
    return errors


def _dictionary_evolution_errors(candidate: FactorySnapshot, active: FactorySnapshot) -> list[str]:
    """Require additive changes and exact replay for each new dictionary value and relation."""
    errors: list[str] = []
    active_values = {item.value: item for item in active.event_types.values}
    candidate_values = {item.value: item for item in candidate.event_types.values}
    for value in sorted(set(active_values).difference(candidate_values)):
        errors.append(f"factory_dictionary_removal:{value}")
    for value, previous in active_values.items():
        current = candidate_values.get(value)
        if current is None:
            continue
        for alias in sorted(set(previous.aliases).difference(current.aliases)):
            errors.append(f"factory_dictionary_removal:{value}:alias:{alias}")
        for ref in sorted(set(previous.module_refs).difference(current.module_refs)):
            errors.append(f"factory_dictionary_removal:{value}:module_ref:{ref}")
    errors.extend(_dictionary_evidence_errors(candidate, active_values))
    return errors


def validate_factory_draft(draft: FactoryRegistryDraft, active: FactorySnapshot) -> list[str]:
    """Validate exact base identity, additive dictionary evolution and complete regression evidence."""
    errors: list[str] = []
    if draft.base_factory_release != active.version or draft.base_factory_content_hash != active.content_hash:
        errors.append(f"factory_stale_draft:{draft.base_factory_release}:{draft.base_factory_content_hash}")
    if draft.candidate.version != 0 or draft.candidate.event_types.version != 0:
        errors.append("factory_draft_version_invalid")
    errors.extend(_registry_errors(draft.candidate))
    candidate = _draft_release(draft, active)
    errors.extend(validate_factory_snapshot(candidate))
    errors.extend(_dictionary_evolution_errors(candidate, active))
    active_values = {item.value for item in active.event_types.values}
    reviewed = {review.value for review in draft.reuse_reviews}
    for value in sorted({item.value for item in candidate.event_types.values}.difference(active_values)):
        if value not in reviewed:
            errors.append(f"factory_dictionary_reuse_required:{value}")
    active_modules = {item.name for item in active.modules}
    reviewed_modules = {review.name for review in draft.module_reuse_reviews or []}
    for name in sorted({item.name for item in candidate.modules}.difference(active_modules)):
        if name not in reviewed_modules:
            errors.append(f"factory_module_reuse_required:{name}")
    return _unique(errors)


def publish_factory_draft(draft: FactoryRegistryDraft, active: FactorySnapshot) -> FactoryPublicationResult:
    """Return a monotonic identified release after all pure gates; never perform persistence."""
    errors = validate_factory_draft(draft, active)
    if errors:
        return FactoryPublicationResult(ok=False, release=None, errors=errors)
    return FactoryPublicationResult(ok=True, release=_draft_release(draft, active), errors=[])
