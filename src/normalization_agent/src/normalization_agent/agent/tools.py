import functools
from typing import Literal

from langchain_core.tools import StructuredTool

from normalization_agent.agent.session import NormalizationSession
from normalization_agent.domain.models.tool_results import ToolResult
from normalization_agent.storage.feedback import capability_problem
from normalization_agent.services.semantic import search_research as search_research_records
from normalization_agent.services.workbench import inspect_parser as inspect_one_parser
from normalization_agent.services.workbench import (
    inspect_definition as inspect_one_definition,
    search_components as search_component_definitions,
    search_fields as search_field_definitions,
    search_lookups as search_lookup_definitions,
    search_profiles as search_profile_definitions,
    search_transforms as search_transform_definitions,
    search_value_sets as search_value_set_definitions,
)
from parser_agent.engine import execute_parser as run_parser


SearchMode = Literal["exact", "semantic", "hybrid"]
EntityKind = Literal["field", "value_set", "lookup", "transform", "component", "profile"]
ConflictPolicy = Literal["error", "require_equal", "first_wins", "last_wins"]


# Коды, которые тулы возвращают в поле `error`; boundary-тест сверяет их с
# доменным каталогом (каждый — llm-код с recovery).
TOOL_ERROR_CODES = {
    "parser_scope_forbidden",
    "parser_not_found",
    "unknown_normalization_entity_kind",
    "normalization_entity_not_found",
    "invalid_search_mode",
    "normalization_validation_failed",
    "registry_validation_failed",
    "empty_definitions",
    "unknown_definition_collections",
    "unsupported_transform",
    "explicit_confirmation_required",
    "draft_not_created_by_this_normalization_session",
    "tool_execution_failed",
}


class RegistryTool(StructuredTool):
    """Инструмент агента: мутируемость — поле инструмента, а не множество имён в цикле."""

    mutates: bool = False


def registry_tool(*, mutates: bool = False):
    """Тул агента: результат пропускается через ToolResult, мутируемость — метаданные.

    functools.wraps сохраняет сигнатуру и docstring для схемы аргументов LangChain;
    `mutates` различает read-only тулы и правящие локальную work.
    """

    def decorator(func):
        @functools.wraps(func)
        def typed_result(*args, **kwargs):
            return ToolResult.model_validate(func(*args, **kwargs)).model_dump(mode="json")

        return RegistryTool.from_function(typed_result, mutates=mutates)

    return decorator


