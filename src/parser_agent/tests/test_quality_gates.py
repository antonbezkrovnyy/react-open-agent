import pytest

from tests.examples.cisco_registry import build_cisco_snapshot
from parser_agent.engine import atom_pattern_issues, build_snapshot, execute_component, execute_parser, valid_timestamp, validate_snapshot
from parser_agent.domain import Atom, Composite, EvidenceCase, FieldSpec, Literal, ParserDefinition, RegistrySnapshot, SourceRef, make_layer


def test_invalid_field_source_reports_accepted_grammar():
    from parser_agent.engine.validate import field_contract_issues

    parser = ParserDefinition(
        parser_id="custom.event",
        family="custom",
        layers=[make_layer(id="root", composite="ROOT")],
        required_fields=["action"],
        record_schema=[FieldSpec(name="action", source="raw.action", description="Action")],
        evidence=[EvidenceCase(raw="x", expected={"action": "x"})],
        negative_evidence=["y"],
        description="Custom event",
    )
    snapshot = RegistrySnapshot(
        version=1,
        family_descriptions={"custom": "Custom events"},
        literals=[Literal(name="ACTION", values=["x"], negative_examples=["y"], description="Action")],
        composites=[Composite(name="ROOT", pattern="%{ACTION:action}", dependencies={"ACTION": "hash"}, positive_examples=["x"], negative_examples=["y"], description="Root")],
        parsers=[parser],
    )
    issue = next(item for item in field_contract_issues(snapshot, parser) if item["kind"] == "invalid_field_source")
    assert issue["source"] == "raw.action"
    assert issue["expected"] == ["$raw", "$raw.<capture>", "$.<capture>"]


def test_component_taxonomy_rejects_static_and_composite_atoms():
    static = Atom(name="FIRST_HIT", pattern="first hit", positive_examples=["first hit"], negative_examples=["last hit"])
    timestamp = Atom(
        name="BSD_DATETIME",
        pattern="(?:Jan|Feb) +[0-9]{2}",
        positive_examples=["Feb 12"],
        negative_examples=["12 Feb"],
    )
    reference = Atom(name="BAD_REF", pattern="%{DAY}", positive_examples=["12"], negative_examples=["x"])
    assert atom_pattern_issues(static)[0]["error"] == "static_atom_should_be_literal"
    assert atom_pattern_issues(timestamp)[0]["error"] == "composite_atom_pattern"
    assert any(issue["error"] == "atom_contains_component_reference" for issue in atom_pattern_issues(reference))


def test_timestamp_requires_real_calendar_value():
    assert valid_timestamp("Feb 12 2023 13:00:30") is True
    assert valid_timestamp("Feb 29 13:00:30") is True
    assert valid_timestamp("2024-02-29T23:59:59Z") is True
    assert valid_timestamp("Feb 99 2023 99:99:99") is False
    assert valid_timestamp("Feb 29 2023 13:00:30") is False
    assert valid_timestamp("Feb 30 2024 13:00:30") is False


@pytest.mark.acceptance
def test_strict_pri_boundaries():
    snapshot = build_cisco_snapshot()
    for value in ("0", "132", "191"):
        assert execute_component(snapshot, "SYSLOG_PRI", value)["ok"] is True
    for value in ("192", "999", "-1", "abc"):
        assert execute_component(snapshot, "SYSLOG_PRI", value)["ok"] is False


def test_catch_all_is_rejected_even_when_execution_matches():
    raw_text = Atom(name="RAW_TEXT", pattern=".+", positive_examples=["abc"], negative_examples=[""])
    composite = Composite(
        name="RAW_MESSAGE", pattern="%{RAW_TEXT:message}",
        positive_examples=["abc"], negative_examples=[""],
    )
    parser = ParserDefinition(
        parser_id="test.catchall",
        family="test",
        layers=[make_layer(id="root", composite="RAW_MESSAGE")],
        required_fields=["message"],
        evidence=[{"raw": "abc", "expected": {"message": "abc"}}],
        negative_evidence=[""],
    )
    snapshot = build_snapshot(atoms=[raw_text], composites=[composite], parsers=[parser])
    assert execute_parser(snapshot, parser, "abc")["ok"] is True
    report = validate_snapshot(snapshot)
    assert report["ok"] is False
    assert any(issue["kind"] == "catch_all" for issue in report["issues"])


