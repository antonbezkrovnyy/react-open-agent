from collections import Counter, defaultdict
import re
from typing import Literal

from pydantic import Field

from parser_registry.domain.models import RegistrySnapshot
from parser_registry.domain.primitives import RegistryModel
from parser_registry.engine import execute_observation, execute_parser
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


class LocalizationResponse(RegistryModel):
    translations: dict[str, str]


def localization_targets(snapshot: RegistrySnapshot) -> dict[str, str]:
    targets = {}
    for kind, items in (("literal", snapshot.literals), ("atom", snapshot.atoms), ("composite", snapshot.composites)):
        for item in items:
            if _english_only(item.description):
                targets[f"{kind}:{item.name}"] = item.description
    for parser in snapshot.parsers:
        if _english_only(parser.description):
            targets[f"parser:{parser.parser_id}"] = parser.description
    for family, description in snapshot.family_descriptions.items():
        if _english_only(description):
            targets[f"family:{family}"] = description
    return targets


def english_description_targets(snapshot: RegistrySnapshot, stored: dict) -> dict[str, str]:
    targets = {}

    def add(kind: str, identifier: str, description: str) -> None:
        if description.strip() and not stored.get((kind, identifier, "description"), "").strip():
            targets[f"en:{kind}:{identifier}"] = description

    for kind, items in (("literal", snapshot.literals), ("atom", snapshot.atoms), ("composite", snapshot.composites)):
        for item in items:
            add(kind, item.name, item.description)
    for parser in snapshot.parsers:
        add("parser", parser.parser_id, parser.description)
        for field in parser.record_schema:
            add("field", f"{parser.parser_id}:{field.name}", field.description)
    for family, description in snapshot.family_descriptions.items():
        add("family", family, description)
    return targets


def english_description_entries(snapshot: RegistrySnapshot, translations: dict[str, str], targets: dict[str, str] | None = None) -> list[dict]:
    targets = english_description_targets(snapshot, {}) if targets is None else targets
    entries = []
    for identifier, description in targets.items():
        _, kind, entity_id = identifier.split(":", 2)
        text_en = description if _english_only(description) else translations[identifier]
        entries.append({
            "entity_kind": kind,
            "entity_id": entity_id,
            "field_name": "description",
            "text_en": text_en,
        })
    return entries


def _research_text_fields(response: dict, report: dict | None) -> list[tuple[str, str]]:
    fields = []
    for key in ("log_description", "reason"):
        value = response.get(key)
        if isinstance(value, str) and value.strip():
            fields.append((f"response.{key}", value))
    if report is None:
        return fields
    if isinstance(report.get("essence"), str):
        fields.append(("report.essence", report["essence"]))
    for key in ("strategy",):
        for index, value in enumerate(report.get(key, [])):
            fields.append((f"report.{key}.{index}", value))
    for index, field in enumerate(report.get("record_schema", [])):
        value = field.get("description")
        if isinstance(value, str) and value.strip():
            fields.append((f"report.record_schema.{index}.description", value))
    for index, feature in enumerate(report.get("format_features", [])):
        for key in ("property", "implication"):
            value = feature.get(key)
            if isinstance(value, str) and value.strip():
                fields.append((f"report.format_features.{index}.{key}", value))
    for index, pitfall in enumerate(report.get("pitfalls", [])):
        for key in ("name", "mechanism", "remediation"):
            value = pitfall.get(key)
            if isinstance(value, str) and value.strip():
                fields.append((f"report.pitfalls.{index}.{key}", value))
    for index, uncertainty in enumerate(report.get("uncertainties", [])):
        for key in ("claim", "required_context"):
            value = uncertainty.get(key)
            if isinstance(value, str) and value.strip():
                fields.append((f"report.uncertainties.{index}.{key}", value))
    return fields


def research_needs_localization(record) -> bool:
    return record.response_ru is None or (record.report is not None and record.report_ru is None)


def _technical_research_text(value: str) -> bool:
    stripped = value.strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]*", stripped):
        return True
    alternatives = [part.strip() for part in stripped.split("|")]
    return len(alternatives) > 1 and all(
        re.fullmatch(r"[A-Za-z0-9_.:-]+", part) is not None
        for part in alternatives
    )


def research_localization_targets(records: list) -> dict[str, str]:
    targets = {}
    for record in records:
        if not research_needs_localization(record):
            continue
        for path, value in _research_text_fields(record.response, record.report):
            if _english_only(value) and not _technical_research_text(value):
                targets[f"research:{record.id}:{path}"] = value
    return targets


def _assign_research_value(response_ru: dict, report_ru: dict | None, path: str, value: str) -> None:
    parts = path.split(".")
    root = response_ru if parts.pop(0) == "response" else report_ru
    if root is None:
        raise ValueError("research_localization_root_missing")
    current = root
    for part in parts[:-1]:
        current = current[int(part)] if part.isdigit() else current[part]
    leaf = parts[-1]
    if leaf.isdigit():
        current[int(leaf)] = value
    else:
        current[leaf] = value


def localized_research(records: list, translations: dict[str, str]) -> list[dict]:
    import copy

    result = []
    for record in records:
        if not research_needs_localization(record):
            continue
        response_ru = copy.deepcopy(record.response)
        report_ru = copy.deepcopy(record.report)
        text_fields = 0
        for path, original in _research_text_fields(record.response, record.report):
            identifier = f"research:{record.id}:{path}"
            translated = translations.get(identifier, original)
            _assign_research_value(response_ru, report_ru, path, translated)
            text_fields += int(identifier in translations)
        result.append({
            "research_id": record.id,
            "response_ru": response_ru,
            "report_ru": report_ru,
            "text_fields": text_fields,
        })
    return result


