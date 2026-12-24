"""Deterministic batch conversion with no HTTP, database or agent dependencies."""

from collections.abc import Iterable
import hashlib
from importlib.metadata import version
import json

from mpsiem_xp_converter import (
    ConversionStatus,
    NormRuleInput,
    NormRulesInput,
    convert_norm_rules,
    dump_norm_rules_to_string,
)

from logicore_export.domain import ConversionItem, ConversionReport, LogicoreExport, XpFormula


def _ordered(formulas: Iterable[XpFormula]) -> list[XpFormula]:
    ordered = sorted(formulas, key=lambda item: (item.parser_id, item.taxonomy, item.artifact_id))
    for item in ordered:
        actual = hashlib.sha256(item.formula.encode("utf-8")).hexdigest()
        if actual != item.formula_sha256:
            raise ValueError("formula hash does not match exact UTF-8 content")
    return ordered


def _source_set_sha256(formulas: list[XpFormula]) -> str:
    payload = [
        {
            "artifact_id": item.artifact_id,
            "parser_id": item.parser_id,
            "taxonomy_release": item.taxonomy_release,
            "taxonomy": item.taxonomy,
            "formula_sha256": item.formula_sha256,
        }
        for item in formulas
    ]
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def convert_formulas(formulas: Iterable[XpFormula]) -> LogicoreExport:
    """Convert all supplied latest formulas once and retain every per-rule outcome."""
    ordered = _ordered(formulas)
    converted = convert_norm_rules(NormRulesInput(rules=[
        NormRuleInput(id=item.artifact_id, name=item.parser_id, formula=item.formula)
        for item in ordered
    ]))
    if len(converted.results) != len(ordered):
        raise RuntimeError("converter result cardinality differs from source cardinality")

    emitted_ids = {rule.uuid for rule in converted.rules}
    items = []
    for source, result in zip(ordered, converted.results, strict=True):
        success = result.status == ConversionStatus.SUCCESS
        error_message = result.error_message
        if success and source.artifact_id not in emitted_ids:
            success = False
            error_message = (
                "Конвертер не создал отдельное правило: имя 'appendix.xp' зарезервировано для общего appendix"
                if source.parser_id == "appendix.xp"
                else f"Конвертер вернул success без output rule для artifact_id '{source.artifact_id}'"
            )
        if not success and result.status != ConversionStatus.SUCCESS and source.artifact_id in emitted_ids:
            raise RuntimeError("converter emitted a rule for a failed source")
        items.append(ConversionItem(
            artifact_id=source.artifact_id,
            parser_id=source.parser_id,
            taxonomy_release=source.taxonomy_release,
            taxonomy=source.taxonomy,
            formula_sha256=source.formula_sha256,
            status="success" if success else "failure",
            error_message=error_message,
        ))
    if any(item.parser_id == "appendix.xp" for item in ordered):
        converted.appendix = None
    succeeded = sum(item.status == "success" for item in items)
    report = ConversionReport(
        source_set_sha256=_source_set_sha256(ordered),
        converter_version=version("mpsiem-xp-converter"),
        total=len(items),
        succeeded=succeeded,
        failed=len(items) - succeeded,
        items=items,
    )
    return LogicoreExport(yaml=dump_norm_rules_to_string(converted), report=report)
