from datetime import datetime
import ipaddress
import os
import re

from parser_registry.domain.models import FieldSpec, Layer, ParserDefinition, RegistrySnapshot, SourceRef

from .matchers.codecs import probe_json, try_parse
from .matchers.grok import execute_grok


def layers_for_parser(parser: ParserDefinition) -> list[Layer]:
    return list(parser.layers)

def ordered_layers(layers: list[Layer]) -> list[Layer]:
    pending = list(layers)
    ordered = []
    completed = set()
    while pending:
        for layer in pending:
            if layer.source == "$raw" or (
                isinstance(layer.source, SourceRef) and layer.source.layer in completed
            ):
                ordered.append(layer)
                completed.add(layer.id)
                pending.remove(layer)
                break
        else:
            raise ValueError("layer_dependency_cycle")
    return ordered

def pointer_value(fields: dict, path: str):
    value = fields
    for raw_part in path.split("/")[1:]:
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None, f"missing_source_path:{path}"
    return value, None

def layer_input(layer: Layer, raw: str, results: dict) -> tuple[str | None, str | None]:
    if layer.source == "$raw":
        return raw, None
    if not isinstance(layer.source, SourceRef):
        return None, f"invalid_source:{layer.source}"
    if layer.source.layer not in results:
        return None, f"missing_source_layer:{layer.source.layer}"
    value, error = pointer_value(results[layer.source.layer]["fields"], layer.source.path)
    if error:
        return None, error
    if not isinstance(value, str):
        return None, f"invalid_source_type:{layer.id}:expected_string"
    return value, None

def probe_coverage_error(layers: list[Layer], results: dict) -> tuple[str | None, str | None]:
    for layer in layers:
        if layer.mode != "probe" or layer.id not in results:
            continue
        remainder = results[layer.id]["fields"].get("$remainder", "")
        if not remainder:
            continue
        consumers = [
            candidate.id for candidate in layers
            if isinstance(candidate.source, SourceRef)
            and candidate.source.layer == layer.id
            and candidate.source.path == "/$remainder"
        ]
        if not consumers:
            return f"uncovered_probe_remainder:{layer.id}", layer.id
        if len(consumers) > 1:
            return f"ambiguous_remainder_consumers:{layer.id}", layer.id
    return None, None

def missing_capture(captures: dict, name: str) -> bool:
    return name not in captures or captures[name] is None or captures[name] == ""

def conditions_match(captures: dict, conditions: dict[str, list[str]]) -> bool:
    return all(captures.get(field) in values for field, values in conditions.items())

def valid_timestamp(value) -> bool:
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    try:
        datetime.strptime(value, "%b %d %Y %H:%M:%S")
        return True
    except ValueError:
        pass
    try:
        datetime.strptime(f"2024 {value}", "%Y %b %d %H:%M:%S")
        return True
    except ValueError:
        pass
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False

def field_type_error(field: FieldSpec, value) -> str | None:
    valid = True
    if field.type == "string":
        valid = isinstance(value, str)
    elif field.type == "timestamp":
        valid = valid_timestamp(value)
    elif field.type == "integer":
        if isinstance(value, str):
            try:
                int(value)
                valid = True
            except ValueError:
                valid = False
        else:
            valid = not isinstance(value, bool) and isinstance(value, int)
    elif field.type == "ip":
        try:
            ipaddress.ip_address(value)
        except ValueError:
            valid = False
    elif field.type == "hex":
        valid = isinstance(value, str) and re.fullmatch(r"0x[0-9A-Fa-f]+", value) is not None
    elif field.type == "boolean":
        valid = isinstance(value, bool) or (isinstance(value, str) and value in {"true", "false"})
    if not valid:
        return f"invalid_field_type:{field.name}:expected={field.type}"
    return None

