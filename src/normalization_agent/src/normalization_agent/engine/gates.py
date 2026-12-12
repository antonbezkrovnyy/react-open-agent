"""Детерминированные гейты extraction-требований.

Pre-gate — синтаксис/размеры/доказательная база (evidence ⊇ golden, значение видно
в raw, тип выводим). Golden-gate — прогон парсера: новые поля уже извлекаются.
Только факты-списки ошибок; решение о переходе принимает services.extraction.
"""
from normalization_agent.domain.models.requirements import (
    MAX_REQUIREMENT_GOLDEN_TESTS,
    MAX_REQUIREMENT_RAW_CHARS,
    MAX_REQUIREMENT_SAMPLE_ROWS,
    ExtractionRequirement,
    raw_literal,
)
from normalization_agent.engine.normalize import coerce_type
from normalization_agent.engine.transforms import TransformError
from parser_agent.domain import RegistrySnapshot
from parser_agent.engine import execute_parser


def pre_gate_errors(parser_snapshot: RegistrySnapshot, requirement: ExtractionRequirement, min_coverage: float) -> list[str]:
    errors = []
    if len(requirement.golden_tests) > MAX_REQUIREMENT_GOLDEN_TESTS:
        errors.append("too_many_golden_tests")
    if len(requirement.evidence.sample_rows) > MAX_REQUIREMENT_SAMPLE_ROWS:
        errors.append("too_many_sample_rows")
    if any(len(case.raw) > MAX_REQUIREMENT_RAW_CHARS for case in requirement.golden_tests):
        errors.append("golden_raw_too_large")
    if any(len(raw) > MAX_REQUIREMENT_RAW_CHARS for raw in requirement.evidence.sample_rows):
        errors.append("sample_raw_too_large")
    parser = next((item for item in parser_snapshot.parsers if item.parser_id == requirement.parser_id), None)
    if parser is None:
        return ["parser_not_found"]
    if parser.family != requirement.family_id:
        errors.append("family_mismatch")
    if requirement.base_parser_release != parser_snapshot.version:
        errors.append("base_parser_release_mismatch")
    contract_fields = {field.name for field in parser.record_schema}
    if requirement.field in contract_fields:
        errors.append("field_already_extracted")
    source_capture = requirement.expected_contract.source_capture
    if source_capture is not None:
        source_name = source_capture[2:].split("/", 1)[0].replace("~1", "/").replace("~0", "~")
        if source_name not in contract_fields:
            errors.append("source_capture_not_in_output_contract")
    if requirement.evidence.coverage < min_coverage:
        errors.append("coverage_below_threshold")
    golden_raws = [case.raw for case in requirement.golden_tests]
    if not set(golden_raws).issubset(requirement.evidence.sample_rows):
        errors.append("golden_tests_must_be_evidence_samples")
    for case in requirement.golden_tests:
        if requirement.field not in case.expected:
            errors.append("golden_field_missing")
            continue
        value = case.expected[requirement.field]
        if value is None:
            errors.append("golden_value_missing")
            continue
        if raw_literal(value) not in case.raw:
            errors.append("expected_value_not_in_raw")
        try:
            typed_value = coerce_type(requirement.expected_contract.type, value)
        except TransformError:
            errors.append("expected_type_mismatch")
            continue
        if isinstance(typed_value, (int, float)) and not isinstance(typed_value, bool):
            if requirement.expected_contract.minimum is not None and typed_value < requirement.expected_contract.minimum:
                errors.append("expected_value_below_minimum")
            if requirement.expected_contract.maximum is not None and typed_value > requirement.expected_contract.maximum:
                errors.append("expected_value_above_maximum")
    return list(dict.fromkeys(errors))


def golden_errors(parser_snapshot: RegistrySnapshot, requirement: ExtractionRequirement) -> list[str]:
    parser = next((item for item in parser_snapshot.parsers if item.parser_id == requirement.parser_id), None)
    if parser is None:
        return ["parser_not_found"]
    errors = []
    for case in requirement.golden_tests:
        result = execute_parser(parser_snapshot, parser, case.raw)
        if not result["ok"]:
            errors.append(f"golden_rejected:{result['error']}")
            continue
        for name, expected in case.expected.items():
            if result["captures"].get(name) != expected:
                errors.append(f"golden_mismatch:{name}")
    return errors
