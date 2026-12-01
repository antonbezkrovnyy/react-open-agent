from collections.abc import Callable
import json
from datetime import datetime
from typing import Annotated, Any, Literal

from ddgs import DDGS
from langchain.agents.middleware import wrap_tool_call
from langchain.messages import ToolMessage
from langchain.tools.tool_node import ToolCallRequest
from langchain_core.tools import tool
from pydantic import Field, ValidationError

import grok
import pipeline
import registry_quality
import semantic
from schemas import (
    ConstraintsInput,
    FamilyDescription,
    GrokPattern,
    LayersInput,
    Observation,
    ParserBaseline,
    ParserDescription,
    ParserResult,
    PatternDefinition,
    PatternMap,
    PatternName,
    RawInput,
    RecordField,
    RecordSchemaInput,
    StagesInput,
)
import storage


def registry_pattern_definitions(patterns: PatternMap = {}) -> dict[str, str]:
    definitions = {item["name"]: item["definition"] for item in storage.list_grok()}
    definitions.update(patterns)
    return definitions


def attach_parser_neighborhood(result: dict, key: str) -> dict:
    import dag_adapter

    for item in result.get(key, []):
        item["neighborhood"] = dag_adapter.parser_neighborhood(
            item["family_id"],
            item["revision"],
        )
    return result


def attach_grok_neighborhood(result: dict) -> dict:
    import dag_adapter

    for item in result.get("patterns", []):
        item["neighborhood"] = dag_adapter.grok_neighborhood(item["name"])
    return result


def error_response(code: str, message: str, **details) -> str:
    return json.dumps(
        {"ok": False, "error": code, "message": message, **details},
        ensure_ascii=False,
        default=str,
    )


def validation_error_response(
    error: ValidationError,
    recovery: str = "Исправьте перечисленные параметры и повторите вызов.",
) -> str:
    details = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"]) or "arguments"
        details.append({
            "parameter": location,
            "problem": item["msg"],
            "received": repr(item.get("input"))[:500],
        })
    return error_response(
        "invalid_arguments",
        recovery,
        invalid_parameters=details,
        expected="JSON-объект с типами и вложенными полями из требуемой схемы данных.",
    )


def tool_error_response(error: Exception) -> str:
    return error_response(
        "tool_execution_failed",
        f"Инструмент не выполнен: {type(error).__name__}: {error}",
        recovery="Исправьте указанную причину или используйте другой корректный вызов.",
    )


@wrap_tool_call
def handle_tool_errors(
    request: ToolCallRequest,
    handler: Callable[[ToolCallRequest], ToolMessage],
) -> ToolMessage:
    try:
        return handler(request)
    except ValidationError as error:
        content = validation_error_response(error)
    except Exception as error:
        content = tool_error_response(error)
    return ToolMessage(
        content=content,
        tool_call_id=request.tool_call["id"],
        name=request.tool_call["name"],
        status="error",
    )


@tool
def report_feedback(
    agent: Literal["parser"],
    category: Annotated[str, Field(min_length=1, description="Короткий стабильный код проблемы, например ambiguous_semantics.")],
    summary: Annotated[str, Field(min_length=1, description="Конкретная проблема, ограничение или неопределённость без внутреннего reasoning.")],
    family_id: Annotated[str | None, Field(description="Связанная Family; null, если она ещё не создана или неизвестна.")] = None,
    parser_revision: Annotated[int | None, Field(ge=1, description="Связанная parser revision.")] = None,
    field: Annotated[str | None, Field(description="Точное имя поля, если проблема относится к одному полю.")] = None,
    evidence: Annotated[list[str], Field(description="RAW-строки и наблюдения, подтверждающие проблему; пустой список, если их нет.")] = [],
    details: Annotated[dict[str, Any] | None, Field(description="Наблюдаемые значения, альтернативы и другие структурированные детали.")] = None,
    blocking: Annotated[bool, Field(description="True, если результат нельзя безопасно применить до разрешения проблемы.")] = False,
    needed: Annotated[str | None, Field(description="Какие данные, конфигурация или действие нужны для разрешения.")] = None,
) -> dict:
    """Сохраняет сообщение модели о проблеме или ограничении; не заменяет исправление результата и проверки."""
    return storage.report_feedback(
        source="model",
        agent=agent,
        category=category,
        summary=summary,
        family_id=family_id,
        parser_revision=parser_revision,
        field=field,
        evidence=evidence,
        details=details,
        blocking=blocking,
        needed=needed,
    )


