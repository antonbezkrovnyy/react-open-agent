"""Extraction-контур: пред-гейты требования к парсеру и переходы state-machine.

Модель требования — в domain.models.requirements, хранение — в storage.requirements;
здесь только правила «можно ли принимать требование» и «разрешён ли переход».
"""
from normalization_agent.engine.normalize import coerce_type
from normalization_agent.engine.transforms import TransformError
from normalization_agent.domain.models.requirements import (
    MAX_REQUIREMENT_GOLDEN_TESTS,
    MAX_REQUIREMENT_RAW_CHARS,
    MAX_REQUIREMENT_SAMPLE_ROWS,
    ExtractionRequirement,
    RequirementStatus,
    RequirementTransition,
    raw_literal,
)
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.engine import execute_parser, validate_snapshot
from parser_agent.domain import RegistrySnapshot
from normalization_agent.storage.db import utcnow


def _pre_gate_errors(parser_snapshot: RegistrySnapshot, requirement: ExtractionRequirement, min_coverage: float) -> list[str]:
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


def propose_requirement(
    parser_snapshot: RegistrySnapshot,
    requirement: ExtractionRequirement,
    min_coverage: float = 0.8,
) -> dict:
    from normalization_agent.storage.requirements import save_requirement

    payload = requirement.model_dump(mode="json") if isinstance(requirement, ExtractionRequirement) else requirement
    requirement = ExtractionRequirement.model_validate(payload).identified()
    errors = _pre_gate_errors(parser_snapshot, requirement, min_coverage)
    if errors:
        return {"ok": False, "error": "requirement_pre_gate_failed", "errors": errors}
    return save_requirement(requirement, parser_snapshot.version)


def _golden_errors(parser_snapshot: RegistrySnapshot, requirement: ExtractionRequirement) -> list[str]:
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


def accept_requirement(requirement_id: str, note: str = "") -> dict:
    return _transition(requirement_id, "evidence_validated", "accepted", note=note)


def implement_requirement(requirement_id: str, parser_snapshot: RegistrySnapshot, note: str = "") -> dict:
    from normalization_agent.storage.requirements import get_requirement
    current = get_requirement(requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    requirement = current["requirement"]
    if requirement.status != "accepted":
        return {"ok": False, "error": "invalid_requirement_transition", "status": requirement.status}
    parser = next((item for item in parser_snapshot.parsers if item.parser_id == requirement.parser_id), None)
    if parser is None:
        return {"ok": False, "error": "parser_not_found"}
    if parser_snapshot.version <= requirement.base_parser_release:
        return {"ok": False, "error": "new_parser_release_required"}
    contract = parser_output_contract(parser, parser_snapshot.version)
    output_fields = {field.name: field for field in contract.fields}
    output_field = output_fields.get(requirement.field)
    if output_field is None:
        return {"ok": False, "error": "required_field_not_in_output_contract"}
    expected = requirement.expected_contract
    if output_field.type != expected.type:
        return {"ok": False, "error": "output_contract_type_mismatch", "expected": expected.type, "actual": output_field.type}
    if not expected.nullable and output_field.nullable:
        return {"ok": False, "error": "output_contract_nullable_mismatch"}
    if expected.keep_raw:
        source_name = expected.source_capture[2:].split("/", 1)[0].replace("~1", "/").replace("~0", "~")
        if source_name not in output_fields:
            return {"ok": False, "error": "raw_capture_not_preserved", "source_capture": expected.source_capture}
    errors = _golden_errors(parser_snapshot, requirement)
    if errors:
        return {"ok": False, "error": "golden_tests_failed", "errors": errors}
    return _transition(requirement_id, "accepted", "implemented", parser_snapshot.version, note)


def regression_pass_requirement(requirement_id: str, parser_snapshot: RegistrySnapshot, note: str = "") -> dict:
    from normalization_agent.storage.requirements import get_requirement
    current = get_requirement(requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    requirement = current["requirement"]
    if requirement.status != "implemented" or requirement.parser_release != parser_snapshot.version:
        return {"ok": False, "error": "implemented_parser_release_required"}
    report = validate_snapshot(parser_snapshot)
    if not report["ok"]:
        return {"ok": False, "error": "parser_regression_failed", "issues": report["issues"]}
    errors = _golden_errors(parser_snapshot, requirement)
    if errors:
        return {"ok": False, "error": "golden_tests_failed", "errors": errors}
    return _transition(requirement_id, "implemented", "regression_passed", parser_snapshot.version, note)


def activate_requirement(requirement_id: str, parser_snapshot: RegistrySnapshot, note: str = "") -> dict:
    from normalization_agent.storage.requirements import get_requirement
    current = get_requirement(requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    requirement = current["requirement"]
    if requirement.status != "regression_passed":
        return {"ok": False, "error": "regression_passed_required"}
    if requirement.parser_release != parser_snapshot.version:
        return {"ok": False, "error": "active_parser_release_mismatch"}
    return _transition(requirement_id, "regression_passed", "active", parser_snapshot.version, note)


def revalidate_requirement(requirement_id: str, parser_snapshot: RegistrySnapshot, note: str = "") -> dict:
    from normalization_agent.storage.requirements import get_requirement
    current = get_requirement(requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    requirement = current["requirement"]
    if requirement.status != "active":
        return {"ok": False, "error": "active_requirement_required"}
    if requirement.parser_release == parser_snapshot.version:
        return {"ok": False, "error": "parser_release_not_stale"}
    return _transition(
        requirement_id,
        "active",
        "accepted",
        note=note or "Revalidation required by parser release drift",
    )


def reject_requirement(requirement_id: str, note: str) -> dict:
    if not note.strip():
        return {"ok": False, "error": "rejection_note_required"}
    from normalization_agent.storage.requirements import get_requirement
    current = get_requirement(requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    if current["requirement"].status == "active":
        return {"ok": False, "error": "active_requirement_cannot_be_rejected"}
    return _transition(requirement_id, current["requirement"].status, "rejected", note=note)


def _transition(
    requirement_id: str,
    expected: RequirementStatus,
    target: RequirementStatus,
    parser_release: int | None = None,
    note: str = "",
) -> dict:
    from normalization_agent.storage.requirements import get_requirement, update_requirement
    current = get_requirement(requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    requirement = current["requirement"]
    if requirement.status != expected:
        return {"ok": False, "error": "invalid_requirement_transition", "status": requirement.status, "expected": expected}
    event = RequirementTransition(
        from_status=requirement.status,
        to_status=target,
        at=utcnow(),
        parser_release=requirement.parser_release if parser_release is None else parser_release,
        note=note,
    )
    updated = requirement.model_copy(update={
        "status": target,
        "parser_release": requirement.parser_release if parser_release is None else parser_release,
        "revision": requirement.revision + 1,
        "history": [*requirement.history, event],
    })
    return update_requirement(updated)
