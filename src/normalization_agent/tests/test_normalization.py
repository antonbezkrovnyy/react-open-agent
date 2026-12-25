import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.examples.solaris_normalization import (
    ACCEPTED,
    FAILED,
    build_solaris_normalization_snapshot,
    solaris_release,
)
from normalization_agent.engine.normalize import normalize, renormalize, run_transform
from normalization_agent.engine.transforms import (
    TransformError,
    bsd_timestamp_no_year_v1,
    lowercase_v1,
    timestamp_parts_v1,
)
from normalization_agent.engine.validate import validate_normalization
from parser_agent.domain.models.contracts import parser_output_contract
from normalization_agent.domain.models.errors import explain_error
from normalization_agent.domain.models.registry import (
    ComponentBinding,
    Condition,
    EvidenceCase,
    FieldDefinition,
    LookupDefinition,
    NormalizationComponent,
    NormalizationContext,
    NormalizationDefinition,
    NormalizationSnapshot,
    Rule,
    TransformDefinition,
    TransformExample,
    TransformNegativeExample,
)
from parser_agent.engine import build_snapshot, component_validation_issues, dispatch, validate_snapshot
from parser_agent.domain import Atom, Composite, FieldSpec, Literal, ParserDefinition, make_layer


RAW = "Accepted 22 host1"
CONTEXT = NormalizationContext(reference_time="2026-12-04T12:00:00+03:00", timezone="Europe/Moscow")


def definitions(on_unknown="error"):
    fields = [
        FieldDefinition(name="event", type="string", description="Observed event word"),
        FieldDefinition(name="outcome", type="string", description="Authentication outcome", allowed_values=["success", "failure", "unknown"]),
        FieldDefinition(name="auth_method", type="string", description="Authentication method"),
        FieldDefinition(name="source_port", type="integer", description="Peer source port"),
        FieldDefinition(name="parser_id", type="string", description="Parser that proved the context"),
    ]
    rules = [
        Rule(name="event_direct", field="event", source="capture:$.event"),
        Rule(name="outcome_lookup", field="outcome", source="lookup:auth_result_words:$.event"),
        Rule(name="method_constant", field="auth_method", source="const:publickey"),
        Rule(name="port_computed", field="source_port", source="transform:to_integer:$.port"),
        Rule(name="parser_metadata", field="parser_id", source="meta:parser_id"),
    ]
    parser = ParserDefinition(
        parser_id="test.auth",
        family="test",
        layers=[make_layer(id="root", composite="AUTH_LINE")],
        required_fields=["event", "port", "host"],
        record_schema=[
            FieldSpec(name="event", source="$.event", description="Event word"),
            FieldSpec(name="port", source="$.port", type="integer", description="Port"),
            FieldSpec(name="host", source="$.host", description="Host"),
        ],
        evidence=[{"raw": RAW, "expected": {"event": "Accepted", "port": "22", "host": "host1"}}],
        negative_evidence=["Failed 22 host1"],
        description="Normalization runtime fixture",
    )
    return dict(
        literals=[
            Literal(name="ACTION", values=["Accepted"], negative_examples=["Failed"], description="Action"),
            Literal(name="SP", values=[" "], negative_examples=["\t"], description="Space"),
            Literal(name="HOST", values=["host1"], negative_examples=["host2"], description="Host"),
        ],
        atoms=[Atom(name="PORT", pattern=r"[0-9]{1,5}", positive_examples=["22"], negative_examples=["many"], description="Port")],
        composites=[Composite(
            name="AUTH_LINE",
            pattern="%{ACTION:event}%{SP}%{PORT:port}%{SP}%{HOST:host}",
            positive_examples=[RAW],
            negative_examples=["Failed 22 host1"],
            description="Authentication line",
        )],
        parsers=[parser],
        family_descriptions={"test": "Normalization tests"},
        normalization_fields=fields,
        lookups=[LookupDefinition(
            name="auth_result_words",
            description="Event words to outcomes",
            entries={"Accepted": "success"},
            on_unknown=on_unknown,
        )],
        transforms=[TransformDefinition(
            name="to_integer",
            description="Decimal string to integer",
            input_type="string",
            output_type="integer",
            implementation="to_integer_v1",
            positive_examples=[TransformExample(input="22", expected=22)],
            negative_examples=[TransformNegativeExample(input="many", error="invalid_integer")],
        )],
        normalization_profiles=[NormalizationDefinition(
            parser_id="test.auth",
            parser_release=0,
            parser_schema_version=parser_output_contract(parser, 0).schema_version,
            rules=rules,
            required_fields=[field.name for field in fields],
            allowed_fields=[field.name for field in fields],
            evidence=[EvidenceCase(raw=RAW, expected={
                "event": "Accepted",
                "outcome": "success",
                "auth_method": "publickey",
                "source_port": 22,
                "parser_id": "test.auth",
            })],
            negative_evidence=["Failed 22 host1"],
        )],
    )


def runtime_snapshot(on_unknown="error"):
    data = definitions(on_unknown)
    parser_snapshot = build_snapshot(**{
        key: data[key]
        for key in ("literals", "atoms", "composites", "parsers", "family_descriptions")
    })
    normalization_snapshot = NormalizationSnapshot(**{
        key: data[key]
        for key in ("normalization_fields", "lookups", "transforms", "normalization_profiles")
    }).identified()
    return parser_snapshot, normalization_snapshot


def test_all_source_kinds_preserve_values_lineage_and_unused_captures():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    result = normalize(parser_snapshot, normalization_snapshot, "test.auth", RAW)
    assert result.ok is True
    assert result.normalized == {
        "event": "Accepted",
        "outcome": "success",
        "auth_method": "publickey",
        "source_port": 22,
        "parser_id": "test.auth",
    }
    assert result.captures == {"event": "Accepted", "port": "22", "host": "host1"}
    assert result.unused_captures == {"host": "host1"}
    assert result.raw == RAW
    lineage = {item.field: item for item in result.lineage}
    assert lineage["event"].source_values == {"$.event": "Accepted"}
    assert lineage["outcome"].lookup == "auth_result_words"
    assert lineage["source_port"].transform == "to_integer"
    assert lineage["source_port"].input_type == "string"
    assert lineage["source_port"].output_type == "integer"
    assert lineage["source_port"].coercion == "coerce_type"
    assert lineage["parser_id"].source_kind == "parser"
    assert all(item.evidence == [RAW] for item in result.lineage)
    assert renormalize(parser_snapshot, normalization_snapshot, result) == result
    assert normalize(parser_snapshot, normalization_snapshot, "test.auth", RAW, captures=result.captures, trace=result.parser_trace) == result