@tool
def list_open_feedback(
    family_id: Annotated[str | None, Field(description="Ограничить список конкретной Family; null — все Families.")] = None,
    limit: Annotated[int, Field(ge=1, le=200, description="Максимальное число последних записей.")] = 50,
) -> dict:
    """Возвращает открытые проблемы и ограничения, чтобы агент мог учесть их и не создавать дубли."""
    return storage.list_feedback(status="open", family_id=family_id, limit=limit)


@tool
def get_feedback(
    feedback_id: Annotated[int, Field(ge=1, description="Точный идентификатор записи feedback.")],
) -> dict:
    """Возвращает одну запись feedback со статусом, evidence и разрешением."""
    return storage.get_feedback(feedback_id)


@tool
def resolve_feedback(
    feedback_id: Annotated[int, Field(ge=1, description="Точный идентификатор устранённой или принятой проблемы.")],
    resolution: Annotated[str, Field(min_length=1, description="Фактическое исправление и проверка либо основание accepted_uncertainty.")],
    status: Literal["resolved", "accepted_uncertainty"] = "resolved",
) -> dict:
    """Закрывает feedback после устранения проблемы или фиксирует обоснованную неопределённость."""
    return storage.resolve_feedback(feedback_id, resolution, status=status)


@tool
def current_time() -> str:
    """Возвращает текущие локальные дату и время в ISO 8601; входных параметров нет."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


@tool
def duckduckgo_search(
    query: Annotated[str, Field(min_length=1, description="Конкретный поисковый запрос для разрешения неоднозначности.")],
) -> dict:
    """Ищет документацию в DuckDuckGo и возвращает до пяти результатов title/url/snippet."""
    try:
        with DDGS() as ddgs:
            results = ddgs.text(query, max_results=5)
    except Exception as error:
        return {
            "ok": False,
            "error": "search_failed",
            "message": f"{type(error).__name__}: {error}",
            "recovery": "Продолжите анализ по наблюдениям или повторите поиск с другим запросом.",
            "results": [],
        }
    return {
        "ok": True,
        "results": [
            {
                "title": str(result.get("title", "")),
                "url": str(result.get("href", "")),
                "snippet": str(result.get("body", "")),
            }
            for result in results
        ],
    }


@tool
def execute_grok(
    pattern: Annotated[str, Field(min_length=1, description="Имя конструкции или полное Grok-выражение для fullmatch.")],
    input: RawInput,
    patterns: PatternMap = {},
) -> dict:
    """Исполняет Grok на всём input, разрешая dependencies из сохранённого Registry и явных patterns."""
    return grok.execute_pattern(pattern, input, registry_pattern_definitions(patterns))


@tool
def execute_grok_parser(
    layers: LayersInput,
    patterns: PatternMap,
    raw: RawInput,
) -> dict:
    """Последовательно исполняет все слои Grok-парсера и возвращает captures, trace и failed_layer."""
    return grok.execute_parser(layers, registry_pattern_definitions(patterns), raw)


@tool
def execute_parser_revision(
    family_id: Annotated[str, Field(min_length=1, description="Точный идентификатор сохранённой Family.")],
    revision: Annotated[int, Field(ge=1, description="Номер сохранённой parser revision.")],
    raw: RawInput,
) -> dict:
    """Исполняет сохранённый parser по ID и проверяет schema/constraints/quality без повторной передачи patterns/layers."""
    saved = storage.get_family(family_id, revision)
    if not saved["ok"]:
        return saved
    evaluation = registry_quality.evaluate_family(saved["family"], [Observation(raw=raw)])
    return {"family_id": family_id, "revision": revision, **evaluation}


@tool
def validate_grok_result(
    parser_result: ParserResult,
    record_schema: RecordSchemaInput,
    constraints: ConstraintsInput = [],
) -> dict:
    """Проверяет residual, required, типы, диапазоны и межполевые ограничения; возвращает issues."""
    return grok.validate_result(parser_result, record_schema, constraints)


def resolve_baseline(baseline: ParserBaseline | None) -> ParserBaseline | None:
    if baseline is None or baseline.family_id is None:
        return baseline
    saved = storage.get_family(baseline.family_id, baseline.revision)
    if not saved["ok"]:
        raise ValueError(f"baseline_not_found:{baseline.family_id}@{baseline.revision}")
    family = saved["family"]
    observations = baseline.observations or [Observation(raw=raw) for raw in family["evidence"]]
    return ParserBaseline.model_validate({
        "family_id": family["family_id"],
        "revision": family["revision"],
        "kind": "pipeline" if family["stages"] else "grok",
        "layers": family["layers"],
        "patterns": {
            pattern["name"]: pattern["definition"]
            for pattern in family["patterns"]
        },
        "stages": family["stages"],
        "record_schema": family["record_schema"],
        "observations": [observation.model_dump(mode="json") for observation in observations],
        "constraints": family["constraints"],
    })


@tool
def evaluate_candidate(
    layers: LayersInput,
    patterns: PatternMap,
    record_schema: RecordSchemaInput,
    observations: Annotated[
        list[Observation],
        Field(min_length=1, description="Непустой список строк для независимой проверки кандидата."),
    ],
    baseline: Annotated[
        ParserBaseline | None,
        Field(description="Прежний парсер и его наблюдения; null, если независимый baseline не требуется."),
    ] = None,
    constraints: ConstraintsInput = [],
) -> dict:
    """Независимо проверяет candidate и baseline; saved baseline загружается с собственной schema."""
    baseline = resolve_baseline(baseline)
    return grok.evaluate_candidate(
        layers,
        registry_pattern_definitions(patterns),
        record_schema,
        observations,
        baseline,
        constraints,
    )


@tool
def probe_format(raw: RawInput) -> dict:
    """Детерминированно проверяет поддерживаемые форматы и возвращает кандидатов с доказательствами, без LLM-детекта."""
    return pipeline.probe_format(raw)


@tool
def try_parse(
    codec: Annotated[str, Field(description="grok — модельный конверт; cef/csv/kv — детерминированные payload-кодеки.")],
    raw: RawInput,
    params: Annotated[dict, Field(description="Для grok — {pattern, patterns}; для cef — {}; для csv/kv — разделители и правила подписей из probe.")] = {},
) -> dict:
    """Пробует кодек на полном входе и возвращает ok/fields/residual/error, не изменяя RAW.

    CSV: delimiter, quotechar, escapechar, doublequote, skipinitialspace, strict,
    label_separator, positional_prefix/names, field_names, strip_keys/values,
    allow_positionals, allow_empty_keys/fields, expected_columns, duplicate_policy.
    KV: pair_separator, key_value_separator, quoting как у CSV, positional_prefix/names,
    strip_keys/values, allow_positionals, allow_empty_keys/values, expected_pairs,
    duplicate_policy=error|first|last. Ошибки параметров возвращаются с recovery.
    """
    return pipeline.try_parse(codec, raw, params)


@tool
def execute_pipeline_parser(stages: StagesInput, raw: RawInput) -> dict:
    """Исполняет pipeline по явным source-связям и возвращает captures, trace и failed_layer."""
    return pipeline.execute_pipeline(stages, raw)


@tool
def validate_pipeline_result(
    parser_result: ParserResult,
    record_schema: RecordSchemaInput,
    constraints: ConstraintsInput = [],
) -> dict:
    """Проверяет pipeline residual, required, типы, диапазоны и межполевые ограничения; возвращает issues."""
    return grok.validate_result(parser_result, record_schema, constraints)


@tool
def evaluate_pipeline_candidate(
    stages: StagesInput,
    record_schema: RecordSchemaInput,
    observations: Annotated[
        list[Observation],
        Field(min_length=1, description="Непустой список RAW-строк для независимой проверки pipeline."),
    ],
    baseline: Annotated[
        ParserBaseline | None,
        Field(description="Прежний pipeline kind=pipeline и его observations; null для новой Family."),
    ] = None,
    constraints: ConstraintsInput = [],
) -> dict:
    """Независимо проверяет candidate и baseline pipeline; saved baseline имеет собственную schema."""
    baseline = resolve_baseline(baseline)
    return pipeline.evaluate_candidate(stages, record_schema, observations, baseline, constraints)


@tool
def save_pipeline_family(
    family_id: Annotated[str, Field(min_length=1, description="Стабильный идентификатор грамматики pipeline.")],
    revision: Annotated[int, Field(ge=1, description="Положительный номер новой ревизии.")],
    stages: StagesInput,
    record_schema: RecordSchemaInput,
    evidence: Annotated[
        list[str],
        Field(min_length=1, description="Непустой список RAW, каждая строка обязана успешно пройти pipeline."),
    ],
    family_description: FamilyDescription,
    parser_description: ParserDescription,
    constraints: ConstraintsInput = [],
    baseline: ParserBaseline | None = None,
) -> dict:
    """Проверяет evidence, baseline и cross-family границы перед сохранением pipeline."""
    baseline = resolve_baseline(baseline)
    observations = [Observation(raw=raw) for raw in evidence]
    evaluation = pipeline.evaluate_candidate(stages, record_schema, observations, baseline, constraints)
    if not evaluation["ok"]:
        return {
            "ok": False,
            "error": "pipeline_evidence_validation_failed",
            "message": "Family не сохранена: pipeline обязан успешно разобрать каждую evidence-строку.",
            "recovery": "Исправьте stages/record_schema/constraints или удалите нерелевантную evidence, затем повторите проверку.",
            "details": evaluation,
        }
    candidate = {
        "family_id": family_id,
        "target": "research",
        "patterns": [],
        "layers": [],
        "stages": [stage.model_dump(mode="json") for stage in stages],
        "record_schema": [field.model_dump(mode="json") for field in record_schema],
        "constraints": [constraint.model_dump(mode="json") for constraint in constraints],
    }
    quality = registry_quality.evaluate_family(candidate, observations)
    if not quality["ok"]:
        return {
            "ok": False,
            "error": "structured_terminal_bypass",
            "message": "Family не сохранена: structured terminal values скрыты в generic string captures.",
            "recovery": "Добавьте отдельный слой и явный тип/поле для structured value вместо opaque message.",
            "details": quality,
        }
    overlaps = registry_quality.cross_family_issues(candidate, evidence)
    if overlaps:
        return {
            "ok": False,
            "error": "cross_family_overlap",
            "message": "Family не сохранена: pipeline пересекается с другими parser Families.",
            "recovery": "Добавьте dispatch constraints или используйте/расширьте существующую Family вместо пересекающегося candidate.",
            "details": {"overlaps": overlaps},
        }
    saved = storage.save_family(
        family_id,
        revision,
        [],
        [],
        [field.model_dump(mode="json") for field in record_schema],
        evidence,
        family_description.model_dump(mode="json"),
        parser_description.model_dump(mode="json"),
        [constraint.model_dump(mode="json") for constraint in constraints],
        [stage.model_dump(mode="json") for stage in stages],
    )
    if saved["ok"]:
        semantic.index_family(family_id, revision)
    return saved


@tool
def save_grok_pattern(
    name: PatternName,
    definition: PatternDefinition,
    description: Annotated[str, Field(min_length=1, description="Назначение и границы применения конструкции.")],
    positive_examples: Annotated[
        list[str],
        Field(min_length=1, description="Непустой список полных входов, которые конструкция обязана принять."),
    ],
    negative_examples: Annotated[
        list[str],
        Field(min_length=1, description="Непустой список полных входов, которые конструкция обязана отклонить."),
    ],
) -> dict:
    """Сохраняет Grok-конструкцию и её embedding для семантического поиска через настроенного провайдера."""
    saved = storage.save_grok(name, definition, description, positive_examples, negative_examples)
    if saved["ok"]:
        semantic.index_grok(name)
    return saved


@tool
def get_grok_pattern(name: PatternName) -> dict:
    """Возвращает одну сохранённую Grok-конструкцию по точному имени или ошибку not_found."""
    return storage.get_grok(name)


@tool
def search_grok_patterns(
    query: Annotated[str, Field(min_length=1, description="Подстрока для поиска по имени, определению и описанию.")],
    include_neighborhood: Annotated[bool, Field(description="Добавить parents/children/siblings/bundles из DAG.")] = True,
) -> dict:
    """Ищет Grok и возвращает совпадения вместе с компактной DAG-окрестностью."""
    return attach_grok_neighborhood(storage.search_grok(query)) if include_neighborhood else storage.search_grok(query)


@tool
def semantic_search_grok_patterns(
    query: Annotated[str, Field(min_length=1, description="Назначение нужного атома, ожидаемые значения и границы; не обязательно точное имя.")],
    include_neighborhood: Annotated[bool, Field(description="Добавить parents/children/siblings/bundles из DAG.")] = True,
) -> dict:
    """Возвращает до пяти лучших Grok-кандидатов с DAG-окрестностью и total_candidates; для точного имени используй get_grok_pattern."""
    result = semantic.search_grok_semantic(query)
    return attach_grok_neighborhood(result) if include_neighborhood else result


@tool
def semantic_search_parser_families(
    query: Annotated[str, Field(min_length=1, description="Смысл события, конверт, payload и наблюдённые идентификаторы искомой Family.")],
    include_neighborhood: Annotated[bool, Field(description="Добавить bundle path и parents/children/siblings leaf.")] = True,
) -> dict:
    """Возвращает до трёх лучших Families с neighborhood и total_candidates; исполняй кандидата через execute_parser_revision."""
    result = semantic.search_families_semantic(query)
    return attach_parser_neighborhood(result, "families") if include_neighborhood else result


@tool
def semantic_search_parsers(
    query: Annotated[str, Field(min_length=1, description="Входные данные, слои, выходные поля и особенности нужной parser revision.")],
    include_neighborhood: Annotated[bool, Field(description="Добавить bundle path и parents/children/siblings leaf.")] = True,
) -> dict:
    """Возвращает до трёх parser revisions с neighborhood и total_candidates; исполняй кандидата через execute_parser_revision."""
    result = semantic.search_parsers_semantic(query)
    return attach_parser_neighborhood(result, "parsers") if include_neighborhood else result


@tool
def get_parser_neighborhood(
    family_id: Annotated[str, Field(min_length=1)],
    revision: Annotated[int, Field(ge=1)],
    depth: Annotated[int, Field(ge=1, le=3)] = 1,
) -> dict:
    """Возвращает bundle path, parents, descendants, siblings, variants и related bundles Family."""
    import dag_adapter

    return dag_adapter.parser_neighborhood(family_id, revision, depth=depth)


@tool
def get_grok_neighborhood(
    name: PatternName,
    revision_id: Annotated[str | None, Field(description="Точная Grok revision; null — все версии с этим именем.")] = None,
    depth: Annotated[int, Field(ge=1, le=3)] = 1,
) -> dict:
    """Возвращает parents, descendants, siblings, variants и bundles для GrokRevision."""
    import dag_adapter

    return dag_adapter.grok_neighborhood(name, revision_id=revision_id, depth=depth)


@tool
def diagnose_grok(
    name: PatternName,
    input: RawInput,
    revision_id: Annotated[str | None, Field(description="Точная GrokRevision; null — все версии с этим именем.")] = None,
) -> dict:
    """Диагностирует pinned GrokRevision на input и возвращает dependency failures с residual."""
    import dag_adapter

    return dag_adapter.diagnose_grok_revision(name, input, revision_id=revision_id)


@tool
def diagnose_parser(
    raw: RawInput,
    family_id: Annotated[str | None, Field(description="Ограничить диагностику одной Family; null — все published bundles.")] = None,
    revision: Annotated[int | None, Field(ge=1, description="Конкретная revision; null — последняя или все bundles.")] = None,
) -> dict:
    """Показывает deepest failed node, input, parent captures, sibling attempts и matched prefix/residual."""
    import dag_adapter

    return dag_adapter.diagnose(raw, family_id=family_id, revision=revision)


@tool
def save_parser_family(
    family_id: Annotated[str, Field(min_length=1, description="Стабильный идентификатор грамматики, например syslog_acl_verdict.")],
    revision: Annotated[int, Field(ge=1, description="Положительный номер новой ревизии.")],
    patterns: Annotated[
        list[GrokPattern],
        Field(description="Список объектов name/definition/description, а не объект ИМЯ → regex."),
    ],
    layers: LayersInput,
    record_schema: RecordSchemaInput,
    evidence: Annotated[
        list[str],
        Field(min_length=1, description="Непустой список исходных RAW-строк, подтверждающих эту ревизию."),
    ],
    family_description: Annotated[
        FamilyDescription,
        Field(description="Развёрнутое описание стабильной Family и её положительных/отрицательных границ."),
    ],
    parser_description: Annotated[
        ParserDescription,
        Field(description="Развёрнутое описание конкретной parser revision, регрессии и ограничений."),
    ],
    constraints: ConstraintsInput = [],
    baseline: ParserBaseline | None = None,
) -> dict:
    """Проверяет examples, evidence, baseline и cross-family границы перед сохранением Grok."""
    pattern_issues = grok.validate_patterns(patterns)
    if pattern_issues:
        return {
            "ok": False,
            "error": "grok_pattern_validation_failed",
            "message": "Family не сохранена: исправьте зависимости и исполняемые примеры.",
            "issues": pattern_issues,
        }
    for pattern in patterns:
        existing = storage.get_grok(pattern.name)
        if not existing["ok"]:
            continue
        stored = existing["pattern"]
        if stored["definition"] != pattern.definition:
            return {
                "ok": False,
                "error": "grok_registry_conflict",
                "message": "Определение Family расходится с глобальным Grok. Используйте сохранённое определение или новое имя.",
                "pattern": pattern.name,
                "stored_definition": stored["definition"],
                "received_definition": pattern.definition,
            }
    baseline = resolve_baseline(baseline)
    observations = [Observation(raw=raw) for raw in evidence]
    evaluation = grok.evaluate_candidate(
        layers,
        {pattern.name: pattern.definition for pattern in patterns},
        record_schema,
        observations,
        baseline,
        constraints,
    )
    if not evaluation["ok"]:
        return {
            "ok": False,
            "error": "grok_evidence_validation_failed",
            "message": "Family не сохранена: Grok candidate или baseline не прошёл evidence.",
            "recovery": "Исправьте captures/layers/record_schema/constraints, повторите evaluate_candidate и только затем сохраните.",
            "details": evaluation,
        }
    candidate = {
        "family_id": family_id,
        "target": "research",
        "patterns": [pattern.model_dump(mode="json") for pattern in patterns],
        "layers": [layer.model_dump(mode="json") for layer in layers],
        "stages": [],
        "record_schema": [field.model_dump(mode="json") for field in record_schema],
        "constraints": [constraint.model_dump(mode="json") for constraint in constraints],
    }
    quality = registry_quality.evaluate_family(candidate, observations)
    if not quality["ok"]:
        return {
            "ok": False,
            "error": "structured_terminal_bypass",
            "message": "Family не сохранена: structured terminal values скрыты в generic string captures.",
            "recovery": "Добавьте отдельный слой и явный тип/поле для structured value вместо opaque message.",
            "details": quality,
        }
    overlaps = registry_quality.cross_family_issues(candidate, evidence)
    if overlaps:
        return {
            "ok": False,
            "error": "cross_family_overlap",
            "message": "Family не сохранена: Grok candidate пересекается с другими parser Families.",
            "recovery": "Добавьте dispatch constraints или используйте/расширьте существующую Family вместо пересекающегося candidate.",
            "details": {"overlaps": overlaps},
        }
    for pattern in patterns:
        saved_pattern = storage.save_grok(
            pattern.name,
            pattern.definition,
            pattern.description,
            pattern.positive_examples,
            pattern.negative_examples,
        )
        if not saved_pattern["ok"]:
            return saved_pattern
    saved = storage.save_family(
        family_id,
        revision,
        [pattern.model_dump(mode="json") for pattern in patterns],
        [layer.model_dump(mode="json") for layer in layers],
        [field.model_dump(mode="json") for field in record_schema],
        evidence,
        family_description.model_dump(mode="json"),
        parser_description.model_dump(mode="json"),
        [constraint.model_dump(mode="json") for constraint in constraints],
    )
    if saved["ok"]:
        semantic.index_family(family_id, revision)
    return saved


@tool
def get_parser_research(
    family_id: Annotated[str, Field(min_length=1, description="Точная parser Family.")],
    revision: Annotated[int, Field(ge=1, description="Точная parser revision.")],
) -> dict:
    """Возвращает исходный полный Response парсинг-агента: essence, structure, strategy, features, pitfalls и parser."""
    return storage.get_parser_research(family_id, revision)


@tool
def list_parser_families() -> dict:
    """Перечисляет последние ревизии всех Family с family_id/revision/evidence; входных параметров нет."""
    return storage.list_families()


@tool
def get_parser_family(
    family_id: Annotated[str, Field(min_length=1, description="Точный идентификатор сохранённой Family.")],
    revision: Annotated[
        int | None,
        Field(ge=1, description="Номер ревизии; null или отсутствие параметра — последняя ревизия."),
    ] = None,
) -> dict:
    """Возвращает выбранную или последнюю ревизию Family со всеми данными и описаниями."""
    return storage.get_family(family_id, revision)


TOOLS = [
    current_time,
    report_feedback,
    list_open_feedback,
    get_feedback,
    resolve_feedback,
    duckduckgo_search,
    execute_grok,
    execute_grok_parser,
    execute_parser_revision,
    validate_grok_result,
    evaluate_candidate,
    probe_format,
    try_parse,
    execute_pipeline_parser,
    validate_pipeline_result,
    evaluate_pipeline_candidate,
    save_pipeline_family,
    save_grok_pattern,
    get_grok_pattern,
    search_grok_patterns,
    semantic_search_grok_patterns,
    semantic_search_parser_families,
    semantic_search_parsers,
    get_parser_neighborhood,
    get_grok_neighborhood,
    diagnose_grok,
    diagnose_parser,
    save_parser_family,
    list_parser_families,
    get_parser_family,
]
