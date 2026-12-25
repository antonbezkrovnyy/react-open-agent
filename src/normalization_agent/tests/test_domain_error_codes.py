"""Behavioral coverage for Normalization domain error emitters."""

import pytest

from normalization_agent.domain.models.case import CaseForm, CaseResult, ObservationCase
from normalization_agent.domain.models.registry import (
    ComponentBinding,
    Condition,
    EvidenceCase,
    FieldDefinition,
    NormalizationComponent,
    NormalizationDefinition,
    Rule,
    TransformDefinition,
    TransformExample,
    TransformNegativeExample,
)
from normalization_agent.domain.models.response import NormalizationResponse
from normalization_agent.domain.models.transformations import ExtractionRequest


def assert_domain_error(code: str, factory) -> None:
    with pytest.raises(ValueError) as raised:
        factory()
    assert code in str(raised.value)


def field(**updates) -> FieldDefinition:
    payload = {"name": "event", "description": "Event meaning", "type": "string", **updates}
    return FieldDefinition(**payload)


def rule(**updates) -> Rule:
    payload = {"name": "event_rule", "field": "event", "source": "capture:$.event", **updates}
    return Rule(**payload)


def transform(**updates) -> TransformDefinition:
    payload = {
        "name": "event_transform",
        "description": "Deterministic event transform",
        "input_type": "string",
        "output_type": "integer",
        "implementation": "to_integer_v1",
        "positive_examples": [TransformExample(input="1", expected=1)],
        "negative_examples": [TransformNegativeExample(input="bad", error="invalid_integer")],
        **updates,
    }
    return TransformDefinition(**payload)


def binding(**updates) -> ComponentBinding:
    payload = {"name": "main", "component": "event_context", "inputs": {}, **updates}
    return ComponentBinding(**payload)


def profile(**updates) -> NormalizationDefinition:
    payload = {
        "parser_id": "test.event",
        "parser_release": 1,
        "rules": [rule()],
        "evidence": [EvidenceCase(raw="raw message")],
        **updates,
    }
    return NormalizationDefinition(**payload)


def test_field_and_transform_validation_error_emitters():
    for code, updates in (
        ("field description must not be blank", {"description": " "}),
        ("field aliases must be unique", {"aliases": ["other", "other"]}),
        ("field name cannot be its own alias", {"aliases": ["event"]}),
        ("allowed_values must be unique", {"allowed_values": ["a", "a"]}),
    ):
        assert_domain_error(code, lambda updates=updates: field(**updates))

    assert_domain_error(
        "output_fields require output_type=json",
        lambda: transform(output_fields={"part": "string"}),
    )
    assert_domain_error(
        "transform requires at least one positive golden example",
        lambda: transform(positive_examples=[]),
    )
    assert_domain_error(
        "transform requires at least one negative golden example",
        lambda: transform(negative_examples=[]),
    )


def test_rule_and_condition_validation_error_emitters():
    assert_domain_error("condition requires equals, one_of or present", lambda: Condition(field="$.event"))
    for code, updates in (
        ("sources require transform source kind", {
            "sources": {"event": "$.event"},
        }),
        ("computed sources must be nonempty capture JSON Pointers", {
            "source": "transform:event_transform:$.event",
            "sources": {"event": ""},
        }),
        ("const source requires a value", {"source": "const"}),
        ("capture source must be capture:$.path", {"source": "capture"}),
        ("raw access is forbidden: source must be a capture JSON Pointer", {"source": "capture:$raw"}),
        ("raw access is forbidden: sources must be capture JSON Pointers", {
            "source": "transform:event_transform:$.event",
            "sources": {"event": "$raw"},
        }),
        ("rule source kind must be capture|const|lookup|transform|meta, got ", {"source": "invalid:$.event"}),
        ("parser metadata source must be one of: ", {"source": "meta:raw"}),
    ):
        assert_domain_error(code, lambda updates=updates: rule(**updates))


def test_component_and_profile_validation_error_emitters():
    assert_domain_error(
        "component input names must be unique",
        lambda: NormalizationComponent(
            name="context",
            description="Context",
            inputs=["event", "event"],
            rules=[rule()],
        ),
    )
    assert_domain_error(
        "component rule names must be unique",
        lambda: NormalizationComponent(
            name="context",
            description="Context",
            inputs=["event"],
            rules=[rule(), rule()],
        ),
    )
    assert_domain_error(
        "component source must reference declared input: ",
        lambda: NormalizationComponent(name="context", description="Context", inputs=[], rules=[rule()]),
    )
    assert_domain_error(
        "component computed source must reference declared input: ",
        lambda: NormalizationComponent(
            name="context",
            description="Context",
            inputs=["event"],
            rules=[rule(
                source="transform:event_transform:$.event",
                sources={"other": "$.missing"},
            )],
        ),
    )
    assert_domain_error(
        "component condition must reference declared input: ",
        lambda: NormalizationComponent(
            name="context",
            description="Context",
            inputs=["event"],
            rules=[rule(conditions=[Condition(field="$.missing", present=True)])],
        ),
    )
    assert_domain_error(
        "component binding must use capture JSON Pointer",
        lambda: binding(inputs={"event": "raw"}),
    )

    for code, updates in (
        ("normalization profile requires rules or components", {"rules": []}),
        ("mapping rule names must be unique", {"rules": [rule(), rule()]}),
        ("component binding names must be unique", {"components": [binding(), binding()]}),
        ("required fields must be unique", {"required_fields": ["event", "event"]}),
        ("allowed fields must be unique", {"allowed_fields": ["event", "event"]}),
    ):
        assert_domain_error(code, lambda updates=updates: profile(**updates))


def test_case_response_and_extraction_error_emitters():
    result = CaseResult(verdict="reuse", parser_id="test.event", normalization_release=0)
    assert_domain_error(
        "submitted case requires result",
        lambda: ObservationCase(
            case_id="case-1",
            parser_id="test.event",
            raw="raw message",
            base_release=0,
            parser_release=1,
            status="submitted",
        ),
    )
    assert_domain_error(
        "result requires submitted status",
        lambda: ObservationCase(
            case_id="case-1",
            parser_id="test.event",
            raw="raw message",
            base_release=0,
            parser_release=1,
            form=CaseForm(submitted_result=result),
        ),
    )
    assert_domain_error(
        "blocked response requires limitations",
        lambda: NormalizationResponse(decision="blocked", parser_id="test.event", reason="Missing evidence"),
    )
    assert_domain_error(
        "accepted response requires validate_draft state_hash",
        lambda: NormalizationResponse(decision="reuse", parser_id="test.event", reason="Unchanged"),
    )

    golden = [{"raw": "raw message", "expected": {"severity_label": "info"}}]
    for code, contract in (
        ("source_capture_must_be_json_pointer", {
            "type": "string",
            "source_capture": "severity",
            "grammar": "%{INT:severity}",
            "keep_raw": True,
        }),
        ("raw_capture_must_be_preserved", {
            "type": "string",
            "source_capture": "$.severity",
            "grammar": "%{INT:severity}",
        }),
        ("keep_raw_requires_source_capture", {"type": "string", "keep_raw": True}),
    ):
        assert_domain_error(code, lambda contract=contract: ExtractionRequest(
            field="severity_label",
            expected_contract=contract,
            golden_tests=golden,
        ))
