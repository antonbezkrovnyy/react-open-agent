from contextlib import contextmanager
from contextvars import ContextVar
import functools
import hashlib
import json
import re
from typing import Annotated, get_args, get_origin, Literal

from langchain_core.tools import StructuredTool
from pydantic import Field, ValidationError

from parser_agent.domain import (
    ERROR_CATALOG,
    CaseForm,
    ParserResponse,
    RegistrySnapshot,
    ResearchReport,
    explain_error,
)
from parser_agent.services.mp import cases as mp_cases, runtime as mp_runtime
from parser_agent.services.runtime import runtime
from parser_agent.engine import (
    authoring_issues,
    build_snapshot,
    dispatch,
    execute_component,
    execute_observation,
    execute_parser,
    unreachable_components,
    validate_components,
    validate_snapshot,
)
from parser_agent.domain.models import Atom, Composite, FieldSpec, MpParserResponse, PARSER_OBSERVATION_FIELDS, ParserDefinition
from parser_agent.domain.models import Literal as LiteralComponent
from parser_agent.domain.models.tool_results import ToolResult
from parser_agent.services.semantic import embedding_client, model_name, search as semantic_search
from parser_agent.services.websearch import searxng_search
from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk, get_reference_search, mp_profile_from_env

from .modes import TargetMode, case_argument_error, case_tool_schema, validate_target_mode
from .validation import check_response

# Код — не проза: сообщение ValueError движка попадает в `error` только если это
# код из каталога (с суффиксом динамических кодов), иначе остаётся invalid_draft.
ENGINE_CODE = re.compile(r"[a-z][a-z0-9_]*(?::[A-Za-z0-9_.:%=/-]+)?")
_OBSERVATION_CASE_ID: ContextVar[str | None] = ContextVar("parser_observation_case_id", default=None)


@contextmanager
def bind_observation_case(case_id: str):
    """Bind all case-aware tools to the single case owned by this observation."""
    token = _OBSERVATION_CASE_ID.set(case_id)
    try:
        yield
    finally:
        _OBSERVATION_CASE_ID.reset(token)


def _case_scope_error(case_id: str | None) -> dict | None:
    bound = _OBSERVATION_CASE_ID.get()
    if bound is None or case_id == bound:
        return None
    return {
        "ok": False,
        "error": "case_scope_mismatch",
        "case_id": case_id,
        "expected_case_id": bound,
        "recovery": ERROR_CATALOG["case_scope_mismatch"].recovery,
    }


def engine_error_code(message: str) -> str | None:
    message = message.strip()
    if not ENGINE_CODE.fullmatch(message):
        return None
    if message in ERROR_CATALOG:
        return message
    spec = next(
        (item for item in ERROR_CATALOG.values()
         if item.dynamic and (message == item.code or message.startswith(f"{item.code}:"))),
        None,
    )
    return spec.code if spec is not None else None


def _json_container_kind(annotation) -> type | None:
    """Return the list/dict expected by an Optional or Annotated schema field."""
    origin = get_origin(annotation)
    if origin in (list, dict):
        return origin
    for argument in get_args(annotation):
        nested = _json_container_kind(argument)
        if nested is not None:
            return nested
    return None


def _decode_json_containers(tool, input):
    """Decode provider-double-encoded containers before strict schema validation."""
    fields = getattr(tool.args_schema, "model_fields", None)
    if not fields or not isinstance(input, dict):
        return input
    normalized = dict(input)
    for name, field in fields.items():
        value = normalized.get(name)
        expected = _json_container_kind(field.annotation)
        if expected is None or not isinstance(value, str):
            continue
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, expected):
            normalized[name] = decoded
    return normalized


class RegistryTool(StructuredTool):
    """Инструмент агента: мутируемость — поле инструмента, а не множество имён в цикле."""

    mutates: bool = False

    def invoke(self, input, config=None, **kwargs):
        """ValidationError не отдаём ToolNode: иначе он скроет typed recovery.

        ToolNode сам конвертирует схемные ошибки в ToolInvocationError до
        wrap_tool_call. Возвращённый ToolMessage проходит его нормализацию и
        доходит до модели как компактный invalid_tool_arguments.
        """
        try:
            return super().invoke(_decode_json_containers(self, input), config, **kwargs)
        except ValidationError as error:
            from langchain_core.messages import ToolMessage
            from .loop import validation_error_response

            return ToolMessage(
                content=validation_error_response(
                    error,
                    code="invalid_tool_arguments",
                    message="Исправь аргументы вызова по схеме; не меняй остальной ход исследования.",
                ),
                tool_call_id=input.get("id", "") if isinstance(input, dict) else "",
                name=self.name,
                status="error",
            )


