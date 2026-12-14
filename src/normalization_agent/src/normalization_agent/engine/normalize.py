import copy
import ipaddress
import json
import math

from normalization_agent.domain.models.registry import (
    BoundMappingRule,
    MappingRule,
    NormalizationContext,
    NormalizationDefinition,
    NormalizationResult,
    NormalizationSnapshot,
    Provenance,
    TransformDefinition,
)
from normalization_agent.engine.transforms import TRANSFORM_IMPLEMENTATIONS, TransformError
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.engine import execute_parser, pointer_value
from parser_agent.domain import RegistrySnapshot


def _capture_value(captures: dict, source: str):
    if source == "$":
        return captures, None
    path = "/" + source[2:] if source.startswith("$.") else source
    return pointer_value(captures, path)


def _unused_captures(captures: dict, used_sources: set[str]) -> dict:
    unused = copy.deepcopy(captures)
    for source in sorted(used_sources):
        if source == "$":
            return {}
        pointer = "/" + source[2:] if source.startswith("$.") else source
        parts = [part.replace("~1", "/").replace("~0", "~") for part in pointer.split("/")[1:]]
        if not parts:
            return {}
        parent = unused
        trail = []
        for part in parts[:-1]:
            if not isinstance(parent, dict) or part not in parent:
                break
            trail.append((parent, part))
            parent = parent[part]
        else:
            leaf = parts[-1]
            if isinstance(parent, dict) and leaf in parent:
                del parent[leaf]
                for container, key in reversed(trail):
                    if container[key] != {}:
                        break
                    del container[key]
    return unused


