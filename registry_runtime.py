from datetime import datetime
import ipaddress
import json
import os
import re

import grok
import pipeline
import tree_grok
from registry_schemas import Atom, Composite, FieldSpec, Layer, Literal, ParserDefinition, RegistrySnapshot, SourceRef


def normalize_parser_metadata(parser: ParserDefinition) -> ParserDefinition:
    schema = parser.record_schema or [
        FieldSpec(name=name, source=f"$.{name}", description=f"Captured field {name}")
        for name in parser.required_fields
    ]
    return parser.model_copy(update={
        "record_schema": schema,
        "description": parser.description or f"{parser.family} parser {parser.parser_id}",
    })


def enrich_record_schemas(snapshot: RegistrySnapshot) -> RegistrySnapshot:
    parsers = []
    for parser in snapshot.parsers:
        schema = list(parser.record_schema)
        names = {field.name for field in schema}
        for case in parser.evidence:
            result = execute_parser(snapshot, parser, case.raw)
            if not result["ok"]:
                continue
            for name in result["captures"]:
                if name not in names:
                    schema.append(FieldSpec(
                        name=name,
                        source=f"$.{name}",
                        required=False,
                        description=f"Captured field {name}",
                    ))
                    names.add(name)
        parsers.append(parser.model_copy(update={"record_schema": schema}))
    return snapshot.model_copy(update={"parsers": parsers})


def merge_parser_evidence(previous: ParserDefinition, current: ParserDefinition) -> ParserDefinition:
    evidence = list(previous.evidence)
    positions = {case.raw: index for index, case in enumerate(evidence)}
    for case in current.evidence:
        if case.raw in positions:
            previous_case = evidence[positions[case.raw]]
            evidence[positions[case.raw]] = case.model_copy(update={
                "expected": {**case.expected, **previous_case.expected},
            })
        else:
            evidence.append(case)
    schema = {field.name: field for field in previous.record_schema}
    for field in current.record_schema:
        if field.name in schema:
            previous_field = schema[field.name]
            schema[field.name] = field.model_copy(update={
                "required": previous_field.required or field.required,
                "description": field.description or previous_field.description,
            })
        else:
            schema[field.name] = field
    return current.model_copy(update={
        "evidence": evidence,
        "negative_evidence": list(dict.fromkeys([
            *previous.negative_evidence,
            *current.negative_evidence,
        ])),
        "required_fields": list(dict.fromkeys([
            *previous.required_fields,
            *current.required_fields,
        ])),
        "record_schema": list(schema.values()),
    })


