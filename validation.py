import json

import grok
import pipeline
import registry_quality
from schemas import (
    FieldConstraint,
    GrokPattern,
    Observation,
    ParserDefinition,
    ParserReference,
    ParserResult,
    RecordField,
    ResearchBatch,
    ResearchBatchResponse,
    Response,
)
import storage


def bounded(value: object) -> str:
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return serialized if len(serialized) <= 4000 else serialized[:4000] + "…"


def difference(field: str, stored: object, received: object) -> dict:
    return {
        "field": field,
        "stored": bounded(stored),
        "received": bounded(received),
    }


def persistence_details(candidates: list[dict]) -> dict:
    candidates.sort(key=lambda item: (len(item["differences"]), -item["revision"]))
    return {
        "comparison_scope": "all_revisions",
        "closest_matches": candidates[:3],
    }


def resolve_response_parser(response: Response) -> tuple[Response, dict | None]:
    if not isinstance(response.parser, ParserReference):
        return response, None
    reference = response.parser
    saved = storage.get_family(reference.family_id, reference.revision)
    if not saved["ok"]:
        return response, {
            "error": "parser_reference_not_found",
            "message": "Response.parser ссылается на несуществующую Family revision.",
            "recovery": "Сохрани candidate и проверь execute_parser_revision либо верни существующие family_id/revision.",
            "details": saved,
        }
    family = saved["family"]
    parser = ParserDefinition(
        kind="pipeline" if family["stages"] else "grok",
        patterns=family["patterns"],
        layers=family["layers"],
        stages=family["stages"],
        constraints=family["constraints"],
    )
    return response.model_copy(update={
        "parser": parser,
        "record_schema": [
            RecordField.model_validate(field)
            for field in family["record_schema"]
        ],
    }), None