def _component_signature(item, kind: str):
    if kind == "literal":
        return kind, tuple(item.values)
    if kind == "atom":
        return kind, item.pattern
    return kind, item.syntax, item.pattern


def _english_only(description: str) -> bool:
    return bool(re.search(r"[A-Za-z]", description)) and not bool(re.search(r"[А-Яа-я]", description))


def _capture_mutation_candidates(snapshot: RegistrySnapshot, limit: int = 100) -> list[dict]:
    candidates = []
    probes = 0
    for parser in snapshot.parsers:
        results = [(case.raw, execute_parser(snapshot, parser, case.raw)) for case in parser.evidence]
        observed = {
            field.name: sorted(
                value
                for _, result in results
                for value in [result["captures"].get(field.name)]
                if isinstance(value, str) and value
            )
            for field in parser.record_schema
            if field.category == "dynamic"
        }
        parser_probes = 0
        for raw, result in results:
            for field in parser.record_schema:
                if field.category != "dynamic":
                    continue
                original = result["captures"].get(field.name)
                if not isinstance(original, str) or not original or raw.count(original) != 1:
                    continue
                alternatives = [value for value in observed.get(field.name, []) if value != original]
                if not alternatives:
                    continue
                replacement = alternatives[0]
                mutated = raw.replace(original, replacement, 1)
                mutated_result = execute_parser(snapshot, parser, mutated)
                probes += 1
                parser_probes += 1
                mismatch = mutated_result["ok"] and mutated_result["captures"].get(field.name) != replacement
                if not mutated_result["ok"] or mismatch:
                    candidates.append({
                        "kind": "capture_mutation",
                        "title": "Capture не устойчив к замене наблюдаемого значения",
                        "entities": [f"{parser.parser_id}:{field.name}"],
                        "reason": (
                            "При замене одного значения на другое значение того же поля из Evidence "
                            "parser отклонил RAW или вернул другой capture."
                        ),
                        "action": "Проверить границы capture через draft; один probe не является разрешением на изменение.",
                        "references": {
                            "raw": raw,
                            "mutated_raw": mutated,
                            "field": field.name,
                            "expected": replacement,
                            "actual": mutated_result["captures"].get(field.name),
                            "error": mutated_result["error"],
                        },
                        "origin": "consolidation",
                    })
                if parser_probes >= 10 or probes >= limit:
                    break
            if parser_probes >= 10 or probes >= limit:
                break
        if probes >= limit:
            break
    return candidates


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

    english_descriptions = sorted(localization_targets(snapshot))
    if english_descriptions:
        add(
            "localization",
            "Описания требуют русской локализации",
            sorted(english_descriptions),
            f"{len(english_descriptions)} описаний содержат английский текст без русского пояснения.",
            "Предложить русские описания через draft; имена, grammar, captures и Evidence не менять. После публикации пересчитать semantic index.",
        )
    candidates.extend(_capture_mutation_candidates(snapshot))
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
        "capture_mutation_candidates": counts["capture_mutation"],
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


def recovery_report(snapshot: RegistrySnapshot, raws: list[str]) -> dict:
    counts = {"observations": 0, "covered": 0, "unknown": 0, "ambiguous": 0}
    candidates = []
    for index, raw in enumerate(raws, 1):
        selected = execute_observation(snapshot, raw)
        status = selected["dispatch_status"]
        counts["observations"] += 1
        counts[status] += 1
        if status == "covered":
            continue
        diagnosis = selected.get("diagnosis") or {}
        candidates.append({
            "kind": "recovery_needed",
            "title": "RAW требует повторного исследования",
            "entities": [f"observation:{index}"],
            "reason": f"Active release вернул {status}: {selected.get('error')}.",
            "action": "Сначала повторить dispatch после остальных изменений; модель вызывать только для оставшегося unknown/ambiguous.",
            "references": {
                "raw": raw,
                "status": status,
                "failed_stage": diagnosis.get("failed_stage"),
                "failed_layer": diagnosis.get("failed_layer"),
                "error": diagnosis.get("error", selected.get("error")),
            },
            "origin": "recovery",
        })
    return {"summary": counts, "candidates": candidates}


def run_dream(
    snapshot: RegistrySnapshot,
    request: DreamRequest | None = None,
    raws: list[str] | None = None,
    english_texts: dict | None = None,
    research_records: list | None = None,
) -> dict:
    """Полный отчёт Dream: собственные находки плюс конкретные внешние предложения.

    `request.trigger` фиксирует инициатора: ручной запуск, сигнал нормализатора
    или автоматический прогон. Отчёт всегда read-only.
    """
    request = request or DreamRequest()
    candidates, english_descriptions = _collect(snapshot)
    candidates.extend(_proposal_candidate(proposal) for proposal in request.proposals)
    recovery = recovery_report(snapshot, raws or [])
    candidates.extend(recovery["candidates"])
    candidates = _numbered(candidates)
    summary = {
        **_summary(candidates, english_descriptions),
        "proposals": len(request.proposals),
        "normalization_proposals": sum(proposal.source == "normalization" for proposal in request.proposals),
        "model_english_descriptions": 0 if english_texts is None else len(english_description_targets(snapshot, english_texts)),
        "research_translations": 0 if research_records is None else sum(research_needs_localization(record) for record in research_records),
        **{f"recovery_{key}": value for key, value in recovery["summary"].items()},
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