def build_snapshot(
    base: RegistrySnapshot | None = None,
    atoms: list[Atom] | None = None,
    composites: list[Composite] | None = None,
    parsers: list[ParserDefinition] | None = None,
    family_descriptions: dict[str, str] | None = None,
    enrich: bool = True,
    literals: list[Literal] | None = None,
) -> RegistrySnapshot:
    base = base or RegistrySnapshot()
    literal_map = {item.name: item for item in base.literals}
    literal_map.update({item.name: item.identified() for item in literals or []})
    atom_map = {item.name: item for item in base.atoms}
    atom_map.update({item.name: item.identified() for item in atoms or []})
    composite_map = {item.name: item for item in base.composites}
    composite_map.update({item.name: item for item in composites or []})
    if enrich:
        literal_map = {
            name: item.model_copy(update={"description": item.description or f"Literal {name}"})
            for name, item in literal_map.items()
        }
        atom_map = {
            name: item.model_copy(update={"description": item.description or f"Grok atom {name}"})
            for name, item in atom_map.items()
        }
        composite_map = {
            name: item.model_copy(update={"description": item.description or f"Grok composite {name}"})
            for name, item in composite_map.items()
        }
    parser_map = {
        item.parser_id: normalize_parser_metadata(item) if enrich else item
        for item in base.parsers
    }
    for item in parsers or []:
        if item.parser_id in parser_map:
            item = merge_parser_evidence(parser_map[item.parser_id], item)
        parser_map[item.parser_id] = normalize_parser_metadata(item) if enrich else item
    names = set(literal_map) | set(atom_map) | set(composite_map)
    if len(names) != len(literal_map) + len(atom_map) + len(composite_map):
        raise ValueError("component_names_must_be_unique")

    resolved = {}
    visiting = set()

    def resolve(name: str) -> str:
        if name in resolved:
            return resolved[name]
        if name in visiting:
            raise ValueError(f"dependency_cycle:{name}")
        if name in literal_map:
            identifier = literal_map[name].id
        elif name in atom_map:
            identifier = atom_map[name].id
        elif name in composite_map:
            visiting.add(name)
            composite = composite_map[name]
            references = {match.group(1) for match in grok.GROK_REFERENCE.finditer(composite.pattern)}
            if not references:
                raise ValueError(f"composite_has_no_dependencies:{name}")
            dependencies = {reference: resolve(reference) for reference in sorted(references)}
            identifier = composite.model_copy(update={"dependencies": dependencies}).identified().id
            visiting.remove(name)
        else:
            raise ValueError(f"unknown_dependency:{name}")
        resolved[name] = identifier
        return identifier

    for name in names:
        resolve(name)
    families = dict(base.family_descriptions)
    families.update(family_descriptions or {})
    for parser in parser_map.values():
        if not families.get(parser.family):
            families[parser.family] = parser.description or parser.family
    snapshot = RegistrySnapshot(
        family_descriptions=families,
        literals=sorted(literal_map.values(), key=lambda item: item.name),
        atoms=sorted(atom_map.values(), key=lambda item: item.name),
        composites=sorted(resolved_composites(composite_map, resolved), key=lambda item: item.name),
        parsers=sorted(parser_map.values(), key=lambda item: item.parser_id),
    )
    components = component_map(snapshot)
    for composite in snapshot.composites:
        if composite.syntax != "tree":
            continue
        tree_grok.parse_pattern(composite.pattern)
        for match in grok.GROK_REFERENCE.finditer(composite.pattern):
            target = components[match.group(1)]
            if hasattr(target, "syntax") and target.syntax != "tree":
                raise ValueError(f"tree_reference_requires_tree_composite:{target.name}")
    if not enrich:
        return snapshot
    return enrich_record_schemas(ensure_near_miss_evidence(snapshot))


def resolved_composites(composites: dict[str, Composite], resolved: dict[str, str]) -> list[Composite]:
    result = []
    for name, composite in composites.items():
        references = {match.group(1) for match in grok.GROK_REFERENCE.finditer(composite.pattern)}
        dependencies = {reference: resolved[reference] for reference in sorted(references)}
        result.append(composite.model_copy(update={"dependencies": dependencies}).identified())
    return result


def ensure_near_miss_evidence(snapshot: RegistrySnapshot) -> RegistrySnapshot:
    parsers = []
    for parser in snapshot.parsers:
        negative = set(parser.negative_evidence)
        candidates = [
            (other.family != parser.family, case.raw)
            for other in snapshot.parsers
            if other.parser_id != parser.parser_id
            for case in other.evidence
        ]
        for _, raw in sorted(candidates):
            if not execute_parser(snapshot, parser, raw)["ok"]:
                negative.add(raw)
                break
        parsers.append(parser.model_copy(update={"negative_evidence": sorted(negative)}))
    return snapshot.model_copy(update={"parsers": parsers})


def atom_pattern_issues(atom: Atom) -> list[dict]:
    dynamic = False
    whitespace = False
    in_class = False
    index = 0
    while index < len(atom.pattern):
        char = atom.pattern[index]
        if char == "\\":
            if index + 1 < len(atom.pattern) and atom.pattern[index + 1] in "dDsSwWbB":
                dynamic = True
            index += 2
            continue
        if char == "[":
            in_class = True
            dynamic = True
        elif char == "]":
            in_class = False
        elif char == "." or char in "*+{":
            dynamic = True
        elif char == "?" and (index == 0 or atom.pattern[index - 1] != ":"):
            dynamic = True
        elif char.isspace() and not in_class:
            whitespace = True
        index += 1
    issues = []
    if "%{" in atom.pattern:
        issues.append({"kind": "architecture", "error": "atom_contains_component_reference", "name": atom.name})
    if not dynamic:
        issues.append({"kind": "architecture", "error": "static_atom_should_be_literal", "name": atom.name})
    elif whitespace:
        issues.append({"kind": "architecture", "error": "composite_atom_pattern", "name": atom.name})
    return issues


