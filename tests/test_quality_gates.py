from examples.cisco_registry import build_cisco_snapshot
from registry_runtime import build_snapshot, execute_grok, execute_parser, validate_snapshot
from registry_schemas import Atom, Composite, ParserDefinition, Stage


def test_strict_pri_boundaries():
    snapshot = build_cisco_snapshot()
    for value in ("0", "132", "191"):
        assert execute_grok(snapshot, "SYSLOG_PRI", value)["ok"] is True
    for value in ("192", "999", "-1", "abc"):
        assert execute_grok(snapshot, "SYSLOG_PRI", value)["ok"] is False


def test_catch_all_is_rejected_even_when_execution_matches():
    raw_text = Atom(name="RAW_TEXT", pattern=".+", positive_examples=["abc"], negative_examples=[""])
    composite = Composite(
        name="RAW_MESSAGE", pattern="%{RAW_TEXT:message}",
        positive_examples=["abc"], negative_examples=[""],
    )
    parser = ParserDefinition(
        parser_id="test.catchall",
        family="test",
        stages=[Stage(composite="RAW_MESSAGE")],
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
    first = Composite(
        name="FIRST", pattern="(?P<value>one)%{TEXT:body}",
        positive_examples=["onealpha"], negative_examples=["twoalpha"],
    )
    second = Composite(
        name="SECOND", pattern="%{TEXT:value}",
        positive_examples=["alpha"], negative_examples=["one"],
    )
    parser = ParserDefinition(
        parser_id="test.collision",
        family="test",
        stages=[
            Stage(composite="FIRST"),
            Stage(composite="SECOND", source="body"),
        ],
        required_fields=["value"],
        evidence=[{"raw": "onealpha", "expected": {}}],
        negative_evidence=["twoalpha"],
    )
    snapshot = build_snapshot(atoms=[text], composites=[first, second], parsers=[parser])
    result = execute_parser(snapshot, parser, "onealpha")
    assert result["ok"] is False
    assert result["error"].startswith("capture_collision:value")
    assert validate_snapshot(snapshot)["ok"] is False


def test_record_schema_and_layer_roles_are_complete():
    snapshot = build_cisco_snapshot()
    assert snapshot.family_descriptions
    for parser in snapshot.parsers:
        if parser.family == "ipssi":
            continue
        assert parser.description
        assert parser.stages[0].role == "envelope"
        if len(parser.stages) > 1:
            assert parser.stages[1].role == "payload"
        assert {field.name for field in parser.record_schema if field.required} == set(parser.required_fields)
        assert all(field.description for field in parser.record_schema)
        message_id = next(field for field in parser.record_schema if field.name == "asa_msg_id" or field.name == "msg_id")
        assert message_id.category == "static"
        assert message_id.value in {"106023", "106100"}
        for case in parser.evidence:
            assert set(parser.required_fields).issubset(case.expected)


def test_static_value_mismatch_is_rejected():
    snapshot = build_cisco_snapshot()
    parser = snapshot.parsers[0]
    schema = [field.model_copy(update={"value": "wrong"}) for field in parser.record_schema]
    invalid = parser.model_copy(update={"record_schema": schema})
    assert execute_parser(snapshot, invalid, parser.evidence[0].raw)["error"].startswith("static_field_mismatch")


def test_identity_and_json_object_stage():
    parser = ParserDefinition(
        parser_id="test.json",
        family="test",
        stages=[Stage(kind="identity"), Stage(kind="codec", codec="json", source="$input")],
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


def test_existing_parser_metadata_is_normalized():
    snapshot = build_cisco_snapshot()
    stripped = snapshot.model_copy(update={
        "parsers": [parser.model_copy(update={"record_schema": []}) for parser in snapshot.parsers],
    })
    rebuilt = build_snapshot(stripped)
    assert all(parser.record_schema for parser in rebuilt.parsers)
    assert all(field.description for parser in rebuilt.parsers for field in parser.record_schema)


def test_history_does_not_downgrade_expected_values():
    from registry_runtime import merge_parser_evidence
    snapshot = build_cisco_snapshot()
    parser = snapshot.parsers[0]
    previous = parser.model_copy(update={
        "evidence": [parser.evidence[0].model_copy(update={"expected": {}})],
    })
    expected = execute_parser(snapshot, parser, parser.evidence[0].raw)["captures"]
    current = parser.model_copy(update={
        "evidence": [parser.evidence[0].model_copy(update={
            "expected": {name: expected[name] for name in parser.required_fields},
        })],
    })
    merged = merge_parser_evidence(previous, current)
    assert set(parser.required_fields).issubset(merged.evidence[0].expected)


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