def build_tools(session: NormalizationSession) -> list:
    @registry_tool()
    def inspect_parser(parser_id: str) -> dict:
        """Показывает Layers, компоненты и Evidence ровно одного parser."""
        if parser_id != session.parser_id:
            return {"ok": False, "error": "parser_scope_forbidden", "parser_id": parser_id}
        return inspect_one_parser(session.parser_snapshot, session.normalization_snapshot, parser_id)

    @registry_tool()
    def execute_parser(parser_id: str, raw: str) -> dict:
        """Выполняет готовый parser без модели и возвращает фактические captures и trace."""
        if parser_id != session.parser_id:
            return {"ok": False, "error": "parser_scope_forbidden", "parser_id": parser_id}
        parser = next((item for item in session.parser_snapshot.parsers if item.parser_id == parser_id), None)
        if parser is None:
            return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
        return run_parser(session.parser_snapshot, parser, raw)

    @registry_tool()
    def search_fields(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет существующие FieldDefinition по имени, aliases, описанию и примерам."""
        return search_field_definitions(session.candidate(), query, mode)

    @registry_tool()
    def search_components(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет переиспользуемые NormalizationComponent по inputs, rules, описанию и usage."""
        return search_component_definitions(session.candidate(), query, mode)

    @registry_tool()
    def inspect_definition(kind: EntityKind, entity_id: str) -> dict:
        """Показывает определение, bilingual-описания, references и parser usage перед расширением."""
        return inspect_one_definition(session.candidate(), kind, entity_id)

    @registry_tool()
    def search_value_sets(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет существующие ValueSet для reuse по значениям и bilingual-описаниям."""
        return search_value_set_definitions(session.candidate(), query, mode)

    @registry_tool()
    def search_lookups(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет LookupDefinition по entries, unknown policy, описанию и parser usage."""
        return search_lookup_definitions(session.candidate(), query, mode)

    @registry_tool()
    def search_transforms(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет registered TransformDefinition по implementation, types, examples и описанию."""
        return search_transform_definitions(session.candidate(), query, mode)

    @registry_tool()
    def search_profiles(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет NormalizationDefinition для изучения похожих mappings и Evidence."""
        return search_profile_definitions(session.candidate(), query, mode)

    @registry_tool()
    def search_research(query: str, parser_id: str = "") -> dict:
        """Ищет прошлые Normalization Research для reuse решений и ограничений."""
        return search_research_records(session.candidate(), query, parser_id)

    @registry_tool(mutates=True)
    def upsert_definitions(definitions: dict) -> dict:
        """Атомарно добавляет полный набор definitions и profile текущего parser в локальную work."""
        return session.upsert_definitions(definitions)

    @registry_tool(mutates=True)
    def upsert_component(component: dict) -> dict:
        """Создаёт typed NormalizationComponent с абстрактными inputs только в локальной work."""
        return session.upsert_component(component)

    @registry_tool(mutates=True)
    def upsert_field(field: dict) -> dict:
        """Создаёт или обновляет FieldDefinition только в локальной normalization work."""
        return session.upsert_field(field)

    @registry_tool(mutates=True)
    def upsert_value_set(value_set: dict) -> dict:
        """Создаёт или обновляет ValueSet с уникальными SemanticValue только в локальной work."""
        return session.upsert_value_set(value_set)

    @registry_tool(mutates=True)
    def upsert_lookup(lookup: dict) -> dict:
        """Создаёт конечный LookupDefinition с обязательным on_unknown в локальной work."""
        return session.upsert_lookup(lookup)

    @registry_tool(mutates=True)
    def upsert_transform(transform: dict) -> dict:
        """Регистрирует только TransformDefinition с существующей implementation и examples в локальной work."""
        return session.upsert_transform(transform)

    @registry_tool(mutates=True)
    def upsert_profile(profile: dict) -> dict:
        """Атомарно создаёт или заменяет весь NormalizationDefinition текущего parser в локальной work, включая positive/negative Evidence."""
        return session.upsert_profile(profile)

    @registry_tool(mutates=True)
    def upsert_mapping(
        rule: dict,
        evidence: list[dict] | None = None,
        negative_evidence: list[str] | None = None,
        required_fields: list[str] | None = None,
        allowed_fields: list[str] | None = None,
        conflict_policy: ConflictPolicy | None = None,
    ) -> dict:
        """Добавляет MappingRule и Evidence только в профиль текущего parser локальной work."""
        return session.upsert_mapping(rule, evidence, negative_evidence, required_fields, allowed_fields, conflict_policy)

    @registry_tool()
    def preview_normalization(raw: str, context: dict | None = None) -> dict:
        """Детерминированно показывает captures, normalized fields, ошибки, unused captures и lineage локальной work."""
        return session.preview(raw, context)

    @registry_tool()
    def validate_draft() -> dict:
        """Прогоняет полный существующий Registry release gate против локальной work без записи."""
        return session.validate()

    @registry_tool(mutates=True)
    def request_extraction(requirement: dict, summary: str, blocking: bool = False) -> dict:
        """Создаёт typed extraction_requirement с Evidence/golden tests; никогда не запрашивает смыслы и не меняет parser."""
        return session.request_extraction(requirement, summary, blocking)

    @registry_tool(mutates=True)
    def report_capability_feedback(
        category: str,
        attempt: str,
        tool_name: str = "",
        error: str = "",
        proposed_contract: str = "",
        blocking: bool = True,
    ) -> dict:
        """Оставляет структурированный Capability Feedback вместо обхода ограничения."""
        return capability_problem(
            category=category,
            goal=session.message,
            attempt=attempt,
            tool_name=tool_name,
            error=error,
            evidence=[session.raw],
            proposed_contract=proposed_contract,
            blocking=blocking,
        )

    tools = [
        inspect_parser,
        execute_parser,
        search_fields,
        search_components,
        inspect_definition,
        search_value_sets,
        search_lookups,
        search_transforms,
        search_profiles,
        search_research,
        upsert_definitions,
        upsert_component,
        upsert_field,
        upsert_value_set,
        upsert_lookup,
        upsert_transform,
        upsert_profile,
        upsert_mapping,
        preview_normalization,
        validate_draft,
        request_extraction,
        report_capability_feedback,
    ]
    return tools