def catch_all_composite(snapshot: RegistrySnapshot, name: str) -> bool:
    try:
        value = grok.compile_grok(f"%{{{name}}}", definitions(snapshot)).pattern.strip()
    except Exception:
        return False
    value = value.removeprefix("^").removesuffix("$")
    while value.startswith("(?:") and value.endswith(")"):
        value = value[3:-1]
    while value.startswith("(?P<") and value.endswith(")"):
        value = value[value.index(">") + 1:-1]
    while value.startswith("(?<") and value.endswith(")"):
        value = value[value.index(">") + 1:-1]
    return value in {".*", ".+"}


def definitions(snapshot: RegistrySnapshot) -> dict[str, str]:
    literal_patterns = {
        item.name: "(?:" + "|".join(re.escape(value) for value in item.values) + ")"
        for item in snapshot.literals
    }
    return {
        **literal_patterns,
        **{item.name: item.pattern for item in snapshot.atoms},
        **{item.name: item.pattern for item in snapshot.composites},
    }


def component_map(snapshot: RegistrySnapshot) -> dict:
    return {
        item.name: item
        for item in [*snapshot.literals, *snapshot.atoms, *snapshot.composites]
    }


def execute_grok(snapshot: RegistrySnapshot, name: str, raw: str, mode: str = "fullmatch") -> dict:
    components = component_map(snapshot)
    component = components.get(name)
    if component is not None and getattr(component, "syntax", "grok") == "tree":
        return tree_grok.execute_composite(name, raw, components, definitions(snapshot), mode=mode)
    if mode in {"probe", "prefix"}:
        return grok.probe_pattern(f"%{{{name}}}", raw, definitions(snapshot))
    return grok.execute_pattern(name, raw, definitions(snapshot))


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


def probe_json(raw: str) -> dict:
    try:
        document, end = json.JSONDecoder().raw_decode(raw)
    except json.JSONDecodeError as error:
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": f"invalid_json:{error}"}
    except RecursionError:
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": "resource_limit:json_recursion"}
    if not isinstance(document, dict):
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": "json_object_expected"}
    resource_error = pipeline.json_resource_error(document)
    if resource_error:
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": resource_error}
    if any(key.startswith("$") for key in document):
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": "reserved_field_collision"}
    matched = raw[:end]
    residual = raw[end:]
    return {
        "ok": True,
        "captures": document,
        "matched": matched,
        "residual": residual,
        "span": [0, end],
        "error": None,
        "fields": {
            **document,
            "$body": matched,
            "$remainder": residual,
            "$span": [0, end],
        },
    }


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
            codec = pipeline.try_parse(layer.codec, current, layer.params)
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


def dispatch(snapshot: RegistrySnapshot, raw: str) -> dict:
    matches = []
    attempts = []
    for parser in snapshot.parsers:
        result = execute_parser(snapshot, parser, raw)
        if result["ok"]:
            matches.append({"parser_id": parser.parser_id, "result": result})
        else:
            attempts.append(result)
    if len(matches) == 1:
        return {"status": "covered", "ok": True, **matches[0]}
    if matches:
        return {
            "status": "ambiguous",
            "ok": False,
            "matches": matches,
            "error": "multiple_parsers_matched",
        }
    attempts.sort(key=lambda item: item["failed_stage"] if item["failed_stage"] is not None else -1, reverse=True)
    return {
        "status": "unknown",
        "ok": False,
        "matches": [],
        "error": "no_parser_matched",
        "diagnosis": attempts[0] if attempts else None,
    }


def execute_observation(snapshot: RegistrySnapshot, raw: str) -> dict:
    selected = dispatch(snapshot, raw)
    if selected["status"] == "covered":
        return {
            "status": "parsed",
            "dispatch_status": "covered",
            "ok": True,
            "raw": raw,
            "parser_id": selected["parser_id"],
            "result": selected["result"],
            "captures": selected["result"]["captures"],
            "residual": selected["result"]["residual"],
            "trace": selected["result"].get("trace", []),
            "error": None,
        }
    return {
        "status": "rejected",
        "dispatch_status": selected["status"],
        "ok": False,
        "raw": raw,
        "parser_id": selected.get("parser_id"),
        "captures": {},
        "residual": raw,
        "trace": [],
        "error": selected.get("error", "no_parser_matched"),
        "diagnosis": selected.get("diagnosis"),
        "matches": selected.get("matches", []),
    }