def test_parser_context_and_supplied_captures_cannot_be_forged():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    forged = normalize(parser_snapshot, normalization_snapshot, "test.auth", RAW, captures={"event": "Failed"})
    assert forged.ok is False
    assert forged.errors == ["captures_parser_mismatch"]
    wrong_parser = normalize(parser_snapshot, normalization_snapshot, "test.auth", "Failed 22 host1")
    assert wrong_parser.ok is False
    assert wrong_parser.errors[0].split(":", 1)[0] == "parser_context_not_proven"

    valid = normalize(parser_snapshot, normalization_snapshot, "test.auth", RAW)
    wrong_trace = normalize(
        parser_snapshot,
        normalization_snapshot,
        "test.auth",
        RAW,
        captures=valid.captures,
        trace=[{"event": "forged"}],
    )
    assert wrong_trace.ok is False
    assert wrong_trace.errors == ["parser_trace_mismatch"]


def test_supplied_captures_require_strict_types_not_python_bool_int_equality():
    from tests.parser_support import dag_snapshot

    parser_snapshot = dag_snapshot()
    parser = parser_snapshot.parsers[0]
    raw = '{"event":{"payload":"denied"},"meta":{"format":"text"},"flag":true}'
    normalization_snapshot = NormalizationSnapshot(
        normalization_fields=[FieldDefinition(name="action", type="string", description="Extracted action")],
        normalization_profiles=[NormalizationDefinition(
            parser_id=parser.parser_id,
            parser_release=parser_snapshot.version,
            parser_schema_version=parser_output_contract(parser, parser_snapshot.version).schema_version,
            rules=[Rule(name="action_direct", field="action", source="capture:$.action")],
            evidence=[EvidenceCase(raw=raw, expected={"action": "denied"})],
        )],
    )
    proven = normalize(parser_snapshot, normalization_snapshot, parser.parser_id, raw)
    assert proven.ok is True
    assert proven.captures["flag"] is True
    forged = normalize(
        parser_snapshot,
        normalization_snapshot,
        parser.parser_id,
        raw,
        captures={**proven.captures, "flag": 1},
    )
    assert forged.ok is False
    assert forged.errors == ["captures_parser_mismatch"]


@pytest.mark.parametrize("policy,expected", [("unknown", "unknown"), ("passthrough", "Accepted")])
def test_lookup_unknown_policies(policy, expected):
    parser_snapshot, normalization_snapshot = runtime_snapshot(policy)
    normalization_snapshot = normalization_snapshot.model_copy(update={
        "normalization_fields": [field.model_copy(update={"allowed_values": None}) if field.name == "outcome" else field for field in normalization_snapshot.normalization_fields],
        "lookups": [LookupDefinition(name="auth_result_words", description="Outcomes", entries={"Failed": "failure"}, on_unknown=policy)],
    })
    result = normalize(parser_snapshot, normalization_snapshot, "test.auth", RAW)
    assert result.ok is True
    assert result.normalized["outcome"] == expected


def test_lookup_unknown_error_is_explicit():
    parser_snapshot, normalization_snapshot = runtime_snapshot("error")
    normalization_snapshot = normalization_snapshot.model_copy(update={
        "lookups": [LookupDefinition(name="auth_result_words", description="Outcomes", entries={"Failed": "failure"}, on_unknown="error")],
    })
    result = normalize(parser_snapshot, normalization_snapshot, "test.auth", RAW)
    assert result.ok is False
    assert "outcome_lookup:lookup_unknown:auth_result_words:Accepted" in result.errors


def test_missing_source_type_conflict_and_allowed_fields_are_errors():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]
    missing = profile.model_copy(update={
        "rules": [*profile.rules, Rule(name="missing", field="event", source="capture:$.missing")],
    })
    candidate = normalization_snapshot.model_copy(update={"normalization_profiles": [missing]})
    assert any(error.startswith("missing:missing_source_path") for error in normalize(parser_snapshot, candidate, "test.auth", RAW).errors)

    wrong_type = normalization_snapshot.model_copy(update={
        "normalization_fields": [field.model_copy(update={"type": "integer"}) if field.name == "event" else field for field in normalization_snapshot.normalization_fields],
    })
    assert "event_direct:invalid_field_type:expected=integer" in normalize(parser_snapshot, wrong_type, "test.auth", RAW).errors

    forbidden = profile.model_copy(update={"allowed_fields": ["event"]})
    candidate = normalization_snapshot.model_copy(update={"normalization_profiles": [forbidden]})
    assert "forbidden_normalized_field:outcome" in normalize(parser_snapshot, candidate, "test.auth", RAW).errors


def test_rule_conflicts_and_deterministic_priority():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]
    conflicting = [
        Rule(name="z_high", field="auth_method", source="const:password", priority=10),
        Rule(name="a_low", field="auth_method", source="const:publickey", priority=1),
    ]
    candidate = profile.model_copy(update={"rules": conflicting, "required_fields": [], "allowed_fields": []})
    errored = normalization_snapshot.model_copy(update={"normalization_profiles": [candidate]})
    assert "field_conflict:auth_method:a_low" in normalize(parser_snapshot, errored, "test.auth", RAW).errors
    first = candidate.model_copy(update={"conflict_policy": "first_wins"})
    result = normalize(parser_snapshot, normalization_snapshot.model_copy(update={"normalization_profiles": [first]}), "test.auth", RAW)
    assert result.normalized["auth_method"] == "password"
    last = candidate.model_copy(update={"conflict_policy": "last_wins"})
    result = normalize(parser_snapshot, normalization_snapshot.model_copy(update={"normalization_profiles": [last]}), "test.auth", RAW)
    assert result.normalized["auth_method"] == "publickey"


def test_conditions_and_required_fields():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]
    conditional = Rule(
        name="conditional_method",
        field="auth_method",
        source="const:password",
        conditions=[Condition(field="$.event", equals="Failed")],
    )
    candidate = profile.model_copy(update={"rules": [conditional], "required_fields": ["auth_method"], "allowed_fields": []})
    result = normalize(parser_snapshot, normalization_snapshot.model_copy(update={"normalization_profiles": [candidate]}), "test.auth", RAW)
    assert result.normalized == {}
    assert result.errors == ["missing_required_normalized_field:auth_method"]


def test_positive_negative_evidence_and_no_not_in_raw_rule():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    assert validate_normalization(parser_snapshot, normalization_snapshot) == []
    profile = normalization_snapshot.normalization_profiles[0]
    wrong = profile.model_copy(update={
        "evidence": [profile.evidence[0].model_copy(update={"expected": {**profile.evidence[0].expected, "outcome": "failure"}})],
        "negative_evidence": [RAW],
    })
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={"normalization_profiles": [wrong]}))
    kinds = {issue["error"] for issue in issues}
    assert "normalized_value_mismatch" in kinds
    assert "normalization_negative_evidence" in kinds
    assert "not_in_raw" not in kinds