def check_response(response: Response, raw: str | list[str]) -> dict | None:
    raws = [raw] if isinstance(raw, str) else raw
    structure_paths = {layer.path for layer in response.structure}
    invalid_sources = [
        {"field": field.name, "source": field.source}
        for field in response.record_schema
        if field.category == "dynamic" and field.source not in structure_paths
    ]
    if invalid_sources:
        return {
            "error": "contract_source_mismatch",
            "message": "Каждый dynamic record_schema.source должен быть точным path из structure.",
            "recovery": (
                "Исправь structure или record_schema.source: добавь отсутствующие пути значений "
                "и используй канонический путь $ для raw. Затем повтори полный Response."
            ),
            "details": {"invalid_sources": invalid_sources},
        }

    if response.parser.kind == "pipeline":
        return check_pipeline_response(response, raws)

    pattern_issues = grok.validate_patterns(response.parser.patterns)
    if pattern_issues:
        return {
            "error": "grok_pattern_validation_failed",
            "message": "Grok-конструкции не прошли зависимости или исполняемые примеры.",
            "recovery": (
                "Исправь определения и positive/negative examples. Примеры должны быть полными "
                "входами для соответствующей конструкции, затем повтори execute_grok_parser."
            ),
            "details": {"issues": pattern_issues},
        }

    registry_conflicts = []
    for pattern in response.parser.patterns:
        existing = storage.get_grok(pattern.name)
        if not existing["ok"]:
            continue
        stored = existing["pattern"]
        if stored["definition"] != pattern.definition:
            registry_conflicts.append(pattern.name)
    if registry_conflicts:
        return {
            "error": "grok_registry_conflict",
            "message": "Response patterns расходятся с глобальным Grok Registry.",
            "recovery": "Используй сохранённые definition/description/examples или сохрани согласованную конструкцию под новым именем.",
            "details": {"patterns": registry_conflicts},
        }

    patterns = {pattern.name: pattern.definition for pattern in response.parser.patterns}
    for sample_index, sample_raw in enumerate(raws):
        parser_result = grok.execute_parser(response.parser.layers, patterns, sample_raw)
        validation = grok.validate_result(
            ParserResult.model_validate(parser_result),
            response.record_schema,
            response.parser.constraints,
        )
        if not validation["ok"]:
            return {
                "error": "parser_validation_failed",
                "message": "Финальный parser не прошёл независимое исполнение на исходных RAW-строках.",
                "recovery": (
                    "Исправь parser, вызови execute_grok_parser, validate_grok_result и "
                    "evaluate_candidate, затем сохрани корректную Family. Не выдумывай результат проверки."
                ),
                "details": {
                    "sample_index": sample_index,
                    "raw": sample_raw,
                    "issues": validation["issues"],
                    "failed_layer": parser_result.get("failed_layer"),
                    "residual": parser_result.get("residual"),
                },
            }
        quality_issues = registry_quality.extraction_quality_issues(
            {
                "record_schema": [
                    field.model_dump(mode="json")
                    for field in response.record_schema
                ],
                "patterns": [
                    pattern.model_dump(mode="json")
                    for pattern in response.parser.patterns
                ],
                "layers": [
                    layer.model_dump(mode="json")
                    for layer in response.parser.layers
                ],
                "stages": [
                    stage.model_dump(mode="json")
                    for stage in response.parser.stages
                ],
            },
            parser_result["captures"],
        )
        if quality_issues:
            return {
                "error": "structured_terminal_bypass",
                "message": "Structured terminal values не должны скрываться в generic string captures.",
                "recovery": "Добавь отдельный слой и явный тип/поле для structured value вместо opaque message.",
                "details": {
                    "sample_index": sample_index,
                    "raw": sample_raw,
                    "issues": quality_issues,
                },
            }

    pattern_objects = {
        pattern.name: pattern.model_dump(mode="json") for pattern in response.parser.patterns
    }
    layers = [layer.model_dump(mode="json") for layer in response.parser.layers]
    record_schema = [field.model_dump(mode="json") for field in response.record_schema]
    constraints = [constraint.model_dump(mode="json") for constraint in response.parser.constraints]
    candidates = []
    for item in storage.list_parser_revisions():
        if item.get("target", "research") != "research":
            continue
        family = storage.get_family(item["family_id"], item["revision"])["family"]
        family_patterns = {
            pattern["name"]: GrokPattern.model_validate(pattern).model_dump(mode="json")
            for pattern in family["patterns"]
        }
        family_constraints = [
            FieldConstraint.model_validate(rule).model_dump(mode="json")
            for rule in family["constraints"]
        ]
        if (
            family["layers"] == layers
            and family_patterns == pattern_objects
            and family["record_schema"] == record_schema
            and family_constraints == constraints
        ):
            return None
        differences = []
        if family_patterns != pattern_objects:
            differences.append(difference("patterns", family_patterns, pattern_objects))
        if family["layers"] != layers:
            differences.append(difference("layers", family["layers"], layers))
        if family["record_schema"] != record_schema:
            differences.append(difference("record_schema", family["record_schema"], record_schema))
        if family_constraints != constraints:
            differences.append(difference("constraints", family_constraints, constraints))
        candidates.append({
            "family_id": item["family_id"],
            "revision": item["revision"],
            "differences": differences,
        })
    return {
        "error": "parser_not_persisted",
        "message": "Исполненный Response.parser не совпадает ни с одной сохранённой Family.",
        "recovery": (
            "Для новой или изменённой грамматики сохрани все конструкции и Family через "
            "save_grok_pattern/save_parser_family и проверь через get_parser_family. "
            "Для reuse верни parser и record_schema существующей Family без изменений."
        ),
        "details": {
            "expected": "patterns, layers, record_schema и constraints должны совпасть с содержимым SQLite.",
            **persistence_details(candidates),
        },
    }