def registry_tool(*, mutates: bool = False, return_direct: bool = False):
    """Тул агента: результат пропускается через ToolResult, мутируемость — метаданные.

    functools.wraps сохраняет сигнатуру и docstring для схемы аргументов LangChain;
    `mutates` читает guard цикла (`loop._guard_repeated_failure`).
    """

    def decorator(func):
        @functools.wraps(func)
        def typed_result(*args, **kwargs):
            return ToolResult.model_validate(func(*args, **kwargs)).model_dump(mode="json")

        return RegistryTool.from_function(typed_result, mutates=mutates, return_direct=return_direct)

    return decorator


@registry_tool()
def inspect(raw: str, component_name: str | None = None) -> dict:
    """Показывает компактный dispatch или полный component по его стабильному имени.

    Args:
        raw: RAW-строка для dispatch по active release.
        component_name: стабильное имя component; без него — обзор release.
    """
    snapshot = runtime.load_active()
    result = dispatch(snapshot, raw)
    response = {
        "ok": result["status"] == "covered",
        "release": snapshot.version,
        "status": result["status"],
        "parser_id": result.get("parser_id"),
        "captures": result.get("result", {}).get("captures", {}),
        "error": result.get("error"),
    }
    if component_name is not None:
        components = [
            *[("parser", item.parser_id, item) for item in snapshot.parsers],
            *[("literal", item.name, item) for item in snapshot.literals],
            *[("atom", item.name, item) for item in snapshot.atoms],
            *[("composite", item.name, item) for item in snapshot.composites],
        ]
        component = next((item for item in components if item[1] == component_name), None)
        if component is None:
            response["ok"] = False
            response["error"] = "component_not_found"
            response["component_name"] = component_name
            return response
        kind, _, item = component
        response["component_kind"] = kind
        response["component"] = item.model_dump(mode="json")
        return response
    response["parsers"] = [{
        "parser_id": parser.parser_id,
        "family": parser.family,
        "applicability": [condition.model_dump(mode="json") for condition in parser.applicability],
        "required_fields": parser.required_fields,
        "description": parser.description,
        "layers": [layer.model_dump(mode="json") for layer in parser.layers],
    } for parser in snapshot.parsers]
    response["literals"] = [{
        "name": item.name,
        "values": item.values,
        "description": item.description,
    } for item in snapshot.literals]
    response["atoms"] = [item.name for item in snapshot.atoms]
    response["atom_patterns"] = {item.name: item.pattern for item in snapshot.atoms}
    response["composites"] = [item.name for item in snapshot.composites]
    response["composite_patterns"] = {item.name: item.pattern for item in snapshot.composites}
    response["family_descriptions"] = snapshot.family_descriptions
    if result["status"] != "covered":
        response["semantic_search"] = semantic_search(snapshot, raw, limit=6, kinds={"parser"})
    if result["status"] == "ambiguous":
        response["matches"] = [item["parser_id"] for item in result.get("matches", [])]
    diagnosis = result.get("diagnosis")
    if result["status"] == "unknown" and diagnosis:
        response["diagnosis"] = {
            "parser_id": diagnosis["parser_id"],
            "failed_stage": diagnosis["failed_stage"],
            "failed_layer": diagnosis.get("failed_layer"),
            "error": diagnosis["error"],
            "captures": diagnosis["captures"],
            "residual": diagnosis["residual"],
            "failing_path": diagnosis.get("failing_path"),
            "trace": diagnosis.get("trace", []),
        }
        parser = next((item for item in snapshot.parsers if item.parser_id == diagnosis["parser_id"]), None)
        if parser is not None:
            response["diagnosis"]["parser"] = parser.model_dump(mode="json")
        if diagnosis.get("failing_path"):
            response["diagnosis"]["recovery"] = "Измени последний failing component или добавь нужную ветку, не повторяй неизменённый execute"
    return response


@registry_tool()
def web_search(query: str, limit: int = 5) -> dict:
    """Ищет документацию через SearXNG по обезличенным vendor/message/field identifiers, не по RAW.

    Args:
        query: короткие идентификаторы формата (message ID, product, field names);
            без RAW, IP, hostname, username и наблюдаемых значений.
        limit: число результатов, от 1 до 10.
    """
    return searxng_search(query, limit)


