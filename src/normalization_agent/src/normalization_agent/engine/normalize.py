import copy
import ipaddress
import json
import math
from typing import cast

from normalization_agent.domain.models.registry import (
    NormalizationContext,
    NormalizationDefinition,
    NormalizationResult,
    NormalizationSnapshot,
    Provenance,
    Rule,
    TransformDefinition,
)
from normalization_agent.engine.parser_contract import execute_parser_contract, schema_version
from normalization_agent.engine.transforms import TRANSFORM_IMPLEMENTATIONS, TRANSFORM_METADATA, TransformError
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


def _preserves_entire_source(rule: Rule, transforms: dict[str, TransformDefinition]) -> bool:
    if rule.kind != "computed":
        return True
    transform = transforms.get(rule.ref_name() or "")
    if transform is None:
        return False
    return TRANSFORM_METADATA.get(transform.implementation, {}).get("source_coverage") == "full"


def _partial_capture_errors(lineage: list[Provenance], transforms: dict[str, TransformDefinition]) -> list[str]:
    direct_sources = {
        source
        for item in lineage
        if item.source_kind == "capture"
        for source in item.source_values
    }
    errors = []
    for item in lineage:
        if item.source_kind != "computed" or item.transform is None:
            continue
        transform = transforms.get(item.transform)
        if transform is None:
            continue
        coverage = TRANSFORM_METADATA.get(transform.implementation, {}).get("source_coverage")
        if coverage == "full":
            continue
        for source in sorted(item.source_values):
            if source not in direct_sources:
                errors.append(f"normalization_partial_capture_unpreserved:{item.rule}:{source}")
    return errors


def _conditions_match(rule: Rule, captures: dict) -> tuple[bool, set[str]]:
    used = set()
    for condition in rule.conditions:
        value, error = _capture_value(captures, condition.field)
        used.add(condition.field)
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


def _bind_path(path: str, binding_inputs: dict[str, str]) -> str:
    """Заменяет абстрактный $.input на bound capture JSON Pointer."""
    if not path.startswith("$."):
        return path
    input_name = path[2:].split("/", 1)[0]
    if input_name not in binding_inputs:
        return path
    base = binding_inputs[input_name]
    _, separator, remainder = path[2:].partition("/")
    return base + separator + remainder


def _bind_source(source: str, binding_inputs: dict[str, str]) -> str:
    """Заменяет $.input в expression source на bound capture JSON Pointer."""
    parts = source.split(":")
    if len(parts) >= 2 and parts[-1].startswith("$."):
        parts[-1] = _bind_path(parts[-1], binding_inputs)
    return ":".join(parts)