def test_validation_error_codes_resolve_recovery():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    field = normalization_snapshot.normalization_fields[0]
    lookup = normalization_snapshot.lookups[0]
    transform = normalization_snapshot.transforms[0]
    component = NormalizationComponent(
        name="duplicate_context",
        description="Duplicate fixture context",
        inputs=["event"],
        rules=[Rule(name="event_value", field="event", source="capture:$.event")],
    ).identified()

    def assert_recovery(code):
        spec = explain_error(code)
        assert spec is not None and spec.recovery

    duplicates = normalization_snapshot.model_copy(update={
        "normalization_fields": [field, field],
        "lookups": [lookup, lookup],
        "transforms": [transform, transform],
        "normalization_components": [component, component],
    })
    issues = validate_normalization(parser_snapshot, duplicates)
    for code in (
        "duplicate_normalization_fields",
        "duplicate_lookups",
        "duplicate_transforms",
        "duplicate_normalization_components",
    ):
        assert code in {issue["error"] for issue in issues}
        assert_recovery(code)

    alias = field.model_copy(update={"aliases": ["event"]})
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "normalization_fields": [alias],
    }))
    assert any(issue["error"] == "field_alias_conflict" for issue in issues)
    assert_recovery("field_alias_conflict")

    bad_positive = transform.model_copy(update={
        "positive_examples": [TransformExample(input="many", expected=22)],
    })
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "transforms": [bad_positive],
    }))
    assert any(issue["error"] == "transform_positive_evidence" for issue in issues)
    assert_recovery("transform_positive_evidence")

    bad_negative = transform.model_copy(update={
        "negative_examples": [TransformNegativeExample(input="22", error="invalid_integer")],
    })
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "transforms": [bad_negative],
    }))
    assert any(issue["error"] == "transform_negative_evidence" for issue in issues)
    assert_recovery("transform_negative_evidence")

    profile = normalization_snapshot.normalization_profiles[0]
    required = profile.model_copy(update={"required_fields": ["missing"]})
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "normalization_profiles": [required],
    }))
    assert any(issue["error"] == "required_field_has_no_mapping" for issue in issues)
    assert_recovery("required_field_has_no_mapping")

    bad_evidence = profile.model_copy(update={
        "evidence": [EvidenceCase(raw="not a matching record", expected={})],
    })
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "normalization_profiles": [bad_evidence],
    }))
    assert any(issue["error"] == "normalization_positive_evidence" for issue in issues)
    assert_recovery("normalization_positive_evidence")

    accepted_negative = profile.model_copy(update={"negative_evidence": [RAW]})
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "normalization_profiles": [accepted_negative],
    }))
    assert any(issue["error"] == "normalization_negative_evidence" for issue in issues)
    assert_recovery("normalization_negative_evidence")


def test_release_validation_negative_error_emitters(monkeypatch):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]

    missing_parser = profile.model_copy(update={"parser_id": "test.missing"})
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "normalization_profiles": [missing_parser],
    }))
    assert any(issue["error"] == "normalization_parser_not_found" for issue in issues)

    unknown_allowed = profile.model_copy(update={"allowed_fields": ["missing"]})
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "normalization_profiles": [unknown_allowed],
    }))
    assert any(issue["error"] == "unknown_allowed_field" for issue in issues)

    outcome = next(field for field in normalization_snapshot.normalization_fields if field.name == "outcome")
    mistyped = normalization_snapshot.model_copy(update={
        "normalization_fields": [outcome.model_copy(update={"allowed_values": [1]})],
    })
    issues = validate_normalization(parser_snapshot, mistyped)
    assert any(issue["error"] == "allowed_values_type_mismatch" for issue in issues)

    transform = normalization_snapshot.transforms[0].model_copy(update={
        "negative_examples": [TransformNegativeExample(input="many", error="invalid_ip")],
    })
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "transforms": [transform],
    }))
    assert any(issue["error"] == "transform_negative_error_mismatch" for issue in issues)

    no_evidence = profile.model_copy(update={
        "evidence": [EvidenceCase(raw=RAW, expected={}, exact=False)],
    })
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={
        "normalization_profiles": [no_evidence],
    }))
    assert any(issue["error"] == "missing_normalized_evidence" for issue in issues)

    expected = dict(profile.evidence[0].expected)
    monkeypatch.setattr(
        "normalization_agent.engine.validate.normalize",
        lambda *args, **kwargs: SimpleNamespace(ok=True, normalized=expected, lineage=[], errors=[]),
    )
    without_negative = normalization_snapshot.model_copy(update={
        "normalization_profiles": [profile.model_copy(update={"negative_evidence": []})],
    })
    issues = validate_normalization(parser_snapshot, without_negative)
    assert issues and {issue["error"] for issue in issues} == {"missing_lineage"}


def test_unregistered_transform_and_invalid_examples_block_validation():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    transform = normalization_snapshot.transforms[0]
    invalid = transform.model_copy(update={"implementation": "model_supplied_python"})
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={"transforms": [invalid]}))
    assert any(issue["error"] == "unsupported_transform" for issue in issues)
    invalid = transform.model_copy(update={
        "positive_examples": [TransformExample(input="22", expected=23)],
        "negative_examples": [TransformNegativeExample(input="22", error="invalid_integer")],
    })
    issues = validate_normalization(parser_snapshot, normalization_snapshot.model_copy(update={"transforms": [invalid]}))
    assert {issue["error"] for issue in issues} >= {"transform_positive_mismatch", "transform_negative_evidence"}


def split_slash_first_definition():
    return TransformDefinition(
        name="split_slash_first",
        description="Return the first slash-delimited segment without changing its contents",
        input_type="string",
        output_type="string",
        implementation="split_slash_first_v1",
        positive_examples=[
            TransformExample(input="alpha/beta/gamma", expected="alpha"),
            TransformExample(input="alpha", expected="alpha"),
            TransformExample(input="", expected=""),
            TransformExample(input="not-an-ip/port", expected="not-an-ip"),
            TransformExample(input="/leading/slash", expected=""),
            TransformExample(input=" alpha /beta", expected=" alpha "),
        ],
        negative_examples=[
            TransformNegativeExample(input=17, error="invalid_field_type:expected=string"),
            TransformNegativeExample(input=None, error="invalid_field_type:expected=string"),
        ],
    )


def iso_datetime_definition():
    return TransformDefinition(
        name="iso_datetime",
        description="Parse ISO 8601 with explicit offset preservation and contextual naive timezone",
        input_type="string",
        output_type="timestamp",
        implementation="iso_datetime_v1",
        positive_examples=[
            TransformExample(input="2026-12-18T12:34:56Z", expected="2026-12-18T12:34:56+00:00"),
            TransformExample(input="2026-12-18T12:34:56+05:30", expected="2026-12-18T12:34:56+05:30"),
            TransformExample(
                input="2026-12-18T12:34:56",
                expected="2026-12-18T12:34:56+03:00",
                context=NormalizationContext(timezone="Europe/Moscow"),
            ),
            TransformExample(
                input="2026-12-18T12:34:56-04:00",
                expected="2026-12-18T12:34:56-04:00",
                context=NormalizationContext(timezone="Not/AZone"),
            ),
        ],
        negative_examples=[
            TransformNegativeExample(input="2026-12-18T12:34:56", error="timestamp_requires_timezone"),
            TransformNegativeExample(
                input="2026-12-18T12:34:56",
                error="timestamp_requires_timezone",
                context=NormalizationContext(timezone=""),
            ),
            TransformNegativeExample(input="not-a-timestamp", error="invalid_field_type:expected=timestamp"),
            TransformNegativeExample(input="", error="invalid_field_type:expected=timestamp"),
            TransformNegativeExample(
                input="2026-12-18T12:34:56",
                error="invalid_context:timezone",
                context=NormalizationContext(timezone="Not/AZone"),
            ),
            TransformNegativeExample(input=123, error="invalid_field_type:expected=string"),
        ],
    )