def test_capture_collision_stops_execution():
    text = Atom(name="TEXT", pattern="[A-Za-z]+", positive_examples=["alpha"], negative_examples=["123"])
    one = Literal(name="ONE", values=["one"], negative_examples=["two"], description="Static marker")
    first = Composite(
        name="FIRST", pattern="%{ONE:value}%{TEXT:body}",
        positive_examples=["onealpha"], negative_examples=["twoalpha"],
    )
    second = Composite(
        name="SECOND", pattern="%{TEXT:value}",
        positive_examples=["alpha"], negative_examples=["one"],
    )
    parser = ParserDefinition(
        parser_id="test.collision",
        family="test",
        layers=[
            make_layer(id="first", composite="FIRST"),
            make_layer(id="second", composite="SECOND", source=SourceRef(layer="first", path="/body")),
        ],
        required_fields=["value"],
        evidence=[{"raw": "onealpha", "expected": {"value": ""}}],
        negative_evidence=["twoalpha"],
    )
    snapshot = build_snapshot(literals=[one], atoms=[text], composites=[first, second], parsers=[parser])
    result = execute_parser(snapshot, parser, "onealpha")
    assert result["ok"] is False
    assert result["error"].startswith("capture_collision:value")
    assert validate_snapshot(snapshot)["ok"] is False


@pytest.mark.acceptance
def test_record_schema_and_layer_roles_are_complete():
    snapshot = build_cisco_snapshot()
    assert snapshot.family_descriptions
    for parser in snapshot.parsers:
        if parser.family == "ipssi":
            continue
        assert parser.description
        assert parser.layers
        assert {field.name for field in parser.record_schema if field.required} == set(parser.required_fields)
        assert all(field.description for field in parser.record_schema)
        message_id = next(field for field in parser.record_schema if field.name == "asa_msg_id" or field.name == "msg_id")
        assert message_id.category == "static"
        assert message_id.value in {"106023", "106100"}
        for case in parser.evidence:
            assert set(parser.required_fields).issubset(case.expected)


@pytest.mark.acceptance
def test_static_value_mismatch_is_rejected():
    snapshot = build_cisco_snapshot()
    parser = snapshot.parsers[0]
    schema = [field.model_copy(update={"value": "wrong"}) for field in parser.record_schema]
    invalid = parser.model_copy(update={"record_schema": schema})
    assert execute_parser(snapshot, invalid, parser.evidence[0].raw)["error"].startswith("static_field_mismatch")


def test_json_object_layer():
    parser = ParserDefinition(
        parser_id="test.json",
        family="test",
        layers=[make_layer(id="json", kind="codec", codec="json")],
        required_fields=["user"],
        evidence=[{"raw": '{"user":"alice"}', "expected": {"user": "alice"}}],
        negative_evidence=["not json"],
    )
    snapshot = build_snapshot(parsers=[parser])
    result = execute_parser(snapshot, parser, '{"user":"alice"}')
    assert result["ok"] is True
    assert result["captures"] == {"user": "alice"}
    assert execute_parser(snapshot, parser, "not json")["ok"] is False
    assert validate_snapshot(snapshot)["ok"] is True


@pytest.mark.acceptance
def test_existing_parser_metadata_is_normalized():
    snapshot = build_cisco_snapshot()
    stripped = snapshot.model_copy(update={
        "parsers": [parser.model_copy(update={"record_schema": []}) for parser in snapshot.parsers],
    })
    rebuilt = build_snapshot(stripped)
    assert all(parser.record_schema for parser in rebuilt.parsers)
    assert all(field.description for parser in rebuilt.parsers for field in parser.record_schema)


@pytest.mark.acceptance
def test_current_expected_replaces_partial_history():
    from parser_agent.engine import merge_parser_evidence
    snapshot = build_cisco_snapshot()
    parser = snapshot.parsers[0]
    expected = execute_parser(snapshot, parser, parser.evidence[0].raw)["captures"]
    partial = {name: expected[name] for name in parser.required_fields[:1]}
    previous = parser.model_copy(update={
        "evidence": [parser.evidence[0].model_copy(update={"expected": partial})],
    })
    current = parser.model_copy(update={
        "evidence": [parser.evidence[0].model_copy(update={
            "expected": {name: expected[name] for name in parser.required_fields},
        })],
    })
    merged = merge_parser_evidence(previous, current)
    assert set(parser.required_fields).issubset(merged.evidence[0].expected)


