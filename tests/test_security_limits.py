from parser_registry.engine import pipeline
from parser_registry.engine import build_snapshot, execute_parser, probe_json
from parser_registry.domain import Composite, EvidenceCase, FieldSpec, Literal, ParserDefinition, make_layer


def minimal_snapshot():
    return build_snapshot(
        literals=[Literal(
            name="ACTION",
            values=["denied"],
            description="Exact action",
            negative_examples=["allow"],
        )],
        composites=[Composite(
            name="ACTION_VALUE",
            syntax="regex",
            pattern="%{ACTION:action}",
            description="Action capture",
            positive_examples=["denied"],
            negative_examples=["allow"],
        )],
        parsers=[ParserDefinition(
            parser_id="test.security",
            family="test",
            layers=[make_layer(id="root", composite="ACTION_VALUE")],
            required_fields=["action"],
            record_schema=[FieldSpec(name="action", source="$.action", description="Action")],
            evidence=[EvidenceCase(raw="denied", expected={"action": "denied"})],
            negative_evidence=["allow"],
            description="Minimal security test parser",
        )],
        family_descriptions={"test": "Security tests"},
    )


def test_raw_size_limit_is_explicit(monkeypatch):
    snapshot = minimal_snapshot()
    monkeypatch.setenv("PARSER_MAX_RAW_CHARS", "4")
    result = execute_parser(snapshot, snapshot.parsers[0], "denied")
    assert result["ok"] is False
    assert result["error"] == "resource_limit:max_raw_chars"
    assert result["failed_layer"] is None


def test_json_depth_and_field_limits_are_enforced():
    nested = '{"a":' * 65 + '1' + '}' * 65
    result = pipeline.parse_json(nested, {})
    assert result["ok"] is False
    assert result["error"] == "resource_limit:max_json_depth"
    probe = probe_json(nested)
    assert probe["ok"] is False
    assert probe["error"] == "resource_limit:max_json_depth"

    fields = pipeline.parse_json('{"a":1,"b":2}', {"max_fields": 1})
    assert fields["ok"] is False
    assert fields["error"] == "resource_limit:max_json_fields"
    invalid = pipeline.parse_json('{"a":1}', {"max_depth": True})
    assert invalid["error"] == "invalid_json_resource_limits"