def assert_transform_examples(transform):
    from normalization_agent.engine.normalize import run_transform
    from normalization_agent.engine.transforms import TransformError

    for case in transform.positive_examples:
        first = run_transform(transform, case.input, case.context)
        second = run_transform(transform, case.input, case.context)
        assert first == second == case.expected
    for case in transform.negative_examples:
        with pytest.raises(TransformError) as raised:
            run_transform(transform, case.input, case.context)
        assert str(raised.value) == case.error


def test_transform_implementation_metadata_examples_are_executable():
    from normalization_agent.engine.transforms import TRANSFORM_METADATA

    for implementation, metadata in TRANSFORM_METADATA.items():
        transform = TransformDefinition(
            name="contract_example",
            description="Executable implementation contract",
            input_type=metadata["input_type"],
            output_type=metadata["output_type"],
            implementation=implementation,
            positive_examples=metadata["positive_examples"],
            negative_examples=metadata["negative_examples"],
        )
        assert_transform_examples(transform)


def test_direct_transform_error_emitters():
    def expect(code, call):
        with pytest.raises(TransformError) as raised:
            call()
        assert str(raised.value) == code

    expect("timestamp_requires_string", lambda: bsd_timestamp_no_year_v1(23, CONTEXT))
    expect("lowercase_requires_string", lambda: lowercase_v1(23, CONTEXT))
    expect("timestamp_parts_require_object", lambda: timestamp_parts_v1("not-an-object", CONTEXT))
    expect("timestamp_rollover_has_no_candidate", lambda: bsd_timestamp_no_year_v1(
        "Dec 31 00:00:00",
        NormalizationContext(
            reference_time="0001-01-01T00:00:00+00:00",
            timezone="UTC",
            timestamp_rollover="past",
        ),
    ))

    structured = TransformDefinition(
        name="structured_lowercase",
        description="Lowercase output must be an object when output_fields are declared",
        input_type="string",
        output_type="json",
        output_fields={"part": "string"},
        implementation="lowercase_v1",
        positive_examples=[TransformExample(input="Ab", expected={"part": "ab"})],
        negative_examples=[TransformNegativeExample(input=23, error="invalid_field_type:expected=string")],
    )
    expect("transform_output_fields_require_object", lambda: run_transform(structured, "Ab", CONTEXT))


def test_split_slash_first_registered_transform_and_goldens():
    from normalization_agent.engine.transforms import TRANSFORM_IMPLEMENTATIONS, TRANSFORM_METADATA

    parser_snapshot, _ = runtime_snapshot()
    assert set(TRANSFORM_IMPLEMENTATIONS) == set(TRANSFORM_METADATA)
    transform = split_slash_first_definition()
    snapshot = NormalizationSnapshot(transforms=[transform]).identified()
    assert validate_normalization(parser_snapshot, snapshot) == []
    assert_transform_examples(transform)
    assert TRANSFORM_METADATA["split_slash_first_v1"]["input_type"] == "string"
    assert TRANSFORM_METADATA["split_slash_first_v1"]["output_type"] == "string"
    assert TRANSFORM_METADATA["split_slash_first_v1"]["source_coverage"] == "partial"
    assert all(
        metadata["source_coverage"] in {"full", "partial"}
        for metadata in TRANSFORM_METADATA.values()
    )


def test_partial_capture_transform_requires_full_source_preservation():
    raw = "alpha/beta"
    parser = ParserDefinition(
        parser_id="test.compound",
        family="test",
        layers=[make_layer(id="root", composite="COMPOUND_LINE")],
        required_fields=["compound"],
        record_schema=[FieldSpec(name="compound", source="$.compound", description="Compound source value")],
        evidence=[{"raw": raw, "expected": {"compound": raw}}],
        negative_evidence=["gamma"],
        description="Compound capture preservation fixture",
    )
    parser_snapshot = build_snapshot(
        literals=[Literal(
            name="COMPOUND",
            values=[raw],
            negative_examples=["gamma"],
            description="Compound value",
        )],
        composites=[Composite(
            name="COMPOUND_LINE",
            pattern="%{COMPOUND:compound}",
            positive_examples=[raw],
            negative_examples=["gamma"],
            description="One compound capture",
        )],
        parsers=[parser],
        family_descriptions={"test": "Normalization tests"},
    )
    transform = split_slash_first_definition()
    fields = [FieldDefinition(name="first_segment", type="string", description="First extracted segment")]
    partial_rule = Rule(
        name="first_segment_computed",
        field="first_segment",
        source="transform:split_slash_first:$.compound",
    )
    profile = NormalizationDefinition(
        parser_id=parser.parser_id,
        parser_release=0,
        parser_schema_version=parser_output_contract(parser, 0).schema_version,
        rules=[partial_rule],
        required_fields=["first_segment"],
        allowed_fields=["first_segment"],
        evidence=[EvidenceCase(raw=raw, expected={"first_segment": "alpha"})],
    )
    candidate = NormalizationSnapshot(
        normalization_fields=fields,
        transforms=[transform],
        normalization_profiles=[profile],
    ).identified()

    rejected = normalize(parser_snapshot, candidate, parser.parser_id, raw)
    assert rejected.normalized == {"first_segment": "alpha"}
    assert rejected.unused_captures == {"compound": raw}
    assert rejected.errors == ["normalization_partial_capture_unpreserved:first_segment_computed:$.compound"]
    assert rejected.ok is False
    issues = validate_normalization(parser_snapshot, candidate)
    assert any(
        issue["error"] == "normalization_positive_evidence"
        and "normalization_partial_capture_unpreserved:first_segment_computed:$.compound" in issue["errors"]
        for issue in issues
    ), issues

    fields.append(FieldDefinition(name="original_value", type="string", description="Complete original source value"))
    preserved_rule = Rule(name="original_value_direct", field="original_value", source="capture:$.compound")
    preserved_profile = profile.model_copy(update={
        "rules": [partial_rule, preserved_rule],
        "required_fields": ["first_segment", "original_value"],
        "allowed_fields": ["first_segment", "original_value"],
        "evidence": [EvidenceCase(raw=raw, expected={"first_segment": "alpha", "original_value": raw})],
    })
    preserved = candidate.model_copy(update={
        "normalization_fields": fields,
        "normalization_profiles": [preserved_profile],
    }).identified()
    accepted = normalize(parser_snapshot, preserved, parser.parser_id, raw)
    assert accepted.ok is True, accepted.errors
    assert accepted.normalized == {"first_segment": "alpha", "original_value": raw}
    assert accepted.unused_captures == {}
    assert validate_normalization(parser_snapshot, preserved) == []