@pytest.mark.acceptance
def test_current_evidence_replaces_stale_expected_and_negative_assertions():
    from parser_agent.engine import merge_parser_evidence

    snapshot = build_cisco_snapshot()
    parser = snapshot.parsers[0]
    pinned = parser.evidence[0]
    previous = parser.model_copy(update={
        "evidence": [pinned.model_copy(update={"expected": {"stale": "old", "value": "old"}})],
        "negative_evidence": ["stale negative", "kept negative"],
    })
    current = parser.model_copy(update={
        "evidence": [pinned.model_copy(update={"expected": {"value": "new"}})],
        "negative_evidence": ["kept negative", "fresh negative"],
    })
    merged = merge_parser_evidence(previous, current)
    assert merged.evidence[0].expected == {"value": "new"}
    assert merged.negative_evidence == ["kept negative", "fresh negative"]


@pytest.mark.acceptance
def test_every_parser_has_sibling_near_miss():
    snapshot = build_cisco_snapshot()
    for parser in snapshot.parsers:
        siblings = {
            case.raw
            for other in snapshot.parsers
            if other.parser_id != parser.parser_id
            for case in other.evidence
        }
        assert siblings.intersection(parser.negative_evidence), parser.parser_id


def timestamp_snapshot():
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return build_snapshot(
        literals=[
            Literal(name="MONTH", values=months, description="English month", negative_examples=["Foo"]),
            Literal(name="SPACE", values=[" "], description="Single space", negative_examples=["\t"]),
        ],
        atoms=[
            Atom(name="DAY", pattern="(?:0?[1-9]|[12][0-9]|3[01])", description="Calendar day", positive_examples=["12"], negative_examples=["32"]),
            Atom(name="YEAR", pattern="[0-9]{4}", description="Four-digit year", positive_examples=["2023"], negative_examples=["23"]),
            Atom(name="TIME", pattern="(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]", description="Clock time", positive_examples=["13:00:30"], negative_examples=["99:99:99"]),
        ],
        composites=[
            Composite(
                name="BSD_DATETIME",
                pattern="%{MONTH}%{SPACE}%{DAY}%{SPACE}%{YEAR}%{SPACE}%{TIME}",
                description="BSD datetime components",
                positive_examples=["Feb 12 2023 13:00:30"],
                negative_examples=["Feb 99 2023 13:00:30"],
            ),
            Composite(
                name="TIMESTAMP_ROOT",
                pattern="%{BSD_DATETIME:timestamp}",
                description="Timestamp capture",
                positive_examples=["Feb 12 2023 13:00:30"],
                negative_examples=["not a date"],
            ),
        ],
        parsers=[ParserDefinition(
            parser_id="test.timestamp",
            family="test",
            layers=[make_layer(id="root", composite="TIMESTAMP_ROOT")],
            required_fields=["timestamp"],
            record_schema=[FieldSpec(name="timestamp", source="$raw.timestamp", type="timestamp", description="Observed datetime")],
            evidence=[EvidenceCase(raw="Feb 12 2023 13:00:30", expected={"timestamp": "Feb 12 2023 13:00:30"})],
            negative_evidence=["Feb 99 2023 13:00:30"],
            description="Timestamp semantic fixture",
        )],
        family_descriptions={"test": "Timestamp fixtures"},
    )


def test_invalid_calendar_evidence_breaks_semantic_scope():
    snapshot = timestamp_snapshot()
    assert validate_snapshot(snapshot)["ok"] is True
    parser = snapshot.parsers[0]
    invalid = parser.model_copy(update={
        "evidence": [EvidenceCase(raw="Feb 29 2023 13:00:30", expected={"timestamp": "Feb 29 2023 13:00:30"})],
    })
    report = validate_snapshot(snapshot.model_copy(update={"parsers": [invalid]}))
    assert report["ok"] is False
    assert report["scopes"]["semantic"]["ok"] is False
    assert any(issue["kind"] == "semantic" for issue in report["issues"])
