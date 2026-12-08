from collections import Counter, defaultdict
import re
from typing import Literal

from pydantic import Field

from parser_registry.domain.models import RegistrySnapshot
from parser_registry.domain.primitives import RegistryModel
from parser_registry.services.workbench_components import component_usage


DreamTrigger = Literal["manual", "normalization", "automatic"]

DREAM_NOTE = (
    "Это объективные сигналы для review, не доказательство дефекта и не разрешение "
    "на изменение Registry."
)


class DreamProposal(RegistryModel):
    """Конкретное предложение извне, которое Dream учитывает вместе со своими находками.

    Сейчас источником может быть ручной ввод или сигнал от нормализатора.
    Dream ничего не применяет: предложение попадает в общий отчёт как кандидат.
    """

    source: Literal["manual", "normalization"] = "manual"
    kind: str = Field(default="external_proposal", min_length=1)
    title: str = Field(min_length=1)
    entities: list[str] = Field(default_factory=list)
    reason: str = Field(min_length=1)
    action: str = Field(min_length=1)
    references: dict = Field(default_factory=dict)
    parser_ids: list[str] = Field(default_factory=list)
    requirement_id: str = ""


class DreamRequest(RegistryModel):
    """Кто и зачем инициализировал Dream."""

    trigger: DreamTrigger = "manual"
    requested_by: str = ""
    note: str = ""
    proposals: list[DreamProposal] = Field(default_factory=list)


def _component_signature(item, kind: str):
    if kind == "literal":
        return kind, tuple(sorted(item.values))
    if kind == "atom":
        return kind, item.pattern
    return kind, item.syntax, item.pattern


def _english_only(description: str) -> bool:
    return bool(re.search(r"[A-Za-z]", description)) and not bool(re.search(r"[А-Яа-я]", description))


def _collect(snapshot: RegistrySnapshot) -> tuple[list[dict], list[str]]:
    candidates = []

    def add(kind: str, title: str, entities: list[str], reason: str, action: str, references: dict | None = None):
        candidates.append({
            "kind": kind,
            "title": title,
            "entities": entities,
            "reason": reason,
            "action": action,
            "references": references or {},
            "origin": "consolidation",
        })

    usage = component_usage(snapshot)
    by_signature = defaultdict(list)
    for kind, items in (("literal", snapshot.literals), ("atom", snapshot.atoms), ("composite", snapshot.composites)):
        for item in items:
            by_signature[_component_signature(item, kind)].append(item.name)
    for names in by_signature.values():
        if len(names) > 1:
            add(
                "duplicate_components",
                "Одинаковые определения компонентов",
                sorted(names),
                "Имя отличается, но значения или grammar совпадают полностью.",
                "Проверить ссылки и предложить объединение без изменения поведения.",
                {
                    name: {
                        "parsers": sorted(usage[name]["parsers"]),
                        "composites": sorted(usage[name]["composites"]),
                    }
                    for name in sorted(names)
                },
            )

    for kind, items in (("literal", snapshot.literals), ("atom", snapshot.atoms), ("composite", snapshot.composites)):
        for item in items:
            if not usage[item.name]["parsers"]:
                add(
                    "unused_component",
                    "Компонент недостижим из parser",
                    [item.name],
                    f"{kind} не входит в dependency closure ни одного ParserDefinition активного release.",
                    "Удалить только после проверки будущего reuse; никаких автоматических удалений.",
                )
            if not item.description.strip():
                add(
                    "missing_description",
                    "Пустое описание",
                    [item.name],
                    f"У {kind} нет текстового описания для поиска и сопровождения.",
                    "Восстановить описание по grammar и Evidence без изменения execution.",
                )

    families = {parser.family for parser in snapshot.parsers}
    for family in sorted(families):
        if not snapshot.family_descriptions.get(family, "").strip():
            add(
                "missing_description",
                "Пустое описание Family",
                [family],
                "Family не имеет описания области и границ применимости.",
                "Описать общий envelope и входящие ветки по фактическим parser.",
            )
    for parser in snapshot.parsers:
        if not parser.description.strip():
            add(
                "missing_description",
                "Пустое описание parser",
                [parser.parser_id],
                "ParserDefinition не описывает покрываемый формат.",
                "Сформировать описание по Layers и Evidence, не меняя parser_id.",
            )

    field_types = defaultdict(list)
    for parser in snapshot.parsers:
        for field in parser.record_schema:
            field_types[field.name].append((parser.parser_id, field.type))
    for name, definitions in field_types.items():
        types = sorted({field_type for _, field_type in definitions})
        if len(types) > 1:
            add(
                "field_type_conflict",
                "Разные типы одного поля",
                [name],
                "; ".join(f"{parser_id}: {field_type}" for parser_id, field_type in definitions),
                "Согласовать тип или явно задокументировать различие; captures не менять автоматически.",
            )

    english_descriptions = []
    for kind, items in (("literal", snapshot.literals), ("atom", snapshot.atoms), ("composite", snapshot.composites)):
        english_descriptions.extend(f"{kind}:{item.name}" for item in items if _english_only(item.description))
    english_descriptions.extend(f"parser:{parser.parser_id}" for parser in snapshot.parsers if _english_only(parser.description))
    english_descriptions.extend(f"family:{family}" for family in sorted(families) if _english_only(snapshot.family_descriptions.get(family, "")))
    if english_descriptions:
        add(
            "localization",
            "Описания требуют русской локализации",
            sorted(english_descriptions),
            f"{len(english_descriptions)} описаний содержат английский текст без русского пояснения.",
            "Предложить русские описания через draft; имена, grammar, captures и Evidence не менять. После публикации пересчитать semantic index.",
        )
    return candidates, english_descriptions


