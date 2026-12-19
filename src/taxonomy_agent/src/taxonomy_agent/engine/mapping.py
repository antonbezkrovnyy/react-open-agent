"""Deterministic normalized-to-MP-SIEM mapping and taxonomy validation."""

import copy
import ipaddress
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from taxonomy_agent.domain.models.mapping import (
    MappingDefinition,
    MappingProvenance,
    MappingResult,
    TaxonomyObservation,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomyField, TaxonomySnapshot


def _is_ip(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _valid_hostname(value: object) -> bool:
    if not isinstance(value, str) or not value or "/" in value or _is_ip(value):
        return False
    if any(character.isspace() for character in value):
        return False
    allowed = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")
    return all(character in allowed for character in value)


CONDITION_FORMATS: dict[str, Callable[[object], bool]] = {
    "ip": _is_ip,
    "hostname": _valid_hostname,
}


def _same_value(left: object, right: object) -> bool:
    """Recursively compare JSON-shaped values without Python bool/int coercion."""
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same_value(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same_value(a, b) for a, b in zip(left, right, strict=True))
    return type(left) is type(right) and left == right


def _value_map_key(value: object) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return f"<{type(value).__name__}>"


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _utc_mapping_value(value: object, target: str, mapping_timezone: str | None) -> tuple[str | None, str | None]:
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
    converted = parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return converted, None


def _valid_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _valid_mac(value: object) -> bool:
    if not isinstance(value, str):
        return False
    separator = ":" if ":" in value else "-" if "-" in value else ""
    if not separator:
        return False
    parts = value.split(separator)
    return len(parts) == 6 and all(len(part) == 2 and all(char in "0123456789abcdefABCDEF" for char in part) for part in parts)


def _valid_network(value: object) -> bool:
    if not isinstance(value, str) or "/" not in value:
        return False
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError:
        return False
    return True


def _json_container(value: object, expected_type: type) -> bool:
    if not isinstance(value, expected_type):
        return False
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


def _utc_datetime_string(value: object) -> bool:
    parsed = _parse_datetime(value)
    return parsed is not None and parsed.utcoffset() == timedelta(0)


def _type_error(
    name: str,
    definition: TaxonomyField,
    value: object,
    enum_values: dict[str, set[str]],
) -> str | None:
    field_type = definition.field_type
    if field_type == "Number":
        if type(value) is not int or not -(2**63) <= value <= 2**63 - 1:
            return f"invalid_number:{name}:{value}"
        return None
    if field_type == "IPAddress":
        return None if _is_ip(value) else f"invalid_ip:{name}:{value}"
    if field_type == "DateTime":
        return None if _utc_datetime_string(value) else f"invalid_datetime_utc:{name}:{value}"
    if field_type == "Enum":
        if not isinstance(value, str) or value not in enum_values.get(name, set()):
            return f"invalid_enum:{name}:{value}"
        return None
    valid: bool
    if field_type == "String":
        valid = isinstance(value, str)
    elif field_type == "Bool":
        valid = type(value) is bool
    elif field_type == "StringList":
        valid = isinstance(value, list) and all(isinstance(item, str) for item in value)
    elif field_type == "UUID":
        valid = _valid_uuid(value)
    elif field_type == "UUIDList":
        valid = isinstance(value, list) and all(_valid_uuid(item) for item in value)
    elif field_type == "MACAddress":
        valid = _valid_mac(value)
    elif field_type == "Network":
        valid = _valid_network(value)
    elif field_type == "KeyValue":
        valid = isinstance(value, dict) and _json_container(value, dict) and all(isinstance(key, str) for key in value)
    elif field_type == "List":
        valid = _json_container(value, list)
    elif field_type == "Buffer":
        valid = isinstance(value, list) and all(type(item) is int and 0 <= item <= 255 for item in value)
    elif field_type == "Null":
        valid = value is None
    else:
        return f"unsupported_taxonomy_type:{name}:{field_type}"
    return None if valid else f"invalid_field_type:{name}:{field_type}"


def validate_event(event: dict[str, object], taxonomy: TaxonomySnapshot) -> list[str]:
    """Validate a flat event against every applicable taxonomy invariant."""
    errors: list[str] = []
    for name in sorted(field.name for field in taxonomy.fields if field.required):
        value = event.get(name)
        if name not in event or value is None or value == "":
            errors.append(f"missing_required_field:{name}")
    errors.extend(validate_event_values(event, taxonomy))
    return errors


def validate_event_values(event: dict[str, object], taxonomy: TaxonomySnapshot) -> list[str]:
    """Validate present event values and cross-field invariants without required-field checks."""
    fields = {field.name: field for field in taxonomy.fields}
    errors: list[str] = []
    enum_values: dict[str, set[str]] = {}
    for item in taxonomy.values:
        enum_values.setdefault(item.field, set()).add(item.value)
    for name, value in event.items():
        definition = fields.get(name)
        if definition is None:
            errors.append(f"unknown_taxonomy_field:{name}")
            continue
        if definition.automatic:
            errors.append(f"automatic_field_forbidden:{name}")
        issue = _type_error(name, definition, value, enum_values)
        if issue is not None:
            errors.append(issue)
    for name in ("event_src.vendor", "event_src.title"):
        value = event.get(name)
        if isinstance(value, str) and (value != value.lower() or any(char.isspace() for char in value)):
            errors.append(f"invalid_source_name:{name}:{value}")
    identifier = event.get("id")
    if identifier is not None:
        if isinstance(identifier, str):
            parts = identifier.split("_")
            invalid_id = len(parts) < 5 or not all(parts) or any(char.isspace() for char in identifier)
        else:
            invalid_id = True
        if invalid_id:
            errors.append("invalid_id_format:expected=namespace_vendor_title_transport_event-type")
    if "event_src.hostname" in event and not _valid_hostname(event["event_src.hostname"]):
        errors.append(f"invalid_event_src_hostname:{event['event_src.hostname']}")
    generic = event.get("category.generic") if isinstance(event.get("category.generic"), str) else ""
    high = event.get("category.high") if isinstance(event.get("category.high"), str) else ""
    low = event.get("category.low") if isinstance(event.get("category.low"), str) else ""
    if any((generic, high, low)):
        valid_category = any(
            (not generic or category.generic == generic)
            and (not high or category.high == high)
            and (not low or category.low == low)
            for category in taxonomy.categories
        )
        if not valid_category:
            errors.append(f"invalid_category_hierarchy:{generic}/{high}/{low}")
    if event.get("action") == "deny" and event.get("object") == "connection" and event.get("status") == "failure":
        errors.append("semantic_action_result_conflict:deny:connection:failure")
    return errors


def _definition_errors(definition: MappingDefinition, taxonomy: TaxonomySnapshot) -> list[str]:
    errors: list[str] = []
    if definition.taxonomy != taxonomy.taxonomy:
        errors.append(f"taxonomy_mismatch:expected={definition.taxonomy}:actual={taxonomy.taxonomy}")
    fields = {field.name: field for field in taxonomy.fields}
    for rule in definition.mappings:
        target = fields.get(rule.target)
        if target is None:
            errors.append(f"unknown_taxonomy_field:{rule.target}")
        elif target.automatic:
            errors.append(f"automatic_field_forbidden:{rule.target}")
        if rule.condition is not None and rule.condition.format not in CONDITION_FORMATS:
            errors.append(f"unsupported_condition_format:{rule.condition.format}")
        if rule.timezone is not None:
            try:
                ZoneInfo(rule.timezone)
            except ZoneInfoNotFoundError:
                errors.append(f"invalid_mapping_timezone:{rule.target}:{rule.timezone}")
    return errors


def _mapping_stage(target: str, required: set[str]) -> int:
    if target in required:
        return 1
    if target.startswith("category."):
        return 2
    if target == "subject" or target.startswith("subject."):
        return 3
    if target.startswith("object."):
        return 4
    if target.startswith(("src.", "dst.", "assigned_src", "assigned_dst")):
        return 5
    if target.startswith("event_src."):
        return 6
    if target.startswith(("protocol", "logon_")) or target in {
        "direction", "duration", "start_time", "chain_id", "reason",
    }:
        return 7
    return 8


def _order_errors(definition: MappingDefinition, taxonomy: TaxonomySnapshot) -> list[str]:
    required = {field.name for field in taxonomy.fields if field.required}
    errors: list[str] = []
    previous = 0
    for rule in definition.mappings:
        stage = _mapping_stage(rule.target, required)
        if stage < previous:
            errors.append(f"mapping_order_violation:{rule.target}")
        previous = max(previous, stage)
    return errors


def _coverage_errors(
    definition: MappingDefinition,
    normalized_fields: Iterable[str],
) -> tuple[list[str], list[str]]:
    mapped = {rule.source for rule in definition.mappings if rule.source_kind == "normalized_field"}
    unmapped = sorted(set(normalized_fields).difference(mapped))
    errors = [
        f"unmapped_normalized:{field}"
        for field in unmapped
        if not definition.unused_normalized_reasons.get(field, "").strip()
    ]
    return errors, unmapped


def _unique(errors: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(errors))


def apply_mapping(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
) -> MappingResult:
    """Apply one mapping without I/O, current-time fabrication or silent defaults."""
    errors = _definition_errors(definition, taxonomy)
    if definition.parser_id != observation.parser.parser_id:
        errors.append(f"parser_id_mismatch:expected={definition.parser_id}:actual={observation.parser.parser_id}")
    if definition.normalization_release != observation.parser.normalization_release:
        errors.append(
            "normalization_release_mismatch:"
            f"expected={definition.normalization_release}:actual={observation.parser.normalization_release}"
        )
    if errors:
        return MappingResult(ok=False, event={}, lineage=[], errors=_unique(errors), unmapped_normalized=[])

    normalized = {item.name: item.value for item in observation.normalized}
    upstream = {item.name: item.lineage for item in observation.normalized}
    fields = {field.name: field for field in taxonomy.fields}
    event: dict[str, object] = {}
    lineage: list[MappingProvenance] = []
    for rule in definition.mappings:
        target = fields.get(rule.target)
        if target is None or target.automatic:
            continue
        if rule.source_kind == "normalized_field":
            if rule.source not in normalized:
                continue
            source_value = normalized[rule.source]
            if source_value is None and target.field_type != "Null":
                continue
        else:
            source_value = rule.constant
        if rule.condition is not None:
            predicate = CONDITION_FORMATS.get(rule.condition.format)
            if predicate is None or not predicate(source_value):
                continue
        value_map_key: str | None = None
        value = copy.deepcopy(source_value)
        if rule.value_map is not None:
            value_map_key = _value_map_key(source_value)
            if value_map_key not in rule.value_map:
                errors.append(f"unmapped_value:{rule.target}:{value_map_key}")
                continue
            value = copy.deepcopy(rule.value_map[value_map_key])
        if target.field_type == "DateTime":
            converted, error = _utc_mapping_value(value, rule.target, rule.timezone)
            if error is not None:
                errors.append(error)
                continue
            value = converted
        elif target.field_type == "String" and type(value) is int:
            # MP String identifiers such as msgid can come from normalized integer fields.
            value = str(value)
        event[rule.target] = value
        lineage.append(MappingProvenance(
            field=rule.target,
            value=copy.deepcopy(value),
            source_kind=rule.source_kind,
            normalized_field=rule.source if rule.source_kind == "normalized_field" else None,
            constant=copy.deepcopy(rule.constant) if rule.source_kind == "constant" else None,
            source_value=copy.deepcopy(source_value),
            value_map=copy.deepcopy(rule.value_map),
            value_map_key=value_map_key,
            condition=rule.condition,
            timezone=rule.timezone if target.field_type == "DateTime" else None,
            normalized_lineage=upstream.get(rule.source) if rule.source is not None else None,
        ))
    coverage, unmapped = _coverage_errors(definition, normalized)
    errors.extend(coverage)
    errors.extend(validate_event(event, taxonomy))
    errors = _unique(errors)
    return MappingResult(ok=not errors, event=event, lineage=lineage, errors=errors, unmapped_normalized=unmapped)


def validate_mapping(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    normalized_fields: Iterable[str] | None = None,
) -> list[str]:
    """Validate targets, guideline order, contract coverage and exact evidence."""
    errors = _definition_errors(definition, taxonomy)
    errors.extend(_order_errors(definition, taxonomy))
    if normalized_fields is not None:
        coverage, _ = _coverage_errors(definition, normalized_fields)
        errors.extend(coverage)
    for index, case in enumerate(definition.evidence):
        actual = apply_mapping(definition, taxonomy, case.input)
        if actual.errors or not _same_value(actual.event, case.expected_event):
            errors.append(f"mapping_evidence_mismatch:{index}")
    return _unique(errors)