def field_contract_issues(snapshot: RegistrySnapshot, parser: ParserDefinition) -> list[dict]:
    issues = []
    if not parser.description.strip():
        issues.append({"kind": "documentation", "parser_id": parser.parser_id, "error": "missing_parser_description"})
    if not snapshot.family_descriptions.get(parser.family, "").strip():
        issues.append({"kind": "documentation", "parser_id": parser.parser_id, "error": "missing_family_description"})
    required = {field.name for field in parser.record_schema if field.required}
    if required != set(parser.required_fields):
        issues.append({
            "kind": "schema_required_mismatch",
            "parser_id": parser.parser_id,
            "required_fields": sorted(parser.required_fields),
            "schema_required": sorted(required),
        })
    names = [field.name for field in parser.record_schema]
    if len(names) != len(set(names)):
        issues.append({"kind": "duplicate_schema_field", "parser_id": parser.parser_id})
    for field in parser.record_schema:
        if not field.description.strip():
            issues.append({"kind": "missing_field_description", "parser_id": parser.parser_id, "field": field.name})
        if not field.source.startswith("$"):
            issues.append({"kind": "invalid_field_source", "parser_id": parser.parser_id, "field": field.name})
        if field.category == "static" and field.value is None:
            issues.append({"kind": "missing_static_value", "parser_id": parser.parser_id, "field": field.name})
        if field.category == "dynamic" and field.value is not None:
            issues.append({"kind": "dynamic_field_has_static_value", "parser_id": parser.parser_id, "field": field.name})
    return issues


def unreachable_components(snapshot: RegistrySnapshot) -> list[dict]:
    reachable = set()
    pending = []
    for parser in snapshot.parsers:
        pending.extend(
            layer.composite for layer in parser.layers
            if layer.kind == "grok"
        )
    composites = {item.name: item for item in snapshot.composites}
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        composite = composites.get(name)
        if composite is not None:
            pending.extend(match.group(1) for match in grok.GROK_REFERENCE.finditer(composite.pattern))
    components = [
        *[(item.name, "literal") for item in snapshot.literals],
        *[(item.name, "atom") for item in snapshot.atoms],
        *[(item.name, "composite") for item in snapshot.composites],
    ]
    return [
        {"kind": "unreachable_component", "component_kind": component_kind, "name": name}
        for name, component_kind in components
        if name not in reachable
    ]


def component_validation_issues(snapshot: RegistrySnapshot) -> list[dict]:
    issues = []
    try:
        normalized = build_snapshot(snapshot, enrich=False)
        if normalized.content_hash() != snapshot.content_hash():
            issues.append({"kind": "structure", "error": "invalid_identity_or_dependency_pins"})
    except Exception as error:
        return [{"kind": "structure", "error": str(error)}]
    for literal in snapshot.literals:
        if not literal.description.strip():
            issues.append({"kind": "documentation", "name": literal.name, "error": "missing_literal_description"})
        issues.extend(grok_example_issues(snapshot, literal.name, literal.values, literal.negative_examples))
    for atom in snapshot.atoms:
        if not atom.description.strip():
            issues.append({"kind": "documentation", "name": atom.name, "error": "missing_atom_description"})
        issues.extend(atom_pattern_issues(atom))
        issues.extend(grok_example_issues(snapshot, atom.name, atom.positive_examples, atom.negative_examples))
    for composite in snapshot.composites:
        if not composite.description.strip():
            issues.append({"kind": "documentation", "name": composite.name, "error": "missing_composite_description"})
        if "syntax" not in composite.model_fields_set:
            issues.append({"kind": "architecture", "name": composite.name, "error": "implicit_composite_syntax"})
        issues.extend(grok_example_issues(snapshot, composite.name, composite.positive_examples, composite.negative_examples))
    return issues