def _numbered(candidates: list[dict]) -> list[dict]:
    candidates = sorted(candidates, key=lambda item: (item["kind"], item["entities"], item["title"]))
    return [{"candidate_id": f"DREAM-{index:03d}", **item} for index, item in enumerate(candidates, 1)]


def _summary(candidates: list[dict], english_descriptions: list[str]) -> dict:
    counts = Counter(item["kind"] for item in candidates)
    return {
        "candidates": len(candidates),
        "duplicate_components": counts["duplicate_components"],
        "unused_components": counts["unused_component"],
        "missing_descriptions": counts["missing_description"],
        "field_type_conflicts": counts["field_type_conflict"],
        "localization": counts["localization"],
        "english_descriptions": len(english_descriptions),
    }


def consolidation_report(snapshot: RegistrySnapshot) -> dict:
    candidates, english_descriptions = _collect(snapshot)
    candidates = _numbered(candidates)
    return {
        "release": snapshot.version,
        "read_only": True,
        "can_apply": False,
        "summary": _summary(candidates, english_descriptions),
        "candidates": candidates,
        "note": DREAM_NOTE,
    }


def _proposal_candidate(proposal: DreamProposal) -> dict:
    return {
        "kind": proposal.kind,
        "title": proposal.title,
        "entities": proposal.entities,
        "reason": proposal.reason,
        "action": proposal.action,
        "references": proposal.references,
        "parser_ids": proposal.parser_ids,
        "requirement_id": proposal.requirement_id,
        "origin": proposal.source,
    }


def run_dream(snapshot: RegistrySnapshot, request: DreamRequest | None = None) -> dict:
    """Полный отчёт Dream: собственные находки плюс конкретные внешние предложения.

    `request.trigger` фиксирует инициатора: ручной запуск, сигнал нормализатора
    или автоматический прогон. Отчёт всегда read-only.
    """
    request = request or DreamRequest()
    candidates, english_descriptions = _collect(snapshot)
    candidates.extend(_proposal_candidate(proposal) for proposal in request.proposals)
    candidates = _numbered(candidates)
    summary = {
        **_summary(candidates, english_descriptions),
        "proposals": len(request.proposals),
        "normalization_proposals": sum(proposal.source == "normalization" for proposal in request.proposals),
    }
    return {
        "release": snapshot.version,
        "trigger": request.trigger,
        "requested_by": request.requested_by,
        "request_note": request.note,
        "read_only": True,
        "can_apply": False,
        "summary": summary,
        "candidates": candidates,
        "proposal_ids": [proposal.requirement_id for proposal in request.proposals if proposal.requirement_id],
        "note": DREAM_NOTE,
    }