def test_iso_datetime_registered_transform_and_goldens():
    from normalization_agent.engine.transforms import TRANSFORM_METADATA

    parser_snapshot, _ = runtime_snapshot()
    transform = iso_datetime_definition()
    snapshot = NormalizationSnapshot(transforms=[transform]).identified()
    assert validate_normalization(parser_snapshot, snapshot) == []
    assert_transform_examples(transform)
    assert TRANSFORM_METADATA["iso_datetime_v1"]["input_type"] == "string"
    assert TRANSFORM_METADATA["iso_datetime_v1"]["output_type"] == "timestamp"


def test_runtime_and_replay_do_not_construct_model(monkeypatch):
    from normalization_agent.agent import model as agent_model
    from normalization_agent.services import semantic as normalization_semantic

    monkeypatch.setattr(agent_model, "make_model", lambda: (_ for _ in ()).throw(AssertionError("model forbidden")))
    monkeypatch.setattr(normalization_semantic, "embedding_client", lambda: (_ for _ in ()).throw(AssertionError("embedding forbidden")))
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    result = normalize(parser_snapshot, normalization_snapshot, "test.auth", RAW)
    assert result.ok is True
    assert renormalize(parser_snapshot, normalization_snapshot, result).ok is True


def timestamp_snapshot():
    context = CONTEXT
    transform = TransformDefinition(
        name="bsd_no_year",
        description="Completes BSD timestamp from an explicit aware observation reference",
        input_type="string",
        output_type="timestamp",
        implementation="bsd_timestamp_no_year_v1",
        positive_examples=[TransformExample(
            input="Oct 23 08:51:09",
            expected="2026-10-23T08:51:09+03:00",
            context=context,
        )],
        negative_examples=[TransformNegativeExample(
            input="Feb 30 08:51:09",
            error="invalid_bsd_timestamp",
        )],
    )
    parser = ParserDefinition(
        parser_id="test.timestamp",
        family="test",
        layers=[make_layer(id="root", composite="TIMESTAMP_LINE")],
        required_fields=["timestamp"],
        record_schema=[FieldSpec(name="timestamp", source="$.timestamp", description="Year-less timestamp")],
        evidence=[{"raw": "Oct 23 08:51:09", "expected": {"timestamp": "Oct 23 08:51:09"}}],
        negative_evidence=["not a timestamp"],
        description="Timestamp normalization fixture",
    )
    parser_snapshot = build_snapshot(
        literals=[
            Literal(name="OCT", values=["Oct"], negative_examples=["Foo"], description="October"),
            Literal(name="DAY23", values=["23"], negative_examples=["32"], description="Day 23"),
            Literal(name="SP", values=[" "], negative_examples=["\t"], description="Space"),
        ],
        atoms=[Atom(name="CLOCK", pattern=r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]", positive_examples=["08:51:09"], negative_examples=["99:99:99"], description="Clock")],
        composites=[
            Composite(
                name="BSD_NO_YEAR",
                pattern="%{OCT}%{SP}%{DAY23}%{SP}%{CLOCK}",
                positive_examples=["Oct 23 08:51:09"],
                negative_examples=["not a timestamp"],
                description="Year-less BSD timestamp",
            ),
            Composite(
                name="TIMESTAMP_LINE",
                pattern="%{BSD_NO_YEAR:timestamp}",
                positive_examples=["Oct 23 08:51:09"],
                negative_examples=["not a timestamp"],
                description="Timestamp line",
            ),
        ],
        parsers=[parser],
    )
    normalization_snapshot = NormalizationSnapshot(
        normalization_fields=[FieldDefinition(name="event_time", type="timestamp", description="Timestamp with proven year")],
        transforms=[transform],
        normalization_profiles=[NormalizationDefinition(
            parser_id="test.timestamp",
            parser_release=0,
            parser_schema_version=parser_output_contract(parser, 0).schema_version,
            rules=[Rule(name="event_time_computed", field="event_time", source="transform:bsd_no_year:$.timestamp")],
            required_fields=["event_time"],
            evidence=[EvidenceCase(raw="Oct 23 08:51:09", context=context, expected={"event_time": "2026-10-23T08:51:09+03:00"})],
        )],
    ).identified()
    return parser_snapshot, normalization_snapshot


def test_timestamp_requires_aware_reference_and_is_repeatable_at_year_boundary():
    parser_snapshot, normalization_snapshot = timestamp_snapshot()
    result = normalize(parser_snapshot, normalization_snapshot, "test.timestamp", "Oct 23 08:51:09", CONTEXT)
    repeated = normalize(parser_snapshot, normalization_snapshot, "test.timestamp", "Oct 23 08:51:09", CONTEXT)
    assert result == repeated
    assert result.ok is True
    assert result.normalized["event_time"] == "2026-10-23T08:51:09+03:00"
    assert result.lineage[0].context["reference_time"] == "2026-12-04T12:00:00+03:00"

    missing = normalize(parser_snapshot, normalization_snapshot, "test.timestamp", "Oct 23 08:51:09")
    assert missing.ok is False
    assert "event_time_computed:timestamp_requires_reference_time" in missing.errors

    january = NormalizationContext(reference_time="2026-01-01T00:00:00+03:00", timezone="Europe/Moscow")
    rolled = normalize(parser_snapshot, normalization_snapshot, "test.timestamp", "Oct 23 08:51:09", january)
    assert rolled == normalize(
        parser_snapshot, normalization_snapshot, "test.timestamp", "Oct 23 08:51:09", january,
    )
    assert rolled.normalized["event_time"] == "2025-10-23T08:51:09+03:00"


def test_naive_reference_time_is_rejected_by_domain_contract():
    with pytest.raises(ValueError, match="reference_time must include a timezone offset"):
        NormalizationContext(reference_time="2026-01-01T00:00:00", timezone="Europe/Moscow")


def test_bsd_timestamp_with_year_transform_uses_explicit_timezone_without_reference_time():
    from normalization_agent.engine.normalize import run_transform

    context = NormalizationContext(timezone="Europe/Moscow")
    transform = TransformDefinition(
        name="bsd_timestamp_with_year",
        description="BSD timestamp с явным годом в ISO-8601",
        input_type="string",
        output_type="timestamp",
        implementation="bsd_timestamp_with_year_v1",
        positive_examples=[TransformExample(
            input="Feb 12 2023 13:21:55",
            expected="2023-02-12T13:21:55+03:00",
            context=context,
        )],
        negative_examples=[
            TransformNegativeExample(input="Feb 30 2023 13:21:55", error="invalid_bsd_timestamp", context=context),
            TransformNegativeExample(input="Foo 12 2023 13:21:55", error="invalid_bsd_timestamp"),
        ],
    )
    result = run_transform(transform, "Feb 12 2023 13:21:55", context)
    assert result == "2023-02-12T13:21:55+03:00"
    assert run_transform(transform, "Feb 12 2023 13:21:55", NormalizationContext()) == result
    assert transform.positive_examples[0].context.reference_time is None
    assert validate_normalization(runtime_snapshot()[0], NormalizationSnapshot(transforms=[transform]).identified()) == []


def test_nested_capture_mapping_preserves_sibling_unused_values_and_idempotence():
    from tests.parser_support import dag_snapshot

    parser_snapshot = dag_snapshot()
    parser = parser_snapshot.parsers[0]
    raw = '{"event":{"payload":"denied","code":"A1"},"meta":{"format":"text","source":"console"}}'
    normalization_snapshot = NormalizationSnapshot(
        normalization_fields=[FieldDefinition(name="event_payload", type="string", description="Nested action payload")],
        normalization_profiles=[NormalizationDefinition(
            parser_id=parser.parser_id,
            parser_release=parser_snapshot.version,
            parser_schema_version=parser_output_contract(parser, parser_snapshot.version).schema_version,
            rules=[Rule(name="event_payload_direct", field="event_payload", source="capture:$.event/payload")],
            required_fields=["event_payload"],
            evidence=[EvidenceCase(raw=raw, expected={"event_payload": "denied"})],
        )],
    ).identified()
    result = normalize(parser_snapshot, normalization_snapshot, parser.parser_id, raw)
    assert result.ok is True
    assert result.normalized == {"event_payload": "denied"}
    assert result.unused_captures == {
        "event": {"code": "A1"},
        "meta": {"format": "text", "source": "console"},
        "action": "denied",
        "format": "text",
    }
    assert result.lineage[0].source_values == {"$.event/payload": "denied"}
    assert renormalize(parser_snapshot, normalization_snapshot, result) == result
    assert validate_normalization(parser_snapshot, normalization_snapshot) == []


@pytest.fixture(scope="module")
def solaris_snapshot():
    return solaris_release(), build_solaris_normalization_snapshot()


def reusable_source_component():
    return NormalizationComponent(
        name="network_source",
        description="IP и port источника сетевого потока",
        inputs=["ip", "port"],
        rules=[
            Rule(name="source_ip_value", field="source_ip", source="capture:$.ip"),
            Rule(name="source_port_value", field="source_port", source="capture:$.port"),
        ],
    ).identified()


def test_normalization_component_is_reused_across_two_parsers(solaris_snapshot):
    parser_snapshot, normalization_snapshot = solaris_snapshot
    component = reusable_source_component()
    binding = ComponentBinding(
        name="network_source",
        component=component.name,
        component_hash=component.component_hash,
        inputs={"ip": "$.src_ip", "port": "$.src_port"},
    )
    profiles = []
    for profile in normalization_snapshot.normalization_profiles:
        profiles.append(profile.model_copy(update={
            "rules": [rule for rule in profile.rules if rule.field not in {"source_ip", "source_port"}],
            "components": [binding],
        }))
    candidate = normalization_snapshot.model_copy(update={
        "normalization_components": [component],
        "normalization_profiles": profiles,
    })
    assert validate_normalization(parser_snapshot, candidate) == []
    for profile in candidate.normalization_profiles:
        result = normalize(parser_snapshot, candidate, profile.parser_id, profile.evidence[0].raw)
        assert result.ok is True
        assert result.normalized == profile.evidence[0].expected
        linked = [item for item in result.lineage if item.field in {"source_ip", "source_port"}]
        assert len(linked) == 2
        assert all(item.component == "network_source" and item.component_instance == "network_source" for item in linked)
        assert next(item for item in linked if item.field == "source_port").output_type == "integer"
        assert renormalize(parser_snapshot, candidate, result) == result


def test_component_binding_rejects_stale_hash_and_undeclared_input(solaris_snapshot):
    parser_snapshot, normalization_snapshot = solaris_snapshot
    component = reusable_source_component()
    profile = normalization_snapshot.normalization_profiles[0]
    profile = profile.model_copy(update={
        "rules": [rule for rule in profile.rules if rule.field not in {"source_ip", "source_port"}],
        "components": [ComponentBinding(
            name="network_source",
            component=component.name,
            component_hash="obsolete",
            inputs={"ip": "$.src_ip", "port": "$.src_port"},
        )],
    })
    candidate = normalization_snapshot.model_copy(update={
        "normalization_components": [component],
        "normalization_profiles": [profile],
    })
    result = normalize(parser_snapshot, candidate, profile.parser_id, profile.evidence[0].raw)
    assert result.ok is False
    assert result.errors[0] == "component_hash_mismatch:network_source:network_source"
    issues = validate_normalization(parser_snapshot, candidate)
    assert any(issue["error"] == "component_binding_error" and "component_hash_mismatch" in issue["error_detail"] for issue in issues)
    assert explain_error("component_binding_error").recovery
    with pytest.raises(ValueError, match="declared input"):
        data = reusable_source_component().model_dump(mode="json")
        data["rules"] = [Rule(name="bad", field="source_ip", source="capture:$.unknown").model_dump(mode="json")]
        NormalizationComponent.model_validate(data)


def test_solaris_accepted_publickey_has_semantic_fields_and_lineage(solaris_snapshot):
    parser_snapshot, normalization_snapshot = solaris_snapshot
    profile = next(item for item in normalization_snapshot.normalization_profiles if item.parser_id == ACCEPTED)
    for case in profile.evidence:
        result = normalize(parser_snapshot, normalization_snapshot, ACCEPTED, case.raw)
        assert result.ok is True
        assert result.normalized == case.expected
        assert result.normalized["outcome"] == "success"
        assert result.normalized["auth_method"] == "publickey"
        assert result.normalized["protocol"] == "ssh"
        assert result.normalized["protocol_version"] == 2
        assert {item.field for item in result.lineage} == set(case.expected)
        assert all(item.rule and item.evidence for item in result.lineage)
        assert "Accepted" not in result.captures
        assert "publickey" not in result.captures


def test_solaris_failed_reuses_fields_without_success_facts(solaris_snapshot):
    parser_snapshot, normalization_snapshot = solaris_snapshot
    profile = next(item for item in normalization_snapshot.normalization_profiles if item.parser_id == FAILED)
    accepted_profile = next(item for item in normalization_snapshot.normalization_profiles if item.parser_id == ACCEPTED)
    assert {rule.field for rule in profile.rules} == {rule.field for rule in accepted_profile.rules}
    assert len(normalization_snapshot.normalization_fields) == 8
    for case in profile.evidence:
        result = normalize(parser_snapshot, normalization_snapshot, FAILED, case.raw)
        assert result.ok is True
        assert result.normalized == case.expected
        assert result.normalized["outcome"] == "failure"
        assert result.normalized["auth_method"] == "password"
        assert "success" not in result.normalized.values()
        assert "publickey" not in result.normalized.values()
    cross = normalize(parser_snapshot, normalization_snapshot, FAILED, accepted_profile.evidence[0].raw)
    assert cross.ok is False
    assert cross.normalized == {}


def test_solaris_normalization_release_gates(solaris_snapshot):
    parser_snapshot, normalization_snapshot = solaris_snapshot
    report = validate_snapshot(parser_snapshot)
    normalization_issues = validate_normalization(parser_snapshot, normalization_snapshot)
    assert report["ok"] is True
    assert report["issues"] == []
    assert component_validation_issues(parser_snapshot) == []
    assert report["evidence"] == 64
    assert "normalization" not in report["scopes"]
    assert normalization_issues == []
    assert sum(len(profile.evidence) for profile in normalization_snapshot.normalization_profiles) == 4


def test_original_solaris_parser_replay_remains_66_of_66(solaris_snapshot):
    parser_snapshot, normalization_snapshot = solaris_snapshot
    covered = 0
    path = Path(__file__).resolve().parent / "fixtures" / "replay" / "agent-solaris-final-replay-20261204.progress.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event.get("status") != "covered":
            continue
        selected = dispatch(parser_snapshot, event["raw"])
        assert selected["status"] == "covered", event["line"]
        assert selected["parser_id"] == event["parser_id"]
        for name, value in event["captures"].items():
            assert selected["result"]["captures"][name] == value
        covered += 1
    assert covered == 66


def test_json_constant_cannot_mutate_profile_or_future_replay():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]
    constant = Rule(
        name="json_constant",
        field="payload",
        source='const:{"labels": ["original"]}',
    )
    profile = profile.model_copy(update={
        "rules": [*profile.rules, constant],
        "required_fields": [*profile.required_fields, "payload"],
        "allowed_fields": [*profile.allowed_fields, "payload"],
        "evidence": [profile.evidence[0].model_copy(update={
            "expected": {**profile.evidence[0].expected, "payload": {"labels": ["original"]}},
        })],
    })
    candidate = normalization_snapshot.model_copy(update={
        "normalization_fields": [
            *normalization_snapshot.normalization_fields,
            FieldDefinition(name="payload", type="json", description="Constant JSON payload"),
        ],
        "normalization_profiles": [profile],
    })
    first = normalize(parser_snapshot, candidate, "test.auth", RAW)
    assert first.ok is True
    first.normalized["payload"]["labels"].append("mutated")
    assert constant.source == 'const:{"labels": ["original"]}'
    second = normalize(parser_snapshot, candidate, "test.auth", RAW)
    assert second.normalized["payload"] == {"labels": ["original"]}
    lineage = next(item for item in second.lineage if item.field == "payload")
    assert lineage.source_values == {"constant": {"labels": ["original"]}}


