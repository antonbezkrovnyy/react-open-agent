import pytest

from rule_orchestration.domain.models.evidence import EvidenceCorpus
from rule_orchestration.domain.models.extraction import (
    CaptureDefinition,
    CefExtraction,
    EnvelopeAlternative,
    ExtractionGraph,
    ProbeEnvelopeExtraction,
)
from rule_orchestration.domain.models.facts import ExpectedEventFacts
from rule_orchestration.domain.models.operations import StringConversion, CaptureReference
from rule_orchestration.domain.models.rule import SemanticRuleSpec


def test_duplicate_envelope_format_is_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate_envelope_format"):
        ExtractionGraph(
            envelope=ProbeEnvelopeExtraction(
                alternatives=[
                    EnvelopeAlternative(format="ipv4", capture="envelope.source"),
                    EnvelopeAlternative(format="ipv4", capture="envelope.source"),
                ],
                terminator=" RuBackup: ",
                remainder="cef",
            ),
            body=CefExtraction(
                device_vendor="RuBackup",
                device_product="RuBackup",
                signature_id="603",
                name="Pool group deleted",
            ),
            captures=[CaptureDefinition(path="envelope.source", description="Source", required=True)],
        )


def test_duplicate_capture_path_is_rejected(spec: SemanticRuleSpec) -> None:
    data = spec.model_copy(update={
        "extraction": spec.extraction.model_copy(update={"captures": [spec.extraction.captures[0], spec.extraction.captures[0]]}),
        "content_hash": "",
        "evidence_hash": "",
    }).model_dump(mode="json")
    with pytest.raises(ValueError, match="duplicate_capture_path"):
        SemanticRuleSpec.model_validate(data)


def test_unknown_capture_reference_is_rejected(spec: SemanticRuleSpec) -> None:
    data = spec.model_copy(update={
        "extraction": spec.extraction.model_copy(update={
            "applicability": [spec.extraction.applicability[0].model_copy(update={"capture": "kv.missing"})],
        }),
        "content_hash": "",
        "evidence_hash": "",
    }).model_dump(mode="json")
    with pytest.raises(ValueError, match="unknown_capture_reference"):
        SemanticRuleSpec.model_validate(data)


def test_duplicate_value_output_is_rejected(spec: SemanticRuleSpec) -> None:
    duplicate = StringConversion(output="account_name", source=CaptureReference(path="kv.user"), required=False)
    data = spec.model_copy(update={
        "transformations": [*spec.transformations, duplicate],
        "content_hash": "",
        "evidence_hash": "",
    }).model_dump(mode="json")
    with pytest.raises(ValueError, match="duplicate_value_output"):
        SemanticRuleSpec.model_validate(data)


def test_unknown_value_reference_is_rejected(spec: SemanticRuleSpec) -> None:
    unknown = StringConversion(output="bad", source=CaptureReference(path="kv.user"), required=False)
    data = spec.model_copy(update={
        "transformations": [item for item in spec.transformations if item.output != "source_ip"] + [unknown],
        "content_hash": "",
        "evidence_hash": "",
    }).model_dump(mode="json")
    with pytest.raises(ValueError, match="unknown_value_reference"):
        SemanticRuleSpec.model_validate(data)


def test_duplicate_evidence_case_id_is_rejected(spec: SemanticRuleSpec) -> None:
    first = spec.evidence.cases[0]
    data = spec.evidence.model_copy(update={"cases": [first, first], "content_hash": ""}).model_dump(mode="json")
    with pytest.raises(ValueError, match="duplicate_evidence_case_id"):
        EvidenceCorpus.model_validate(data)


def test_positive_evidence_cannot_contradict_constant_event_facts(spec: SemanticRuleSpec) -> None:
    positive = next(item for item in spec.evidence.cases if item.kind == "positive")
    changed_event = ExpectedEventFacts.model_validate({
        **positive.expected_event.model_dump(mode="json"),
        "product": "Another product",
    })
    changed_case = positive.model_copy(update={"expected_event": changed_event})
    changed_cases = [changed_case if item.case_id == positive.case_id else item for item in spec.evidence.cases]
    data = spec.model_copy(update={
        "evidence": spec.evidence.model_copy(update={"cases": changed_cases, "content_hash": ""}),
        "content_hash": "",
        "evidence_hash": "",
    }).model_dump(mode="json")
    with pytest.raises(ValueError, match="evidence_event_fact_mismatch"):
        SemanticRuleSpec.model_validate(data)
