from typing import cast

from parser_registry.config import Settings
from parser_registry.domain.issues import ExecutionResult
from parser_registry.domain.models import ParserDefinition, RegistrySnapshot, SourceRef

from .fields import conditions_match, field_type_error, missing_capture
from .layers import layer_input, layers_for_parser, ordered_layers, probe_coverage_error
from .matchers.codecs import probe_json, try_parse
from .matchers.components import execute_component


def execute_parser(snapshot: RegistrySnapshot, parser: ParserDefinition, raw: str) -> ExecutionResult:
    max_raw_chars = Settings.positive_int("PARSER_MAX_RAW_CHARS", 100000)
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
        current = cast(str, current)
        if layer.mode == "probe":
            if layer.kind == "pattern":
                result = execute_component(snapshot, cast(str, layer.composite), current, mode="probe")
            else:
                result = probe_json(current)
        elif layer.kind == "pattern":
            result = execute_component(snapshot, cast(str, layer.composite), current)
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
) -> ExecutionResult:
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