def test_json_lookup_cannot_mutate_definition_or_future_replay():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]
    lookup = LookupDefinition(
        name="json_payload",
        description="JSON payload lookup",
        entries={"Accepted": {"labels": ["original"]}},
        on_unknown="error",
    )
    profile = profile.model_copy(update={
        "rules": [*profile.rules, Rule(name="json_lookup", field="payload", source="lookup:json_payload:$.event")],
        "required_fields": [*profile.required_fields, "payload"],
        "allowed_fields": [*profile.allowed_fields, "payload"],
        "evidence": [profile.evidence[0].model_copy(update={
            "expected": {**profile.evidence[0].expected, "payload": {"labels": ["original"]}},
        })],
    })
    candidate = normalization_snapshot.model_copy(update={
        "normalization_fields": [
            *normalization_snapshot.normalization_fields,
            FieldDefinition(name="payload", type="json", description="Lookup JSON payload"),
        ],
        "lookups": [*normalization_snapshot.lookups, lookup],
        "normalization_profiles": [profile],
    })
    first = normalize(parser_snapshot, candidate, "test.auth", RAW)
    assert first.ok is True
    first.normalized["payload"]["labels"].append("mutated")
    assert lookup.entries["Accepted"] == {"labels": ["original"]}
    second = normalize(parser_snapshot, candidate, "test.auth", RAW)
    assert second.normalized["payload"] == {"labels": ["original"]}


