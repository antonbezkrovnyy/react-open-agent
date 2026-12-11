from parser_registry.domain.contracts import parser_output_contract
from parser_registry.engine import execute_parser
from parser_registry.domain import FieldSpec
from normalization_registry.tests.test_normalization import RAW, runtime_snapshot


def test_parser_execution_is_total_and_preserves_raw_on_reject():
    snapshot, normalization_snapshot = runtime_snapshot()
    parser = snapshot.parsers[0]
    parsed = execute_parser(snapshot, parser, RAW)
    assert parsed["ok"] is True
    assert parsed["status"] == "parsed"
    assert parsed["raw"] == RAW
    rejected = execute_parser(snapshot, parser, "Failed 22 host1")
    assert rejected["ok"] is False
    assert rejected["status"] == "rejected"
    assert rejected["raw"] == "Failed 22 host1"
    assert rejected["error"]


def test_output_contract_is_versioned_typed_and_evidence_backed():
    snapshot, normalization_snapshot = runtime_snapshot()
    parser = snapshot.parsers[0]
    contract = parser_output_contract(parser, snapshot.version)
    assert contract.parser_id == "test.auth"
    assert contract.family == "test"
    assert contract.parser_release == 0
    assert contract.outcomes == ["parsed", "rejected"]
    assert contract.evidence == 1
    assert {field.name for field in contract.fields} == {"event", "port", "host"}
    assert all(field.coverage == 1.0 for field in contract.fields)
    assert next(field for field in contract.fields if field.name == "port").type == "integer"
    assert all(not field.nullable for field in contract.fields)

    changed = parser.model_copy(update={
        "record_schema": [field.model_copy(update={"description": "Changed"}) for field in parser.record_schema],
    })
    assert parser_output_contract(changed, snapshot.version).schema_version != contract.schema_version
    assert parser_output_contract(parser, 2).parser_release == 2


def test_layered_rejection_returns_original_raw_not_intermediate_residual():
    from parser_registry.tests.test_layers import dag_snapshot

    snapshot = dag_snapshot()
    raw = '{"event":{"payload":"allowed"},"meta":{"format":"text"}}'
    result = execute_parser(snapshot, snapshot.parsers[0], raw)
    assert result["status"] == "rejected"
    assert result["failed_layer"] == "action"
    assert result["error"].startswith("no_match")
    assert result["raw"] == raw
    assert result["residual"] == "allowed"
    assert result["residual"] != result["raw"]


def test_output_contract_distinguishes_optional_nullable_and_coverage():
    snapshot, normalization_snapshot = runtime_snapshot()
    parser = snapshot.parsers[0]
    parser = parser.model_copy(update={
        "record_schema": [
            *parser.record_schema,
            FieldSpec(name="comment", source="$.comment", required=False, description="Optional comment"),
        ],
        "evidence": [
            *parser.evidence,
            parser.evidence[0].model_copy(update={"expected": {**parser.evidence[0].expected, "comment": None}}),
        ],
    })
    contract = parser_output_contract(parser, snapshot.version)
    comment = next(field for field in contract.fields if field.name == "comment")
    assert comment.required is False
    assert comment.nullable is True
    assert comment.coverage == 0.0
    assert contract.evidence == 2
    host = next(field for field in contract.fields if field.name == "host")
    assert host.required is True
    assert host.coverage == 1.0


def test_total_observation_covers_parsed_unknown_and_ambiguous():
    from parser_registry.engine import execute_observation

    snapshot, normalization_snapshot = runtime_snapshot()
    parsed = execute_observation(snapshot, RAW)
    assert parsed["status"] == "parsed"
    assert parsed["dispatch_status"] == "covered"
    assert parsed["raw"] == RAW
    assert parsed["captures"]["event"] == "Accepted"

    unknown = execute_observation(snapshot, "unrelated raw")
    assert unknown["status"] == "rejected"
    assert unknown["dispatch_status"] == "unknown"
    assert unknown["raw"] == "unrelated raw"
    assert unknown["error"] == "no_parser_matched"

    parser = snapshot.parsers[0]
    ambiguous_snapshot = snapshot.model_copy(update={
        "parsers": [parser, parser.model_copy(update={"parser_id": "test.other"})],
    })
    ambiguous = execute_observation(ambiguous_snapshot, RAW)
    assert ambiguous["status"] == "rejected"
    assert ambiguous["dispatch_status"] == "ambiguous"
    assert ambiguous["error"] == "multiple_parsers_matched"
    assert ambiguous["raw"] == RAW


def test_total_observation_handles_resource_rejection_from_multiple_parsers(monkeypatch):
    from parser_registry.engine import execute_observation

    snapshot, normalization_snapshot = runtime_snapshot()
    parser = snapshot.parsers[0]
    snapshot = snapshot.model_copy(update={
        "parsers": [parser, parser.model_copy(update={"parser_id": "test.other"})],
    })
    monkeypatch.setenv("PARSER_MAX_RAW_CHARS", "1")
    result = execute_observation(snapshot, RAW)
    assert result["status"] == "rejected"
    assert result["dispatch_status"] == "unknown"
    assert result["raw"] == RAW
    assert result["error"] == "no_parser_matched"
    assert result["diagnosis"]["error"] == "resource_limit:max_raw_chars"


def test_parser_execute_tool_uses_total_observation_contract(monkeypatch):
    from parser_registry.services import runtime as registry_storage
    from parser_registry.agent import tools as registry_tools

    snapshot, normalization_snapshot = runtime_snapshot()
    monkeypatch.setattr(registry_storage, "load_active", lambda: snapshot)
    parsed = registry_tools.execute.invoke({"raw": RAW})
    assert parsed["status"] == "parsed"
    assert parsed["dispatch_status"] == "covered"
    assert parsed["raw"] == RAW
    rejected = registry_tools.execute.invoke({"raw": "unrelated raw"})
    assert rejected["status"] == "rejected"
    assert rejected["dispatch_status"] == "unknown"
    assert rejected["raw"] == "unrelated raw"
    assert rejected["error"] == "no_parser_matched"