def execute_parser(snapshot: RegistrySnapshot, parser: ParserDefinition, raw: str) -> dict:
    max_raw_chars = int(os.getenv("PARSER_MAX_RAW_CHARS", "100000"))
    if max_raw_chars < 1:
        raise ValueError("PARSER_MAX_RAW_CHARS must be positive")
    if len(raw) > max_raw_chars:
        return {
            "ok": False,
            "status": "rejected",
            "raw": raw,
            "parser_id": parser.parser_id,
            "captures": {},
            "residual": raw,
            "error": "resource_limit:max_raw_chars",
            "failed_stage": None,
            "failed_layer": None,
            "trace": [],
        }
    captures = {}
    trace = []
    results = {}
    current = raw
    layers = ordered_layers(layers_for_parser(parser))
    for index, layer in enumerate(layers):
        current, source_error = layer_input(layer, raw, results)
        if source_error:
            return failure(parser.parser_id, captures, current or raw, source_error, index, trace, layer.id)
        if layer.mode == "probe":
            if layer.kind == "grok":
                result = execute_grok(snapshot, layer.composite, current, mode="probe")
            else:
                result = probe_json(current)
        elif layer.kind == "grok":
            result = execute_grok(snapshot, layer.composite, current)
        else:
            codec = try_parse(layer.codec, current, layer.params)
            result = {
                "ok": codec["ok"],
                "captures": codec["fields"],
                "matched": current if codec["ok"] else "",
                "residual": codec["residual"],
                "error": codec["error"],
            }
        if layer.mode == "probe" and result["ok"]:
            result["fields"] = {
                **result.get("fields", result["captures"]),
                "$body": result["matched"],
                "$remainder": result["residual"],
                "$span": result.get("span", [0, len(result["matched"])]),
            }
        trace.append({
            "stage": index,
            "layer": layer.id,
            "kind": layer.kind,
            "mode": layer.mode,
            "composite": layer.composite,
            "codec": layer.codec,
            "source": layer.source.model_dump(mode="json") if isinstance(layer.source, SourceRef) else layer.source,
            "input": current,
            **result,
        })
        if not result["ok"]:
            return failure(parser.parser_id, captures, current, result["error"], index, trace, layer.id)
        try:
            captures = merge_captures(captures, result["captures"])
        except ValueError as error:
            return failure(parser.parser_id, captures, current, str(error), index, trace, layer.id)
        results[layer.id] = {"fields": {**result.get("fields", result["captures"]), "$input": current}}
    coverage_error, coverage_layer = probe_coverage_error(layers, results)
    if coverage_error:
        return failure(
            parser.parser_id,
            captures,
            current,
            coverage_error,
            len(layers) - 1,
            trace,
            coverage_layer,
        )
    last_index = len(layers) - 1
    last_layer = layers[-1].id if layers else None
    if not captures:
        return failure(parser.parser_id, captures, current, "empty_captures", last_index, trace, last_layer)
    for condition in parser.applicability:
        value = captures.get(condition.field)
        present = value is not None and value != ""
        if condition.present is not None and present != condition.present:
            return failure(
                parser.parser_id, captures, current,
                f"not_applicable:{condition.field}:present={present}",
                last_index, trace, last_layer,
            )
        if condition.equals is not None and value != condition.equals:
            return failure(
                parser.parser_id, captures, current,
                f"not_applicable:{condition.field}:actual={value}",
                last_index, trace, last_layer,
            )
        if condition.one_of is not None and value not in condition.one_of:
            return failure(
                parser.parser_id, captures, current,
                f"not_applicable:{condition.field}:actual={value}",
                last_index, trace, last_layer,
            )
    for field in parser.record_schema:
        if field.category == "static" and captures.get(field.name) != field.value:
            return failure(
                parser.parser_id,
                captures,
                current,
                f"static_field_mismatch:{field.name}:expected={field.value}:actual={captures.get(field.name)}",
                last_index,
                trace,
                last_layer,
            )
        if field.name in captures and captures[field.name] is not None:
            type_error = field_type_error(field, captures[field.name])
            if type_error:
                return failure(
                    parser.parser_id, captures, current, type_error,
                    last_index, trace, last_layer,
                )
        if field.allowed_when and not conditions_match(captures, field.allowed_when) and field.name in captures:
            return failure(
                parser.parser_id, captures, current, f"forbidden_field:{field.name}",
                last_index, trace, last_layer,
            )
        if field.required_when and conditions_match(captures, field.required_when) and missing_capture(captures, field.name):
            return failure(
                parser.parser_id, captures, current, f"missing_conditional_field:{field.name}",
                last_index, trace, last_layer,
            )
    missing = [name for name in parser.required_fields if missing_capture(captures, name)]
    if missing:
        return failure(
            parser.parser_id,
            captures,
            current,
            "missing_required_fields:" + ",".join(missing),
            last_index,
            trace,
            last_layer,
        )
    return {
        "ok": True,
        "status": "parsed",
        "raw": raw,
        "parser_id": parser.parser_id,
        "captures": captures,
        "residual": "",
        "error": None,
        "failed_stage": None,
        "failed_layer": None,
        "trace": trace,
    }

def merge_captures(current: dict, new: dict) -> dict:
    for name, value in new.items():
        if name in current and current[name] != value:
            raise ValueError(f"capture_collision:{name}:{current[name]!r}!={value!r}")
    return {**current, **new}

def failure(
    parser_id: str,
    captures: dict,
    residual: str,
    error: str,
    stage: int,
    trace: list,
    layer: str | None = None,
) -> dict:
    return {
        "ok": False,
        "status": "rejected",
        "raw": trace[0].get("input", residual) if trace else residual,
        "parser_id": parser_id,
        "captures": captures,
        "residual": residual,
        "error": error,
        "failed_stage": stage,
        "failed_layer": layer,
        "trace": trace,
    }