def same_value(left: object, right: object) -> bool:
    # поведение не меняется: типы сверяются строго (bool не равен int, dict не равен list)
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same_value(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(same_value(a, b) for a, b in zip(left, right))
    return type(left) is type(right) and left == right


def _runtime_type(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "json"


def coerce_type(field_type: str, value: object) -> object:
    if field_type == "string":
        if not isinstance(value, str):
            raise TransformError("invalid_field_type:expected=string")
        return value
    if field_type == "integer":
        if isinstance(value, bool):
            raise TransformError("invalid_field_type:expected=integer")
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            try:
                return int(value)
            except ValueError:
                pass
        raise TransformError("invalid_field_type:expected=integer")
    if field_type == "number":
        if isinstance(value, bool):
            raise TransformError("invalid_field_type:expected=number")
        if isinstance(value, (int, float)):
            result = float(value)
        elif isinstance(value, str):
            try:
                result = float(value)
            except ValueError:
                raise TransformError("invalid_field_type:expected=number") from None
        else:
            raise TransformError("invalid_field_type:expected=number")
        if not math.isfinite(result):
            raise TransformError("invalid_field_type:expected=number")
        return result
    if field_type == "boolean":
        if isinstance(value, bool):
            return value
        if value in {"true", "false"}:
            return value == "true"
        raise TransformError("invalid_field_type:expected=boolean")
    if field_type == "ip":
        if not isinstance(value, str):
            raise TransformError("invalid_field_type:expected=ip")
        try:
            ipaddress.ip_address(value)
        except ValueError:
            raise TransformError("invalid_field_type:expected=ip") from None
        return value
    if field_type == "timestamp":
        if not isinstance(value, str):
            raise TransformError("invalid_field_type:expected=timestamp")
        from datetime import datetime
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise TransformError("invalid_field_type:expected=timestamp") from None
        if parsed.utcoffset() is None:
            raise TransformError("timestamp_requires_timezone")
        return value
    if field_type == "json":
        try:
            json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            raise TransformError("invalid_field_type:expected=json") from None
        return value
    raise TransformError(f"unsupported_field_type:{field_type}")


def run_transform(definition: TransformDefinition, value: object, context: NormalizationContext) -> object:
    implementation = TRANSFORM_IMPLEMENTATIONS.get(definition.implementation)
    if implementation is None:
        raise TransformError(f"unsupported_transform:{definition.implementation}")
    coerce_type(definition.input_type, value)
    result = implementation(value, context)
    coerce_type(definition.output_type, result)
    if definition.output_fields:
        if not isinstance(result, dict):
            raise TransformError("transform_output_fields_require_object")
        for name, field_type in definition.output_fields.items():
            if name not in result:
                raise TransformError(f"missing_transform_output:{name}")
            coerce_type(field_type, result[name])
    return result


def _conditions_match(rule: MappingRule, captures: dict) -> tuple[bool, set[str]]:
    used = set()
    for condition in rule.conditions:
        value, error = _capture_value(captures, condition.source)
        used.add(condition.source)
        present = error is None and value is not None and value != ""
        if condition.present is not None and present != condition.present:
            return False, used
        if condition.equals is not None and (error is not None or not same_value(value, condition.equals)):
            return False, used
        if condition.one_of is not None and (error is not None or not any(same_value(value, item) for item in condition.one_of)):
            return False, used
    return True, used


def _result(
    parser_id: str,
    raw: str,
    context: NormalizationContext,
    captures: dict,
    normalized: dict | None = None,
    lineage: list[Provenance] | None = None,
    errors: list[str] | None = None,
    parser_trace: list[dict] | None = None,
) -> NormalizationResult:
    return NormalizationResult(
        ok=not errors,
        parser_id=parser_id,
        raw=raw,
        context=context,
        captures=captures,
        normalized=normalized or {},
        lineage=lineage or [],
        unused_captures=captures if normalized is None else {},
        errors=errors or [],
        parser_trace=parser_trace or [],
    )


def expand_profile_rules(
    snapshot: NormalizationSnapshot,
    profile: NormalizationDefinition,
) -> tuple[list[MappingRule], list[str]]:
    rules = list(profile.rules)
    errors = []
    components = {item.name: item for item in snapshot.normalization_components}
    for binding in profile.components:
        errors_before = len(errors)
        component = components.get(binding.component)
        if component is None:
            errors.append(f"unknown_normalization_component:{binding.component}")
            continue
        expected_hash = component.content_hash()
        if not component.component_hash or component.component_hash != expected_hash:
            errors.append(f"invalid_component_hash:{component.name}")
        if binding.component_hash != component.component_hash:
            errors.append(f"component_hash_mismatch:{binding.name}:{component.name}")
        expected_inputs = {item.name for item in component.inputs}
        actual_inputs = set(binding.inputs)
        if actual_inputs != expected_inputs:
            missing = sorted(expected_inputs - actual_inputs)
            extra = sorted(actual_inputs - expected_inputs)
            errors.append(f"component_inputs_mismatch:{binding.name}:missing={missing}:extra={extra}")
        if len(errors) != errors_before:
            continue

        def bind(source: str) -> str:
            input_name = source[2:].split("/", 1)[0]
            base = binding.inputs[input_name]
            _, separator, remainder = source[2:].partition("/")
            return base + separator + remainder

        for rule in component.rules:
            data = rule.model_dump(mode="python")
            if rule.kind in {"capture", "lookup", "computed"} and isinstance(rule.source, str):
                data["source"] = bind(rule.source)
            if rule.sources:
                data["sources"] = {name: bind(source) for name, source in rule.sources.items()}
            data["conditions"] = [
                {**condition.model_dump(mode="python"), "source": bind(condition.source)}
                for condition in rule.conditions
            ]
            data["name"] = f"{binding.name}__{rule.name}"
            rules.append(BoundMappingRule(
                **data,
                component=component.name,
                component_instance=binding.name,
            ))
    names = [rule.name for rule in rules]
    if len(set(names)) != len(names):
        errors.append(f"duplicate_mapping_rule:{profile.parser_id}")
    return rules, errors


def normalize(
    parser_snapshot: RegistrySnapshot,
    normalization_snapshot: NormalizationSnapshot,
    parser_id: str,
    raw: str,
    context: NormalizationContext | dict | None = None,
    captures: dict | None = None,
    trace: list[dict] | None = None,
) -> NormalizationResult:
    context = NormalizationContext.model_validate(context or {})
    parser = next((item for item in parser_snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return _result(parser_id, raw, context, captures or {}, errors=["parser_not_found"])
    parsed = execute_parser(parser_snapshot, parser, raw)
    if not parsed["ok"]:
        return _result(
            parser_id,
            raw,
            context,
            parsed["captures"],
            errors=[f"parser_context_not_proven:{parsed['error']}"],
            parser_trace=parsed["trace"],
        )
    if captures is not None and not same_value(captures, parsed["captures"]):
        return _result(parser_id, raw, context, parsed["captures"], errors=["captures_parser_mismatch"], parser_trace=parsed["trace"])
    if trace is not None and not same_value(trace, parsed["trace"]):
        return _result(parser_id, raw, context, parsed["captures"], errors=["parser_trace_mismatch"], parser_trace=parsed["trace"])
    matching_profiles = [item for item in normalization_snapshot.normalization_profiles if item.parser_id == parser_id]
    if len(matching_profiles) > 1:
        return _result(
            parser_id,
            raw,
            context,
            parsed["captures"],
            errors=["duplicate_normalization_profile"],
            parser_trace=parsed["trace"],
        )
    profile = matching_profiles[0] if matching_profiles else None
    if profile is None:
        return _result(
            parser_id,
            raw,
            context,
            parsed["captures"],
            errors=["normalization_profile_not_found"],
            parser_trace=parsed["trace"],
        )
    if profile.parser_release != parser_snapshot.version:
        return _result(
            parser_id,
            raw,
            context,
            parsed["captures"],
            errors=[f"parser_release_mismatch:expected={profile.parser_release}:actual={parser_snapshot.version}"],
            parser_trace=parsed["trace"],
        )
    schema_version = parser_output_contract(parser, parser_snapshot.version).schema_version
    if not profile.parser_schema_version:
        return _result(
            parser_id,
            raw,
            context,
            parsed["captures"],
            errors=["parser_schema_version_required"],
            parser_trace=parsed["trace"],
        )
    if profile.parser_schema_version != schema_version:
        return _result(
            parser_id,
            raw,
            context,
            parsed["captures"],
            errors=[f"parser_schema_version_mismatch:expected={profile.parser_schema_version}:actual={schema_version}"],
            parser_trace=parsed["trace"],
        )
    fields = {item.name: item for item in normalization_snapshot.normalization_fields}
    value_sets = {item.name: item for item in normalization_snapshot.value_sets}
    lookups = {item.name: item for item in normalization_snapshot.lookups}
    transforms = {item.name: item for item in normalization_snapshot.transforms}
    normalized = {}
    lineage = []
    rules, errors = expand_profile_rules(normalization_snapshot, profile)
    used_captures = set()

    for rule in sorted(rules, key=lambda item: (-item.priority, item.name)):
        field = fields.get(rule.field)
        if field is None:
            errors.append(f"unknown_field:{rule.field}")
            continue
        if profile.allowed_fields and rule.field not in profile.allowed_fields:
            errors.append(f"forbidden_normalized_field:{rule.field}")
            continue
        matches, condition_sources = _conditions_match(rule, parsed["captures"])
        used_captures.update(condition_sources)
        if not matches:
            continue
        source_values = {}
        input_value = None
        transform_name = None
        lookup_name = None
        try:
            if rule.kind == "constant":
                value = copy.deepcopy(rule.source)
                input_value = copy.deepcopy(rule.source)
                source_values: dict[str, object] = {"constant": copy.deepcopy(rule.source)}
            elif rule.kind == "parser":
                metadata = {
                    "parser_id": parser.parser_id,
                    "family": parser.family,
                    "parser_release": parser_snapshot.version,
                }
                if not isinstance(rule.source, str) or rule.source not in metadata:
                    raise TransformError(f"unknown_parser_metadata:{rule.source}")
                value = metadata[rule.source]
                input_value = value
                source_values = {f"parser.{rule.source}": value}
            else:
                if rule.sources:
                    value = {}
                    source_values = {}
                    for name, source in rule.sources.items():
                        item, error = _capture_value(parsed["captures"], source)
                        used_captures.add(source)
                        if error is not None:
                            if rule.required:
                                raise TransformError(error)
                            value = None
                            break
                        value[name] = copy.deepcopy(item)
                        source_values[source] = item
                    if value is None:
                        continue
                    input_value = copy.deepcopy(value)
                else:
                    # domain-валидатор MappingRule гарантирует str; движок не падает и на порче данных
                    if not isinstance(rule.source, str) or not rule.source:
                        raise TransformError(f"invalid_rule_source:{rule.name}")
                    value, error = _capture_value(parsed["captures"], rule.source)
                    input_value = copy.deepcopy(value)
                    source_values = {rule.source: value}
                    used_captures.add(rule.source)
                    if error is not None:
                        if rule.required:
                            raise TransformError(error)
                        continue
                if rule.kind == "lookup":
                    lookup_name = rule.lookup
                    lookup = lookups.get(rule.lookup) if rule.lookup is not None else None
                    if lookup is None:
                        raise TransformError(f"unknown_lookup:{rule.lookup}")
                    key = json.dumps(value, ensure_ascii=False, sort_keys=True) if not isinstance(value, str) else value
                    if key in lookup.entries:
                        value = copy.deepcopy(lookup.entries[key])
                    elif lookup.on_unknown == "error":
                        raise TransformError(f"lookup_unknown:{lookup.name}:{key}")
                    elif lookup.on_unknown == "unknown":
                        value = "unknown"
                elif rule.kind == "computed":
                    transform_name = rule.transform
                    transform = transforms.get(rule.transform) if rule.transform is not None else None
                    if transform is None:
                        raise TransformError(f"unknown_transform:{rule.transform}")
                    value = run_transform(transform, value, context)
                    if rule.output is not None:
                        if not isinstance(value, dict) or rule.output not in value:
                            raise TransformError(f"missing_transform_output:{rule.output}")
                        value = value[rule.output]
            value = coerce_type(field.type, value)
            if field.value_set is not None:
                value_set = value_sets.get(field.value_set)
                if value_set is None:
                    raise TransformError(f"unknown_value_set:{field.value_set}")
                if not any(same_value(value, item.value) for item in value_set.values):
                    raise TransformError(f"value_not_allowed:{field.name}:{value}")
        except TransformError as error:
            errors.append(f"{rule.name}:{error}")
            continue
        if rule.field in normalized:
            if profile.conflict_policy == "error":
                errors.append(f"field_conflict:{rule.field}:{rule.name}")
                continue
            if profile.conflict_policy == "require_equal":
                if not same_value(normalized[rule.field], value):
                    errors.append(f"field_conflict:{rule.field}:{rule.name}")
                continue
            if profile.conflict_policy == "first_wins":
                continue
            if profile.conflict_policy == "last_wins":
                lineage = [item for item in lineage if item.field != rule.field]
        normalized[rule.field] = value
        lineage.append(Provenance(
            field=rule.field,
            value=value,
            source_kind=rule.kind,
            source_values=source_values,
            rule=rule.name,
            transform=transform_name,
            lookup=lookup_name,
            evidence=[raw],
            context=context.model_dump(mode="json"),
            parser_id=parser_id,
            input_type=_runtime_type(input_value),
            output_type=field.type,
            component=getattr(rule, "component", None),
            component_instance=getattr(rule, "component_instance", None),
        ))
    for required in profile.required_fields:
        if required not in normalized:
            errors.append(f"missing_required_normalized_field:{required}")
    unused = _unused_captures(parsed["captures"], used_captures)
    return NormalizationResult(
        ok=not errors,
        parser_id=parser_id,
        raw=raw,
        context=context,
        captures=parsed["captures"],
        normalized=normalized,
        lineage=lineage,
        unused_captures=unused,
        errors=errors,
        parser_trace=parsed["trace"],
    )


def renormalize(parser_snapshot: RegistrySnapshot, normalization_snapshot: NormalizationSnapshot, previous: NormalizationResult | dict) -> NormalizationResult:
    previous = NormalizationResult.model_validate(previous)
    return normalize(
        parser_snapshot,
        normalization_snapshot,
        previous.parser_id,
        previous.raw,
        context=previous.context,
        captures=previous.captures,
        trace=previous.parser_trace,
    )