def expand_profile_rules(
    snapshot: NormalizationSnapshot,
    profile: NormalizationDefinition,
) -> tuple[list[Rule], list[str]]:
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
        expected_inputs = set(component.inputs)
        actual_inputs = set(binding.inputs)
        if actual_inputs != expected_inputs:
            missing = sorted(expected_inputs - actual_inputs)
            extra = sorted(actual_inputs - expected_inputs)
            errors.append(f"component_inputs_mismatch:{binding.name}:missing={missing}:extra={extra}")
        if len(errors) != errors_before:
            continue

        for rule in component.rules:
            data = rule.model_dump(mode="python")
            data.pop("component", None)
            data.pop("component_instance", None)
            data["source"] = _bind_source(rule.source, binding.inputs)
            sources = data.get("sources")
            if sources:
                data["sources"] = {name: _bind_path(source, binding.inputs) for name, source in sources.items()}
            data["conditions"] = [
                {**condition.model_dump(mode="python"), "field": _bind_path(condition.field, binding.inputs)}
                for condition in rule.conditions
            ]
            data["name"] = f"{binding.name}__{rule.name}"
            rules.append(Rule(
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
    formula_executor=None,
) -> NormalizationResult:
    context = NormalizationContext.model_validate(context or {})
    parser = next((item for item in parser_snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return _result(parser_id, raw, context, captures or {}, errors=["parser_not_found"])
    parsed = execute_parser_contract(parser_snapshot, parser, raw, native_executor=execute_parser)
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
    parser_schema_version = schema_version(parser_snapshot, parser)
    if not profile.parser_schema_version:
        return _result(
            parser_id,
            raw,
            context,
            parsed["captures"],
            errors=["parser_schema_version_required"],
            parser_trace=parsed["trace"],
        )
    if profile.parser_schema_version != parser_schema_version:
        return _result(
            parser_id,
            raw,
            context,
            parsed["captures"],
            errors=[f"parser_schema_version_mismatch:expected={profile.parser_schema_version}:actual={parser_schema_version}"],
            parser_trace=parsed["trace"],
        )
    if profile.mp_formula is not None:
        if formula_executor is None:
            return _result(
                parser_id,
                raw,
                context,
                parsed["captures"],
                errors=["mp_formula_executor_required"],
                parser_trace=parsed["trace"],
            )
        parsed = formula_executor(profile, raw, parsed["captures"])
        if not parsed["ok"]:
            return _result(
                parser_id,
                raw,
                context,
                parsed["captures"],
                errors=[f"parser_context_not_proven:{parsed['error']}"],
                parser_trace=parsed["trace"],
            )
    fields = {item.name: item for item in normalization_snapshot.normalization_fields}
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
        if not isinstance(rule.source, str) or not rule.source:
            errors.append(f"{rule.name}:invalid_rule_source:{rule.source}")
            continue
        preserve_entire_source = _preserves_entire_source(rule, transforms)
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
                raw_value = rule.source.split(":", 1)[1]
                try:
                    constant_value = json.loads(raw_value)
                except (json.JSONDecodeError, TypeError):
                    constant_value = raw_value
                value = copy.deepcopy(constant_value)
                input_value = copy.deepcopy(constant_value)
                source_values = {"constant": copy.deepcopy(constant_value)}
            elif rule.kind == "parser":
                metadata = {
                    "parser_id": parser.parser_id,
                    "family": parser.family,
                    "parser_release": parser_snapshot.version,
                }
                meta_key = rule.source.split(":", 1)[1]
                if meta_key not in metadata:
                    raise TransformError(f"unknown_parser_metadata:{meta_key}")
                value = metadata[meta_key]
                input_value = value
                source_values = {f"parser.{meta_key}": value}
            else:
                if rule.sources is not None:
                    value = {}
                    source_values = {}
                    for name, source in rule.sources.items():
                        item, error = _capture_value(parsed["captures"], source)
                        if preserve_entire_source:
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
                    path = rule.source_path()
                    if path is None:
                        raise TransformError(f"invalid_rule_source:{rule.name}")
                    value, error = _capture_value(parsed["captures"], path)
                    input_value = copy.deepcopy(value)
                    source_values = {path: value}
                    if preserve_entire_source:
                        used_captures.add(path)
                    if error is not None:
                        if rule.required:
                            raise TransformError(error)
                        continue
                if rule.kind == "lookup":
                    ref = rule.ref_name()
                    lookup_name = ref
                    lookup = lookups.get(ref) if ref is not None else None
                    if lookup is None:
                        raise TransformError(f"unknown_lookup:{ref}")
                    key = json.dumps(value, ensure_ascii=False, sort_keys=True) if not isinstance(value, str) else value
                    if key in lookup.entries:
                        value = copy.deepcopy(lookup.entries[key])
                    elif lookup.on_unknown == "error":
                        raise TransformError(f"lookup_unknown:{lookup.name}:{key}")
                    elif lookup.on_unknown == "unknown":
                        value = "unknown"
                elif rule.kind == "computed":
                    ref = rule.ref_name()
                    transform_name = ref
                    transform = transforms.get(ref) if ref is not None else None
                    if transform is None:
                        raise TransformError(f"unknown_transform:{ref}")
                    value = run_transform(transform, value, context)
            value = coerce_type(field.type, value)
            if field.allowed_values is not None:
                if not any(same_value(value, item) for item in field.allowed_values):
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
            source_values=cast(dict[str, object], source_values),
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
    errors.extend(_partial_capture_errors(lineage, transforms))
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
