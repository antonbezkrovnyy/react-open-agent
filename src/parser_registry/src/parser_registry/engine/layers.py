from parser_registry.domain.models import Layer, ParserDefinition, SourceRef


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