def test_duplicate_profile_for_parser_is_rejected_by_runtime_and_validation():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]
    duplicated = normalization_snapshot.model_copy(update={"normalization_profiles": [profile, profile]})
    result = normalize(parser_snapshot, duplicated, "test.auth", RAW)
    assert result.ok is False
    assert result.errors == ["duplicate_normalization_profile"]
    assert validate_normalization(parser_snapshot, duplicated) == [{
        "kind": "normalization",
        "error": "duplicate_normalization_profile",
        "parser_ids": ["test.auth"],
    }]


def test_registries_version_independently_and_reject_parser_release_drift():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    parser_hash = parser_snapshot.content_hash()
    normalization_hash = normalization_snapshot.content_hash()
    changed = normalization_snapshot.model_copy(update={
        "normalization_fields": [
            field.model_copy(update={"description": "Changed independently"}) if field.name == "event" else field
            for field in normalization_snapshot.normalization_fields
        ],
    })
    assert parser_snapshot.content_hash() == parser_hash
    assert changed.content_hash() != normalization_hash
    assert not hasattr(parser_snapshot, "normalization_profiles")
    result = normalize(parser_snapshot.model_copy(update={"version": 1}), changed, "test.auth", RAW)
    assert result.ok is False
    assert result.errors == ["parser_release_mismatch:expected=0:actual=1"]
    issues = validate_normalization(parser_snapshot.model_copy(update={"version": 1}), changed)
    assert any(issue["error"] == "parser_release_mismatch" for issue in issues)


def test_normalization_profile_requires_current_parser_schema_hash():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]
    missing = normalization_snapshot.model_copy(update={
        "normalization_profiles": [profile.model_copy(update={"parser_schema_version": ""})],
    })
    result = normalize(parser_snapshot, missing, "test.auth", RAW)
    assert result.errors == ["parser_schema_version_required"]
    assert any(issue["error"] == "parser_schema_version_required" for issue in validate_normalization(parser_snapshot, missing))

    changed_parser = parser_snapshot.parsers[0].model_copy(update={
        "record_schema": [field.model_copy(update={"description": "Changed schema"}) for field in parser_snapshot.parsers[0].record_schema],
    })
    changed_snapshot = parser_snapshot.model_copy(update={"parsers": [changed_parser]})
    drift = normalize(changed_snapshot, normalization_snapshot, "test.auth", RAW)
    assert drift.errors[0].startswith("parser_schema_version_mismatch:")
    assert any(issue["error"] == "parser_schema_version_mismatch" for issue in validate_normalization(changed_snapshot, normalization_snapshot))


