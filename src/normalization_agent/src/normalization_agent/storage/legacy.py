"""Конвертация старых NormalizationSnapshot payload в актуальную схему.

Старые release/draft payload содержали ValueSet, MappingRule, NormalizationEvidence,
NormalizationCondition и FieldDefinition.value_set. Здесь только преобразование
данных; решения о допустимости схемы — домен.
"""
from typing import Any


def _convert_condition(old: dict[str, Any]) -> dict[str, Any]:
    return {
        "field": old.get("field", old.get("source", "")),
        "equals": old.get("equals"),
        "one_of": old.get("one_of"),
        "present": old.get("present"),
    }


def _convert_rule(old: dict[str, Any]) -> dict[str, Any]:
    kind = old.get("kind", "capture")
    source = old.get("source")
    lookup = old.get("lookup")
    transform = old.get("transform")
    output = old.get("output")
    sources = old.get("sources")

    if kind == "capture":
        expression = f"capture:{source}"
    elif kind == "constant":
        expression = f"const:{source}"
    elif kind == "lookup":
        expression = f"lookup:{lookup}:{source}"
    elif kind == "computed":
        if sources:
            # multi-source computed: старый source был null, выбираем первый logical_name
            logical_name = next(iter(sources), "value")
            expression = f"transform:{transform}:$.{logical_name}"
        else:
            expression = f"transform:{transform}:{source}"
        if output:
            # output был отдельным полем; в новой схеме он не нужен, игнорируем
            pass
    elif kind == "parser":
        expression = f"meta:{source}"
    else:
        expression = str(source)

    return {
        "name": old["name"],
        "field": old["field"],
        "source": expression,
        "sources": sources,
        "required": old.get("required", True),
        "conditions": [_convert_condition(item) for item in old.get("conditions", [])],
        "priority": old.get("priority", 0),
        "component": old.get("component"),
        "component_instance": old.get("component_instance"),
    }


def _convert_field(old: dict[str, Any], value_sets: dict[str, list]) -> dict[str, Any]:
    allowed_values = old.get("allowed_values")
    if allowed_values is None and old.get("value_set") in value_sets:
        allowed_values = value_sets[old["value_set"]]
    return {
        "name": old["name"],
        "description": old["description"],
        "description_en": old.get("description_en", ""),
        "type": old["type"],
        "examples": old.get("examples", []),
        "aliases": old.get("aliases", []),
        "allowed_values": allowed_values,
        "id": old.get("id", ""),
    }


def _convert_evidence(old: dict[str, Any]) -> dict[str, Any]:
    return {
        "raw": old["raw"],
        "expected": old.get("expected", {}),
        "context": old.get("context", {}),
        "lineage_required": old.get("lineage_required", True),
        "exact": old.get("exact", True),
    }


def convert_snapshot_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Приводит старый payload к актуальной схеме NormalizationSnapshot."""
    if "value_sets" not in payload and "normalization_fields" in payload:
        fields = payload.get("normalization_fields", [])
        if not any("value_set" in field for field in fields):
            # уже новая схема
            return payload

    value_sets = {
        item["name"]: [entry["value"] for entry in item.get("values", [])]
        for item in payload.get("value_sets", [])
    }
    result = {
        "version": payload.get("version", 0),
        "normalization_fields": [
            _convert_field(field, value_sets)
            for field in payload.get("normalization_fields", [])
        ],
        "lookups": payload.get("lookups", []),
        "transforms": payload.get("transforms", []),
        "normalization_components": payload.get("normalization_components", []),
        "normalization_profiles": [],
    }
    for profile in payload.get("normalization_profiles", []):
        result["normalization_profiles"].append({
            **profile,
            "rules": [_convert_rule(rule) for rule in profile.get("rules", [])],
            "evidence": [_convert_evidence(item) for item in profile.get("evidence", [])],
        })
    return result