def check_pipeline_response(response: Response, raw: str | list[str]) -> dict | None:
    raws = [raw] if isinstance(raw, str) else raw
    for sample_index, sample_raw in enumerate(raws):
        parser_result = pipeline.execute_pipeline(response.parser.stages, sample_raw)
        validation = grok.validate_result(
            ParserResult.model_validate(parser_result),
            response.record_schema,
            response.parser.constraints,
        )
        if not validation["ok"]:
            return {
                "error": "parser_validation_failed",
                "message": "Финальный pipeline не прошёл независимое исполнение на исходных RAW-строках.",
                "recovery": (
                    "Исправь stages/record_schema, вызови execute_pipeline_parser, "
                    "validate_pipeline_result и evaluate_pipeline_candidate, затем сохрани корректную Family."
                ),
                "details": {
                    "sample_index": sample_index,
                    "raw": sample_raw,
                    "issues": validation["issues"],
                    "failed_layer": parser_result.get("failed_layer"),
                    "residual": parser_result.get("residual"),
                },
            }
        quality_issues = registry_quality.extraction_quality_issues(
            {
                "record_schema": [
                    field.model_dump(mode="json")
                    for field in response.record_schema
                ],
                "patterns": [
                    pattern.model_dump(mode="json")
                    for pattern in response.parser.patterns
                ],
                "layers": [
                    layer.model_dump(mode="json")
                    for layer in response.parser.layers
                ],
                "stages": [
                    stage.model_dump(mode="json")
                    for stage in response.parser.stages
                ],
            },
            parser_result["captures"],
        )
        if quality_issues:
            return {
                "error": "structured_terminal_bypass",
                "message": "Structured terminal values не должны скрываться в generic string captures.",
                "recovery": "Добавь отдельный слой и явный тип/поле для structured value вместо opaque message.",
                "details": {
                    "sample_index": sample_index,
                    "raw": sample_raw,
                    "issues": quality_issues,
                },
            }

    stages = [stage.model_dump(mode="json") for stage in response.parser.stages]
    record_schema = [field.model_dump(mode="json") for field in response.record_schema]
    constraints = [constraint.model_dump(mode="json") for constraint in response.parser.constraints]
    candidates = []
    for item in storage.list_parser_revisions():
        if item.get("target", "research") != "research":
            continue
        family = storage.get_family(item["family_id"], item["revision"])["family"]
        family_constraints = [
            FieldConstraint.model_validate(rule).model_dump(mode="json")
            for rule in family["constraints"]
        ]
        if (
            family["stages"] == stages
            and family["patterns"] == []
            and family["layers"] == []
            and family["record_schema"] == record_schema
            and family_constraints == constraints
        ):
            return None
        differences = []
        if family["stages"] != stages:
            differences.append(difference("stages", family["stages"], stages))
        if family["patterns"] or family["layers"]:
            differences.append(difference(
                "compatibility",
                {"patterns": family["patterns"], "layers": family["layers"]},
                {"patterns": [], "layers": []},
            ))
        if family["record_schema"] != record_schema:
            differences.append(difference("record_schema", family["record_schema"], record_schema))
        if family_constraints != constraints:
            differences.append(difference("constraints", family_constraints, constraints))
        candidates.append({
            "family_id": item["family_id"],
            "revision": item["revision"],
            "differences": differences,
        })
    return {
        "error": "parser_not_persisted",
        "message": "Исполненный Response.parser не совпадает ни с одной сохранённой pipeline Family.",
        "recovery": (
            "Для новой или изменённой грамматики сохрани pipeline через save_pipeline_family "
            "и проверь через get_parser_family. Для reuse верни существующие stages без изменений."
        ),
        "details": {
            "expected": "stages, record_schema и constraints должны совпасть с содержимым SQLite.",
            **persistence_details(candidates),
        },
    }


def check_batch_response(response: ResearchBatchResponse, batch: ResearchBatch) -> dict | None:
    samples_by_id = {sample.sample_id: sample.raw for sample in batch.samples}
    expected_ids = set(samples_by_id)
    assigned_ids = [
        sample_id
        for group in response.groups
        for sample_id in group.sample_ids
    ] + response.unresolved_sample_ids
    assigned_set = set(assigned_ids)
    duplicate_ids = sorted({sample_id for sample_id in assigned_ids if assigned_ids.count(sample_id) > 1})
    unknown_ids = sorted(assigned_set - expected_ids)
    missing_ids = sorted(expected_ids - assigned_set)
    if duplicate_ids or unknown_ids or missing_ids:
        return {
            "error": "batch_assignment_invalid",
            "message": "Каждый sample_id должен ровно один раз попасть в группу или unresolved_sample_ids.",
            "recovery": (
                "Исправь только распределение sample_ids. Не дублируй примеры, не придумывай "
                "новые sample_id и не оставляй входные примеры без назначения."
            ),
            "details": {
                "duplicate_sample_ids": duplicate_ids,
                "unknown_sample_ids": unknown_ids,
                "missing_sample_ids": missing_ids,
            },
        }

    for group_index, group in enumerate(response.groups):
        problem = check_response(
            group.response,
            [samples_by_id[sample_id] for sample_id in group.sample_ids],
        )
        if problem:
            return {
                **problem,
                "details": {
                    **problem.get("details", {}),
                    "group_index": group_index,
                    "sample_ids": group.sample_ids,
                },
            }
    return None