@registry_tool()
def execute(
    raw: str,
    parser_id: str | None = None,
    draft_id: str | None = None,
    component_name: str | None = None,
) -> dict:
    """Исполняет literal/atom/composite или parser из active release/draft.

    Выбор: component_name — component (приоритет над parser_id), иначе parser_id —
    parser, иначе observation-разбор. draft_id выбирает источник снапшота и
    совместим с component_name и parser_id.

    Args:
        raw: строка для разбора.
        parser_id: стабильный id parser из выбранного release/draft.
        draft_id: черновик вместо active release.
        component_name: стабильное имя literal/atom/composite.
    """
    if draft_id is not None:
        draft = runtime.get_draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        snapshot = draft["snapshot"]
    else:
        snapshot = runtime.load_active()
    if component_name is not None:
        return execute_component(snapshot, component_name, raw)
    if parser_id is None:
        return execute_observation(snapshot, raw)
    parser = next((item for item in snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
    return {**execute_parser(snapshot, parser, raw)}


def _draft_base(draft_id: str | None, case_id: str | None):
    """Разрешает case-owned draft; запись выполняется только после успешной сборки."""
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return None, None, scope_error
    case = None
    if case_id is not None:
        case = runtime.get_case(case_id)
        if case is None:
            return None, None, {"ok": False, "error": "case_not_found", "case_id": case_id}
        if draft_id is None:
            draft_id = case["form"].get("draft_id")
    draft = None
    if draft_id is not None:
        draft = runtime.get_draft(draft_id)
        if draft is None:
            return None, None, {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        if draft["status"] == "published":
            return None, None, {"ok": False, "error": "published_draft_is_immutable", "draft_id": draft_id}
        return draft["snapshot"], draft, None
    return runtime.load_active(), None, None


def _build_candidate(base, atoms, composites, parsers, family_descriptions, literals):
    try:
        snapshot = build_snapshot(
            base,
            atoms=atoms,
            composites=composites,
            parsers=parsers,
            family_descriptions=family_descriptions,
            literals=literals,
        )
    except ValueError as error:
        code = engine_error_code(str(error)) or "invalid_draft"
        return None, {"ok": False, "error": code, "message": str(error)}
    issues = authoring_issues(snapshot)
    if issues:
        first = issues[0]
        return None, {
            "ok": False,
            "error": first["error"].split(":", 1)[0],
            "message": first["error"],
            "recovery": first["recovery"],
            "details": first,
            "issues": issues,
        }
    return snapshot, None


def _clip(value, limit: int = 500):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "…"
    return value


def _validation_for_model(report: dict, detail: str) -> dict:
    """Summary по умолчанию; полный execution trace доступен явным detail=full."""
    if detail == "full" or not report.get("issues"):
        return report
    issues = []
    for original in report["issues"][:10]:
        issue = {}
        for key, value in original.items():
            if key == "trace":
                continue
            if key == "failing_path" and isinstance(value, list):
                issue[key] = value[-12:]
                issue["failing_path_truncated"] = max(0, len(value) - 12)
            else:
                issue[key] = _clip(value)
        trace = original.get("trace") or []
        if trace:
            last = trace[-1]
            issue["failure"] = {
                key: _clip(last.get(key)) for key in ("path", "offset", "name", "failed_input") if key in last
            }
            issue["trace_entries"] = len(trace)
            issue["trace_truncated"] = True
        issues.append(issue)
    return {
        **report,
        "issues": issues,
        "issues_total": len(report["issues"]),
        "issues_truncated": max(0, len(report["issues"]) - len(issues)),
        "detail": "summary",
        "full_detail": "Повтори с detail='full' для полного execution trace",
    }


def _with_workspace(result: dict, case_id: str | None) -> dict:
    if case_id is not None and result.get("ok"):
        status = runtime.case_status(case_id)
        if status.get("ok"):
            result["workspace"] = status["workspace"]
    return result


def _attach_result(result: dict, attached: dict) -> dict:
    if not attached.get("ok"):
        return {**result, **attached, "case_attached": False}
    result["case_attached"] = True
    return result


@registry_tool(mutates=True)
def save_draft(
    atoms: list[Atom] | None = None,
    composites: list[Composite] | None = None,
    parsers: list[ParserDefinition] | None = None,
    draft_id: str | None = None,
    family_descriptions: dict[str, str] | None = None,
    literals: list[LiteralComponent] | None = None,
    case_id: str | None = None,
) -> dict:
    """Меняет только переданные кирпичики и пересобирает зависимости в новый draft.

    draft_id — content-hash: повторный save_draft с тем же содержимым возвращает
    тот же draft. Если передан только case_id, продолжается его последний рабочий
    draft (либо создаётся от active release) и привязка обновляется автоматически.
    В EvidenceCase достаточно raw с пустым expected — движок допишет захваты
    прогоном. Evidence на той же RAW и negative_evidence заменяют старые assertions;
    негативы передавай полным желаемым набором. Одним вызовом меняй минимальную
    связку (кирпичи либо один parser), parser — отдельным вызовом после его кирпичей.
    Аргументы list[...] — JSON arrays объектов, не stringified JSON; после schema error
    измени указанное поле, а не повторяй тот же вызов.

    Args:
        atoms: атомы для добавления/замены.
        composites: композиты для добавления/замены.
        parsers: парсеры для добавления/замены.
        draft_id: явное продолжение; иначе используется последний draft case.
        family_descriptions: описания Family для semantic index.
        literals: литералы для добавления/замены.
        case_id: рабочая сессия; после успеха хранит актуальный draft.
    """
    base, draft, error = _draft_base(draft_id, case_id)
    if error is not None:
        return error
    assert base is not None
    snapshot, error = _build_candidate(
        base, atoms or [], composites or [], parsers or [], family_descriptions, literals or [],
    )
    if error is not None:
        return error
    assert snapshot is not None
    saved = runtime.save_draft(
        snapshot,
        base_release=draft["base_release"] if draft is not None else None,
    )
    if case_id is not None and saved.get("ok"):
        attached = runtime.attach_case_draft(
            case_id,
            saved["draft_id"],
            expected_draft_id=draft["draft_id"] if draft is not None else None,
            check_draft_unchanged=True,
        )
        saved = _attach_result(saved, attached)
    return _with_workspace(saved, case_id)


@registry_tool()
def preview_draft(
    atoms: list[Atom] | None = None,
    composites: list[Composite] | None = None,
    parsers: list[ParserDefinition] | None = None,
    draft_id: str | None = None,
    family_descriptions: dict[str, str] | None = None,
    literals: list[LiteralComponent] | None = None,
    case_id: str | None = None,
    scope: Literal["components", "release"] = "components",
) -> dict:
    """Dry-run тех же изменений, что save_draft, без создания записи и привязки case."""
    base, _, error = _draft_base(draft_id, case_id)
    if error is not None:
        return error
    assert base is not None
    snapshot, error = _build_candidate(
        base, atoms or [], composites or [], parsers or [], family_descriptions, literals or [],
    )
    if error is not None:
        return error
    assert snapshot is not None
    report = validate_components(snapshot) if scope == "components" else validate_snapshot(snapshot)
    return {
        **_validation_for_model(report, "summary"),
        "dry_run": True,
        "snapshot": {
            "literals": len(snapshot.literals),
            "atoms": len(snapshot.atoms),
            "composites": len(snapshot.composites),
            "parsers": len(snapshot.parsers),
        },
    }


@registry_tool(mutates=True)
def remove_components(
    draft_id: str | None = None,
    case_id: str | None = None,
    literals: list[str] | None = None,
    atoms: list[str] | None = None,
    composites: list[str] | None = None,
    prune_unused: bool = False,
) -> dict:
    """Удаляет только новые для base release компоненты, не трогая опубликованные знания.

    prune_unused дополнительно удаляет все недостижимые новые компоненты. Ссылки
    проверяются повторной сборкой: удаление используемого компонента отклоняется.
    """
    base, draft, error = _draft_base(draft_id, case_id)
    if error is not None:
        return error
    assert base is not None
    requested = {
        "literal": set(literals or []),
        "atom": set(atoms or []),
        "composite": set(composites or []),
    }
    base_release = draft["base_release"] if draft is not None else runtime.load_active().version
    released = runtime.load_release(base_release)
    if released is None:
        if base_release != 0:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        released = RegistrySnapshot()
    protected = {
        "literal": {item.name for item in released.literals},
        "atom": {item.name for item in released.atoms},
        "composite": {item.name for item in released.composites},
    }
    if prune_unused:
        for issue in unreachable_components(base):
            kind = issue["component_kind"]
            if issue["name"] not in protected[kind]:
                requested[kind].add(issue["name"])
    names = [(kind, name) for kind, values in requested.items() for name in sorted(values)]
    if not names:
        return {"ok": False, "error": "remove_candidates_required", "recovery": ERROR_CATALOG["remove_candidates_required"].recovery}
    for kind, name in names:
        if name in protected[kind]:
            return {
                "ok": False,
                "error": f"published_component_removal_forbidden:{kind}:{name}",
                "component_kind": kind,
                "name": name,
                "recovery": ERROR_CATALOG["published_component_removal_forbidden"].recovery,
            }
    existing = {
        "literal": {item.name for item in base.literals},
        "atom": {item.name for item in base.atoms},
        "composite": {item.name for item in base.composites},
    }
    for kind, name in names:
        if name not in existing[kind]:
            return {"ok": False, "error": "component_not_found", "component_kind": kind, "name": name}
    removed = {(kind, name) for kind, name in names}
    snapshot = base.model_copy(update={
        "literals": [item for item in base.literals if ("literal", item.name) not in removed],
        "atoms": [item for item in base.atoms if ("atom", item.name) not in removed],
        "composites": [item for item in base.composites if ("composite", item.name) not in removed],
    })
    for parser in snapshot.parsers:
        for layer in parser.layers:
            if layer.kind == "pattern" and ("composite", layer.composite) in removed:
                return {
                    "ok": False,
                    "error": f"component_in_use:{layer.composite}",
                    "parser_id": parser.parser_id,
                    "layer": layer.id,
                    "recovery": ERROR_CATALOG["component_in_use"].recovery,
                }
    snapshot, error = _build_candidate(snapshot, [], [], [], None, [])
    if error is not None:
        if error["error"] == "unknown_dependency":
            error["error"] = "component_in_use"
            error["recovery"] = ERROR_CATALOG["component_in_use"].recovery
        return error
    assert snapshot is not None
    saved = runtime.save_draft(
        snapshot,
        base_release=draft["base_release"] if draft is not None else None,
    )
    saved["removed"] = [{"component_kind": kind, "name": name} for kind, name in names]
    if case_id is not None and saved.get("ok"):
        attached = runtime.attach_case_draft(
            case_id,
            saved["draft_id"],
            expected_draft_id=draft["draft_id"] if draft is not None else None,
            check_draft_unchanged=True,
        )
        saved = _attach_result(saved, attached)
    return _with_workspace(saved, case_id)


@registry_tool()
def validate_draft(
    draft_id: str | None = None,
    scope: Literal["components", "release"] = "release",
    case_id: str | None = None,
    detail: Literal["summary", "full"] = "summary",
) -> dict:
    """Проверяет draft; summary ограничивает trace, full возвращает его целиком.

    Args:
        draft_id: явный черновик; иначе последний рабочий draft case.
        scope: components — только кирпичики; release — весь реестр с evidence.
        case_id: рабочая сессия с актуальным draft.
        detail: summary — первые 10 ошибок и последний failure; full — весь отчёт.
    """
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return scope_error
    if draft_id is None and case_id is not None:
        case = runtime.get_case(case_id)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        draft_id = case["form"].get("draft_id")
    if draft_id is None:
        return {"ok": False, "error": "draft_id_required", "recovery": ERROR_CATALOG["draft_id_required"].recovery}
    draft = runtime.get_draft(draft_id)
    if draft is None:
        return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
    report = validate_components(draft["snapshot"]) if scope == "components" else validate_snapshot(draft["snapshot"])
    return {**_validation_for_model(report, detail), "draft_id": draft_id}


@registry_tool(mutates=True)
def publish_draft(draft_id: str | None = None, case_id: str | None = None) -> dict:
    """Публикует проверенный Registry и фиксирует published draft/release в case."""
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return scope_error
    if draft_id is None and case_id is not None:
        case = runtime.get_case(case_id)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        draft_id = case["form"].get("draft_id")
    if draft_id is None:
        return {"ok": False, "error": "draft_id_required", "recovery": ERROR_CATALOG["draft_id_required"].recovery}
    published = runtime.publish_draft(draft_id)
    if case_id is not None and published.get("ok"):
        case = runtime.get_case(case_id)
        expected = case["form"].get("draft_id") if case is not None else None
        attached = runtime.attach_case_publication(
            case_id,
            draft_id,
            published["version"],
            expected_draft_id=expected,
            check_draft_unchanged=True,
        )
        published = _attach_result(published, attached)
    return _with_workspace(published, case_id)


@registry_tool()
def feedback(
    action: Literal["report", "list", "resolve"],
    category: str = "",
    summary: str = "",
    evidence: list[str] | None = None,
    blocking: bool = False,
    feedback_id: int | None = None,
    resolution: str = "",
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    """Сообщает об ограничении, показывает открытые записи или закрывает устранённую проблему.

    Args:
        action: report — сообщить; list — открытые записи; resolve — закрыть.
        category: стабильная категория проблемы (для report).
        summary: что происходит (для report).
        evidence: строки-доказательства, например RAW (для report).
        blocking: блокирует ли это наблюдение (для report).
        feedback_id: закрываемая запись (для resolve).
        resolution: чем закрыта проблема (для resolve).
        proposed_contract: минимальный следующий контракт (для report).
        details: структурированные обстоятельства (для report).
    """
    if action == "report":
        if not category.strip() or not summary.strip():
            return {"ok": False, "error": "category_and_summary_required"}
        return runtime.report_feedback(
            category,
            summary,
            evidence,
            blocking,
            agent="parser",
            proposed_contract=proposed_contract,
            details=details,
        )
    if action == "list":
        runtime.ensure_schema()
        return {"ok": True, "feedback": runtime.list_feedback("open", agent="parser", inbox=True)}
    if feedback_id is None or not resolution:
        return {"ok": False, "error": "feedback_id_and_resolution_required"}
    return runtime.resolve_feedback(feedback_id, resolution)


@registry_tool()
def explain(code: str) -> dict:
    """Объясняет код ошибки из результатов инструментов: смысл и минимальное следующее действие.

    Args:
        code: код из поля error ответа инструмента.
    """
    spec = explain_error(code)
    if spec is None:
        return {"ok": False, "error": "unknown_error_code", "code": code}
    return {"ok": True, "code": spec.code, "meaning": spec.meaning, "recovery": spec.recovery}


@registry_tool(mutates=True)
def set_case(
    case_id: str,
    log_description: str | None = None,
    reason: str | None = None,
    report: ResearchReport | None = None,
    report_record_schema: Annotated[list[FieldSpec] | None, Field(min_length=1)] = None,
    mp_formula: str | None = None,
) -> dict:
    """Заполняет слоты формы наблюдения; черновик привязывается save_draft(case_id=...).

    Args:
        case_id: форма наблюдения из начала задания.
        log_description: описание наблюдаемой RAW: формат и признаки без догадок.
        reason: обоснование вердикта.
        report: отчёт исследования; обязателен при extend/new_branch.
        report_record_schema: синхронизация output contract без переотправки всего
            отчёта — после research_schema_mismatch правь только схему, details ошибки
            называют расходящиеся поля.
        mp_formula: полный кандидат formula.xp для official rcc/normalizer-cli;
            сохраняется в case.
    """
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return scope_error
    filled = runtime.fill_case(
        case_id,
        log_description=log_description,
        reason=reason,
        report=report,
        report_record_schema=report_record_schema,
        mp_formula=mp_formula,
    )
    if not filled.get("ok"):
        return filled
    # Не эхо большого отчёта: возвращаем тот же готовый next_action, ради
    # которого раньше требовался отдельный model-round с case_status.
    return runtime.case_status(case_id)


@registry_tool()
def case_status(case_id: str) -> dict:
    """Показывает состояние формы наблюдения: что заполнено, чего не хватает, какое действие следующее.

    Args:
        case_id: форма наблюдения из начала задания.
    """
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return scope_error
    return runtime.case_status(case_id)


@registry_tool(mutates=True, return_direct=True)
def submit(case_id: str) -> dict:
    """Собирает и проверяет итоговый ParserResponse из формы; decision и parser_id выводит система.

    Args:
        case_id: заполненная форма наблюдения.
    """
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return scope_error
    case = runtime.get_case(case_id)
    if case is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    if case["status"] == "submitted":
        return {"ok": False, "error": "case_already_submitted", "case_id": case_id}
    status = runtime.case_status(case_id)
    if not status["ok"]:
        return status
    if status["outstanding"]:
        return {
            "ok": False,
            "error": "case_form_incomplete",
            "outstanding": status["outstanding"],
            "next_action": status["next_action"],
            "recovery": ERROR_CATALOG["case_form_incomplete"].recovery,
        }
    form = CaseForm.model_validate(case["form"])
    verdict = status["verdict_preview"]
    try:
        response = ParserResponse(
            decision=verdict["decision"],
            parser_id=verdict["parser_id"],
            log_description=form.log_description or "",
            reason=form.reason or "",
            research_report=form.report,
        )
    except ValidationError as error:
        return {"ok": False, "error": "invalid_response", "invalid_parameters": json.loads(error.json())}
    issue = check_response(response, case["raw"])
    if issue:
        return {"ok": False, "error": issue["error"], "message": issue["message"], "recovery": issue["recovery"], "details": issue["details"]}
    marked = runtime.mark_case_submitted(case_id, response)
    if not marked["ok"]:
        return marked
    return {
        "ok": True,
        "submitted": True,
        "case_id": case_id,
        "decision": response.decision,
        "parser_id": response.parser_id,
        "response": response.model_dump(mode="json"),
    }


@registry_tool()
def search_mp_siem_reference(query: str, limit: int = 8, snippet_chars: int = 500) -> dict:
    """Searches official MP docs: exact AND terms first, then a ranked OR fallback."""
    return get_reference_search(
        embedding_client=embedding_client(),
        embedding_model=model_name(),
    ).search(query, limit=limit, snippet_chars=snippet_chars)


@registry_tool()
def get_mp_siem_reference_page(page: str, offset: int = 0, limit_chars: int = 6000) -> dict:
    """Reads one official reference page with exact offsets and pagination metadata."""
    return get_reference_search().get_page(page, offset=offset, limit_chars=limit_chars)


@registry_tool()
def validate_mp_formula(formula: str, evidence: list[MpEvidenceCase]) -> dict:
    """Builds any XP formula with rcc and replays evidence through normalizer-cli.

    Environment supplies SDK paths owned by the controller. Prior positive evidence for the
    same parser is appended automatically, so a revision cannot drop existing coverage.
    The result separates graph compilation, per-case replay and external acceptance;
    no custom XP interpreter is used. On failure, read exact diagnostics instead of blind bisection.
    """
    case_id = _OBSERVATION_CASE_ID.get()
    if case_id:
        case = runtime.get_case(case_id)
        if case is not None:
            form = case["form"]
            parser_id = form.get("mp_parser_id")
            profile = form.get("mp_profile") or mp_profile_from_env()
            if parser_id:
                previous = mp_cases.evidence_for_parser(parser_id, profile, exclude_case_id=case_id)
                known_raws = {case.raw for case in evidence}
                evidence = [*evidence, *(item for item in previous if item.raw not in known_raws)]
    report = get_mp_siem_sdk().validate(formula, evidence, config_from_env())
    payload = report.model_dump(mode="json")
    if report.ok and report.graph_ok and report.replay_ok:
        violations = {
            case.case_id: sorted((case.actual_event or {}).keys())
            for case in report.cases
            if case.status == "normalized" and set((case.actual_event or {}).keys()) != PARSER_OBSERVATION_FIELDS
        }
        if violations:
            return {
                "ok": False,
                "error": "mp_parser_scope_violation",
                "message": "Parser replay must produce only msgid and time; all other assignments are forbidden.",
                "violations": violations,
                "validation": payload,
            }
    case_id = _OBSERVATION_CASE_ID.get()
    if case_id and report.ok and report.graph_ok and report.replay_ok:
        attached = runtime.fill_case(
            case_id,
            mp_formula=formula,
            mp_validated_formula_sha256=hashlib.sha256(formula.encode("utf-8")).hexdigest(),
            mp_negative_evidence=sorted({case.raw for case in evidence if case.expect == "rejected"}),
        )
        if not attached.get("ok"):
            return {**attached, "validation": payload}
        payload["case_attached"] = True
    return payload


@registry_tool()
def search_mp_formula_cases(parser_id: str = "", family: str = "", limit: int = 3) -> dict:
    """Find bounded same-profile submitted formula candidates before designing a new one."""
    return mp_cases.search_mp_cases(parser_id=parser_id, family=family, limit=limit)


@registry_tool()
def get_mp_formula_case(case_id: str, parser_id: str = "", family: str = "") -> dict:
    """Read one scoped formula candidate; every reuse still needs fresh official replay."""
    return mp_cases.get_mp_case(case_id, parser_id=parser_id, family=family)


def _case_tool_for_mode(target_mode: TargetMode):
    """Bind controller target to set_case without exposing a model-controlled mode argument."""
    if target_mode == "mp":
        def checked_xp_case(
            case_id: str,
            log_description: str | None = None,
            reason: str | None = None,
            parser_id: str | None = None,
            family: str | None = None,
            mp_formula: str | None = None,
        ):
            scope_error = _case_scope_error(case_id)
            if scope_error is not None:
                return ToolResult.model_validate(scope_error).model_dump(mode="json")
            filled = runtime.fill_case(
                case_id,
                log_description=log_description,
                reason=reason,
                mp_parser_id=parser_id,
                mp_family=family,
                mp_formula=mp_formula,
            )
            if not filled.get("ok"):
                return filled
            return runtime.mp_case_status(case_id)

        return RegistryTool.from_function(
            checked_xp_case,
            name="set_case",
            description="Fill XP-only case metadata and formula.xp; Native fields are not accepted.",
            mutates=True,
        )

    def checked_set_case(**arguments):
        rejected = case_argument_error(target_mode, arguments)
        if rejected is not None:
            return ToolResult.model_validate(rejected).model_dump(mode="json")
        function = set_case.func
        assert function is not None
        return function(**arguments)

    return RegistryTool.from_function(
        checked_set_case,
        name=set_case.name,
        description="Заполняет слоты Native case: описание, reason и ResearchReport; затем вызови submit.",
        args_schema=case_tool_schema(set_case.args_schema, target_mode),
        mutates=True,
    )


def _mp_case_status(case_id: str) -> dict:
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return scope_error
    return runtime.mp_case_status(case_id)


def _submit_for_mode(target_mode: TargetMode):
    if target_mode == "native":
        return submit

    def checked_submit(case_id: str, unknown: bool = False):
        scope_error = _case_scope_error(case_id)
        if scope_error is not None:
            return ToolResult.model_validate(scope_error).model_dump(mode="json")
        case = runtime.get_case(case_id)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        form = case["form"]
        if not (form.get("log_description") or "").strip():
            return {"ok": False, "error": "missing_log_description"}
        if not (form.get("reason") or "").strip():
            return {"ok": False, "error": "case_form_incomplete", "outstanding": ["reason"]}
        if unknown:
            open_feedback = runtime.list_feedback("open", agent="parser")
            if not any(item["blocking"] and case["raw"] in item["evidence"] for item in open_feedback):
                return {
                    "ok": False,
                    "error": "missing_unknown_feedback",
                    "recovery": "Report the precise blocking limitation with this RAW before unknown submit.",
                }
            response = MpParserResponse(
                decision="unknown",
                log_description=form["log_description"],
                reason=form["reason"],
            )
        else:
            status = runtime.mp_case_status(case_id)
            if status["outstanding"]:
                code = (
                    "mp_formula_validation_required"
                    if {"mp_formula", "official_validation"}.intersection(status["outstanding"])
                    else "case_form_incomplete"
                )
                return {
                    "ok": False,
                    "error": code,
                    "outstanding": status["outstanding"],
                    "next_action": status["next_action"],
                }
            formula = form["mp_formula"]
            try:
                profile = mp_profile_from_env()
            except ValueError as error:
                return {"ok": False, "error": str(error)}
            if form.get("mp_profile") != profile:
                return {"ok": False, "error": "mp_formula_validation_required"}
            response = MpParserResponse(
                decision=runtime.mp_decision(case_id, formula, profile),
                parser_id=form["mp_parser_id"],
                family=form["mp_family"],
                log_description=form["log_description"],
                reason=form["reason"],
                formula_sha256=hashlib.sha256(formula.encode("utf-8")).hexdigest(),
            )
        if response.decision != "unknown":
            replayed = mp_runtime.execute_observation(
                case["raw"],
                candidate={
                    "case_id": case_id,
                    "parser_id": response.parser_id,
                    "family": response.family,
                    "profile": profile,
                    "formula": formula,
                    "formula_sha256": response.formula_sha256,
                },
            )
            if not replayed.get("ok"):
                return {
                    "ok": False,
                    "error": replayed.get("error") or (
                        "ambiguous_parser_selection" if replayed.get("status") == "ambiguous" else "authoring_replay_failed"
                    ),
                    "matches": replayed.get("matches", []),
                }
            if replayed.get("formula_sha256") != response.formula_sha256:
                return {"ok": False, "error": "authoring_replay_failed", "matches": [replayed]}
        marked = runtime.mark_case_submitted(case_id, response)
        if not marked.get("ok"):
            return marked
        return {
            "ok": True,
            "submitted": True,
            "case_id": case_id,
            "decision": response.decision,
            "parser_id": response.parser_id,
            "response": response.model_dump(mode="json"),
        }

    return RegistryTool.from_function(
        checked_submit,
        name=submit.name,
        description="Submit an XP-only case; accepted outcomes require exact official formula proof.",
        mutates=True,
        return_direct=True,
    )


def registry_tools(target_mode: TargetMode = "native") -> list:
    """Return disjoint Native ParserDefinition or XP-only authoring operations."""
    validate_target_mode(target_mode)
    if target_mode == "native":
        return [
            inspect, web_search, execute, save_draft, preview_draft, remove_components,
            validate_draft, publish_draft, feedback, explain, _case_tool_for_mode(target_mode), case_status, submit,
        ]
    return [
        web_search,
        feedback,
        explain,
        _case_tool_for_mode(target_mode),
        RegistryTool.from_function(
            _mp_case_status,
            name="case_status",
            description="Show XP-only case metadata and official-validation readiness.",
        ),
        _submit_for_mode(target_mode),
        search_mp_siem_reference,
        get_mp_siem_reference_page,
        search_mp_formula_cases,
        get_mp_formula_case,
        validate_mp_formula,
    ]


# Compatibility name for callers that iterate the default controller tool surface.
REGISTRY_TOOLS = registry_tools()

MUTATING_TOOLS = {item.name for item in REGISTRY_TOOLS if getattr(item, "mutates", False)}

# Коды, которые тулы возвращают в поле `error`; boundary-тест сверяет их с
# доменным каталогом (каждый — llm-код с recovery).
TOOL_ERROR_CODES = {
    "invalid_tool_arguments",
    "component_not_found",
    "draft_not_found",
    "published_draft_is_immutable",
    "draft_id_required",
    "remove_candidates_required",
    "published_component_removal_forbidden",
    "component_in_use",
    "applicability_requires_capture",
    "static_field_requires_capture",
    "invalid_draft",
    "parser_not_found",
    "category_and_summary_required",
    "feedback_id_and_resolution_required",
    "unknown_error_code",
    "empty_query",
    "unsafe_query",
    "invalid_limit",
    "searxng_unavailable",
    "stale_draft",
    "registry_validation_failed",
    "semantic_index_failed",
    "case_not_found",
    "case_already_submitted",
    "case_form_incomplete",
    "case_scope_mismatch",
    "case_draft_changed",
    "mp_formula_validation_required",
    "mp_parser_scope_violation",
    "feedback_category_and_summary_required",
    "feedback_not_found",
    "report_section_without_report",
    "mp_sdk_config_invalid",
    "mp_sdk_process_failed",
    "mp_sdk_rcc_failed",
    "mp_sdk_expected_normalized",
    "mp_sdk_expected_rejection",
    "mp_sdk_event_mismatch",
    "mp_sdk_invalid_output",
    "mp_sdk_timeout",
    "mp_reference_query_empty",
    "mp_reference_unavailable",
    "mp_reference_page_not_found",
    "mp_reference_invalid_offset",
    "mp_reference_invalid_manifest",
    "mp_reference_document_unavailable",
    "mp_reference_config_invalid",
}