def validate_snapshot(snapshot: RegistrySnapshot) -> dict:
    issues = component_validation_issues(snapshot)
    issues.extend(unreachable_components(snapshot))
    snapshot = ensure_near_miss_evidence(snapshot)
    positive_raw = set()
    for parser in snapshot.parsers:
        issues.extend(field_contract_issues(snapshot, parser))
        for layer in parser.layers:
            if layer.kind == "grok" and catch_all_composite(snapshot, layer.composite):
                issues.append({
                    "kind": "catch_all",
                    "parser_id": parser.parser_id,
                    "composite": layer.composite,
                })
        if len(snapshot.parsers) > 1:
            sibling_raw = {
                case.raw
                for other in snapshot.parsers
                if other.parser_id != parser.parser_id
                for case in other.evidence
            }
            if not sibling_raw.intersection(parser.negative_evidence):
                issues.append({"kind": "missing_near_miss", "parser_id": parser.parser_id})
        for case in parser.evidence:
            positive_raw.add(case.raw)
            result = execute_parser(snapshot, parser, case.raw)
            if not result["ok"]:
                issues.append({
                    "kind": "semantic" if result["error"].startswith("invalid_field_type") else "positive_evidence",
                    "parser_id": parser.parser_id,
                    "raw": case.raw,
                    "error": result["error"],
                })
                continue
            missing_expected = [name for name in parser.required_fields if name not in case.expected]
            if missing_expected:
                issues.append({
                    "kind": "missing_expected_captures",
                    "parser_id": parser.parser_id,
                    "fields": missing_expected,
                    "raw": case.raw,
                })
            undocumented = sorted(set(result["captures"]) - {field.name for field in parser.record_schema})
            if undocumented:
                issues.append({
                    "kind": "undocumented_captures",
                    "parser_id": parser.parser_id,
                    "fields": undocumented,
                    "raw": case.raw,
                })
            for name, expected in case.expected.items():
                if result["captures"].get(name) != expected:
                    issues.append({
                        "kind": "capture_mismatch",
                        "parser_id": parser.parser_id,
                        "field": name,
                        "expected": expected,
                        "actual": result["captures"].get(name),
                        "raw": case.raw,
                    })
        for raw in parser.negative_evidence:
            if execute_parser(snapshot, parser, raw)["ok"]:
                issues.append({"kind": "negative_evidence", "parser_id": parser.parser_id, "raw": raw})
    for raw in sorted(positive_raw):
        result = dispatch(snapshot, raw)
        if result["status"] != "covered":
            issues.append({"kind": "global_dispatch", "raw": raw, "error": result["status"]})
    return validation_report(issues, len(positive_raw))


def validate_components(snapshot: RegistrySnapshot) -> dict:
    return validation_report(component_validation_issues(snapshot), 0)


def validation_report(issues: list[dict], evidence: int) -> dict:
    architecture_kinds = {
        "architecture", "structure", "unreachable_component", "catch_all",
        "schema_required_mismatch", "invalid_field_source", "missing_near_miss",
    }
    scopes = {
        "architecture": {
            "ok": not any(issue["kind"] in architecture_kinds for issue in issues),
            "checks": ["component_taxonomy", "dependencies", "layers", "catch_all", "field_contract"],
        },
        "execution": {
            "ok": not any(issue["kind"] not in architecture_kinds | {"documentation", "semantic"} for issue in issues),
            "checks": ["component_examples", "parser_evidence", "global_dispatch"],
        },
        "semantic": {
            "ok": not any(issue["kind"] == "semantic" for issue in issues),
            "checks": ["field_value_types"],
        },
        "documentation": {
            "ok": not any(issue["kind"] == "documentation" for issue in issues),
            "checks": ["required_descriptions"],
        },
    }
    return {
        "ok": not issues,
        "issues": issues,
        "evidence": evidence,
        "scopes": scopes,
        "not_checked": ["independent_golden", "unknown_generalization"],
    }


def grok_example_issues(snapshot: RegistrySnapshot, name: str, positive: list[str], negative: list[str]) -> list[dict]:
    issues = []
    for raw in positive:
        result = execute_grok(snapshot, name, raw)
        if not result["ok"]:
            issue = {"kind": "grok_positive", "name": name, "raw": raw, "error": result["error"]}
            for key in ("failing_path", "matched_prefix", "failed_input", "remaining_input", "residual", "trace"):
                if result.get(key) is not None:
                    issue[key] = result[key]
            issues.append(issue)
    for raw in negative:
        if execute_grok(snapshot, name, raw)["ok"]:
            issues.append({"kind": "grok_negative", "name": name, "raw": raw})
    return issues
