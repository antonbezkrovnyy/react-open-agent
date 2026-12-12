from typing import TypeVar

from pydantic import BaseModel

from parser_agent.engine import pipeline

from parser_agent.domain.models import Atom, Composite, ParserDefinition, RegistrySnapshot, SourceRef
from parser_agent.domain.models import Literal as LiteralComponent
from parser_agent.engine import build_snapshot, dispatch, execute_component, execute_parser, pointer_value


ModelT = TypeVar("ModelT", bound=BaseModel)


def preview_model(model: type[ModelT], item: dict, raw: str) -> ModelT:
    data = {key: value for key, value in dict(item).items() if key in model.model_fields}
    if model in {LiteralComponent, Atom, Composite}:
        if model is LiteralComponent:
            if not data.get("values"):
                data["values"] = [raw or "preview"]
        elif not data.get("positive_examples"):
            data["positive_examples"] = [raw or "preview"]
        if not data.get("negative_examples"):
            data["negative_examples"] = ["preview-negative"]
    if model is ParserDefinition:
        if not data.get("parser_id"):
            data["parser_id"] = "preview.event"
        if not data.get("family"):
            data["family"] = str(data["parser_id"]).split(".")[0]
        if not data.get("required_fields"):
            layers = [layer if isinstance(layer, dict) else layer.model_dump(mode="json") for layer in data.get("layers", [])]
            codec_layer = next((layer for layer in layers if layer.get("source") == "$raw" and layer.get("kind") == "codec"), None)
            codec = codec_layer.get("codec") if codec_layer is not None else None
            if codec_layer is not None and codec is not None:
                decoded = pipeline.try_parse(str(codec), raw, codec_layer.get("params", {}))
                data["required_fields"] = list(decoded["fields"]) if decoded["ok"] else ["preview"]
                if decoded["ok"] and not data.get("record_schema"):
                    def field_type(value):
                        if isinstance(value, bool):
                            return "boolean"
                        if isinstance(value, int):
                            return "integer"
                        if isinstance(value, (dict, list)):
                            return "json"
                        return "string"
                    data["record_schema"] = [
                        {"name": name, "source": f"$.{name}", "type": field_type(value)}
                        for name, value in decoded["fields"].items()
                    ]
        if not data.get("evidence"):
            # Заглушка-кейс: preview не валидирует expected, но форма требует непустой.
            data["evidence"] = [{
                "raw": raw or "preview",
                "expected": {name: "" for name in data.get("required_fields") or ["preview"]},
            }]
        if not data.get("negative_evidence"):
            data["negative_evidence"] = ["preview-negative"]
    return model.model_validate(data)

def decoded_input(raw: str, codec: str, params: dict, path: str, layer_id: str = "root") -> tuple[str | None, dict | None]:
    decoded = pipeline.try_parse(codec, raw, params)
    if not decoded["ok"]:
        return None, {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": decoded["error"]}
    value, error = pointer_value(decoded["fields"], path)
    if error:
        return None, {"ok": False, "captures": decoded["fields"], "matched": "", "residual": raw, "error": error}
    if not isinstance(value, str):
        return None, {"ok": False, "captures": decoded["fields"], "matched": "", "residual": raw, "error": f"invalid_source_type:{layer_id}:expected_string"}
    return value, None

def component_input(snapshot: RegistrySnapshot, raw: str) -> tuple[str | None, dict | None]:
    for parser in snapshot.parsers:
        codec_layer = next((layer for layer in parser.layers if layer.source == "$raw" and layer.kind == "codec"), None)
        if codec_layer is None:
            continue
        pattern_layer = next((layer for layer in parser.layers if layer.kind == "pattern" and getattr(layer.source, "layer", None) == codec_layer.id), None)
        codec = codec_layer.codec
        if pattern_layer is None or codec is None:
            continue
        source_path = pattern_layer.source.path if isinstance(pattern_layer.source, SourceRef) else ""
        return decoded_input(raw, codec, codec_layer.params, source_path, pattern_layer.id)
    return raw, None

def candidate_snapshot(snapshot: RegistrySnapshot, definitions_input: dict, raw: str) -> RegistrySnapshot:
    return build_snapshot(
        snapshot,
        literals=[preview_model(LiteralComponent, item, raw) for item in definitions_input.get("literals", [])],
        atoms=[preview_model(Atom, item, raw) for item in definitions_input.get("atoms", [])],
        composites=[preview_model(Composite, item, raw) for item in definitions_input.get("composites", [])],
        parsers=[preview_model(ParserDefinition, item, raw) for item in definitions_input.get("parsers", [])],
        family_descriptions=definitions_input.get("family_descriptions"),
    )

def preview(snapshot: RegistrySnapshot, definitions_input: dict, raw: str, parser_id: str | None = None, component_name: str | None = None) -> dict:
    candidate = candidate_snapshot(snapshot, definitions_input, raw)
    preview_input = raw
    if component_name is not None:
        component_raw, input_error = component_input(candidate, raw)
        preview_input = component_raw if component_raw is not None else raw
        result = input_error if input_error is not None else execute_component(
            candidate, component_name, component_raw if component_raw is not None else raw, mode="prefix",
        )
    elif parser_id is not None:
        parser = next((item for item in candidate.parsers if item.parser_id == parser_id), None)
        result = {"ok": False, "error": "parser_not_found", "parser_id": parser_id} if parser is None else execute_parser(candidate, parser, raw)
    else:
        result = dispatch(candidate, raw)
    trace = result.get("trace") or []
    source_trace = next((item for item in reversed(trace) if item.get("kind") == "pattern" and "input" in item), trace[-1] if trace and "input" in trace[-1] else None)
    if source_trace:
        preview_input = source_trace["input"]
        if "matched" not in result:
            result = {**result, "matched": source_trace.get("matched", ""), "matched_prefix": source_trace.get("matched_prefix", source_trace.get("matched", ""))}
    return {"state_hash": candidate.content_hash(), "input": preview_input, "result": result}