def test_field_registry_semantic_search_is_local_without_embeddings(monkeypatch, postgres_registry):
    from parser_agent.services import semantic as registry_semantic
    from normalization_agent.services.workbench import search_fields

    monkeypatch.setattr(registry_semantic, "embedding_client", lambda: (_ for _ in ()).throw(AssertionError("embedding forbidden")))
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    result = search_fields(normalization_snapshot, "source port", mode="semantic")
    assert result["provider_mode"] == "lexical"
    assert result["items"][0]["name"] == "source_port"
    assert result["items"][0]["parser_ids"] == ["test.auth"]


def test_normalizer_cannot_read_raw_or_bypass_parser_release():
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    with pytest.raises(ValueError, match="raw access is forbidden"):
        Rule(
            name="raw_forbidden",
            field="event",
            source="transform:to_integer:$raw",
        )
    assert "parser_release" in NormalizationDefinition.model_fields


@pytest.mark.parametrize("field", ["$raw", "event", "raw"])
def test_condition_field_must_be_capture_pointer(field):
    with pytest.raises(ValueError, match="condition field must be capture JSON Pointer"):
        Condition(field=field, present=True)


@pytest.mark.parametrize("source", ["$raw", "layers", "required_fields", "description"])
def test_parser_metadata_cannot_expose_raw_or_parser_internals(source):
    with pytest.raises(ValueError, match="parser metadata source must be one of"):
        Rule(
            name="metadata_boundary",
            field="event",
            source=f"meta:{source}",
        )


def test_solaris_protocol_is_derived_from_parser_capture_not_raw():
    from normalization_agent.engine.transforms import TRANSFORM_IMPLEMENTATIONS

    assert "ssh_version_v1" not in TRANSFORM_IMPLEMENTATIONS
    parser_snapshot = solaris_release()
    normalization_snapshot = build_solaris_normalization_snapshot()
    profile = next(item for item in normalization_snapshot.normalization_profiles if item.parser_id == ACCEPTED)
    protocol = next(rule for rule in profile.rules if rule.field == "protocol")
    version = next(rule for rule in profile.rules if rule.field == "protocol_version")
    assert protocol.kind == "lookup" and protocol.source == "lookup:ssh_protocol:$.protocol_token"
    assert version.kind == "capture" and version.source == "capture:$.protocol_revision"
    result = normalize(parser_snapshot, normalization_snapshot, ACCEPTED, profile.evidence[0].raw)
    assert result.ok is True
    assert result.captures["protocol_token"] == "ssh2"
    assert result.captures["protocol_revision"] == "2"
    assert result.normalized["protocol"] == "ssh"
    assert result.normalized["protocol_version"] == 2
    assert parser_snapshot.version == 51


def test_multi_source_timestamp_parts_transform_with_and_without_year():
    from tests.parser_support import dag_snapshot

    parser_snapshot = dag_snapshot()
    parser = parser_snapshot.parsers[0]
    context = NormalizationContext(reference_time="2026-12-04T12:00:00+03:00", timezone="Europe/Moscow")
    transform = TransformDefinition(
        name="timestamp_parts",
        description="Combines temporal captures into an ISO timestamp",
        input_type="json",
        output_type="timestamp",
        implementation="timestamp_parts_v1",
        positive_examples=[
            TransformExample(
                input={"year": "2023", "month": "Feb", "day": "12", "time": "13:21:55"},
                expected="2023-02-12T13:21:55+03:00",
                context=NormalizationContext(timezone="Europe/Moscow"),
            ),
            TransformExample(
                input={"month": "Feb", "day": "12", "time": "13:21:55"},
                expected="2026-02-12T13:21:55+03:00",
                context=context,
            ),
            TransformExample(
                input={"year": "2023", "month": 2, "day": "12", "time": "13:21:55"},
                expected="2023-02-12T13:21:55+03:00",
                context=NormalizationContext(timezone="Europe/Moscow"),
            ),
            TransformExample(
                input={"year": "2023", "month": "2", "day": "12", "time": "13:21:55"},
                expected="2023-02-12T13:21:55+03:00",
                context=NormalizationContext(timezone="Europe/Moscow"),
            ),
            TransformExample(
                input={"month": 2, "day": "12", "time": "13:21:55"},
                expected="2026-02-12T13:21:55+03:00",
                context=context,
            ),
            TransformExample(
                input={"month": "2", "day": "12", "time": "13:21:55"},
                expected="2026-02-12T13:21:55+03:00",
                context=context,
            ),
        ],
        negative_examples=[TransformNegativeExample(
            input={"year": "2023", "month": "Feb", "day": "32", "time": "13:21:55"},
            error="invalid_timestamp_parts",
        )],
    )
    profile = NormalizationDefinition(
        parser_id=parser.parser_id,
        parser_release=parser_snapshot.version,
        parser_schema_version=parser_output_contract(parser, parser_snapshot.version).schema_version,
        rules=[Rule(
            name="event_timestamp_parts",
            field="event_timestamp",
            source="transform:timestamp_parts:$.timestamp_parts",
            sources={"year": "$.year", "month": "$.month", "day": "$.day", "time": "$.time"},
        )],
        required_fields=["event_timestamp"],
        evidence=[EvidenceCase(raw="placeholder")],
    )
    raw = '{"event":{"payload":"denied"},"meta":{"format":"text"},"year":"2023","month":"Feb","day":"12","time":"13:21:55"}'
    profile = profile.model_copy(update={
        "evidence": [EvidenceCase(raw=raw, context=context, expected={"event_timestamp": "2023-02-12T13:21:55+03:00"})],
    })
    snapshot = NormalizationSnapshot(
        normalization_fields=[FieldDefinition(name="event_timestamp", type="timestamp", description="Absolute event timestamp")],
        transforms=[transform],
        normalization_profiles=[profile],
    ).identified()
    result = normalize(parser_snapshot, snapshot, parser.parser_id, raw, context)
    assert result.ok is True
    assert result.normalized["event_timestamp"] == "2023-02-12T13:21:55+03:00"
    assert normalize(parser_snapshot, snapshot, parser.parser_id, raw).normalized["event_timestamp"] == result.normalized["event_timestamp"]
    assert result.lineage[0].source_values == {
        "$.year": "2023",
        "$.month": "Feb",
        "$.day": "12",
        "$.time": "13:21:55",
    }
    assert validate_normalization(parser_snapshot, snapshot) == []


def test_engine_reports_corrupted_rule_source_as_code():
    """Валидатор домена не пропускает не-str source; движок и на порче данных
    отвечает кодом, а не AttributeError (crash-путь, найденный pyright)."""
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    profile = normalization_snapshot.normalization_profiles[0]
    source_rule = next(rule for rule in profile.rules if rule.kind in {"capture", "lookup", "computed"} and not rule.sources)
    broken = source_rule.model_copy(update={"source": None, "conditions": []})
    corrupted = profile.model_copy(update={"rules": [*profile.rules, broken]})
    snapshot = normalization_snapshot.model_copy(update={"normalization_profiles": [corrupted]})
    result = normalize(parser_snapshot, snapshot, profile.parser_id, RAW)
    assert any("invalid_rule_source" in error for error in result.errors)
