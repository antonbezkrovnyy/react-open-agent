"""Closed coordinated extraction payload and its real-parser scope gate."""

import pytest

from parser_agent.agent.validation import check_coordinated_extraction
from parser_agent.domain import CaseForm, ObservationCase, ParserResponse
from parser_agent.domain.models.coordinated import (
    CoordinatedApplicability,
    CoordinatedCefExtraction,
    CoordinatedCapture,
    CoordinatedEnvelopeAlternative,
    CoordinatedExtractionPayload,
    CoordinatedKeyValueExtension,
    CoordinatedProbeEnvelope,
)
from parser_agent.domain.models.registry import (
    Atom,
    Composite,
    EvidenceCase,
    FieldSpec,
    Literal,
    ParserDefinition,
    SourceRef,
    make_layer,
)
from parser_agent.engine import build_snapshot
from parser_agent.services.coordinated import validate_coordinated_parser_scope

PARSER_ID = "rubackup.603.pool_group_deleted"
RAW = (
    "192.0.2.1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|Pool group deleted|6|"
    "user=admin src=192.0.2.10/backup eventTime=2026-12-18T12:00:00Z"
)


def payload() -> CoordinatedExtractionPayload:
    captures = [
        CoordinatedCapture(path="envelope.source", description="Emitting host", required=True),
        CoordinatedCapture(path="cef.cef_version", description="CEF version", required=True),
        CoordinatedCapture(path="cef.device_vendor", description="CEF vendor", required=True),
        CoordinatedCapture(path="cef.device_product", description="CEF product", required=True),
        CoordinatedCapture(path="cef.device_version", description="Product version", required=True),
        CoordinatedCapture(path="cef.signature_id", description="Message id", required=True),
        CoordinatedCapture(path="cef.name", description="Event name", required=True),
        CoordinatedCapture(path="cef.severity", description="Optional CEF severity", required=False),
        CoordinatedCapture(path="kv.user", description="Optional account", required=False),
        CoordinatedCapture(path="kv.src", description="Optional source path", required=False),
        CoordinatedCapture(path="kv.eventTime", description="Event timestamp", required=True),
    ]
    return CoordinatedExtractionPayload(
        envelope=CoordinatedProbeEnvelope(
            alternatives=[
                CoordinatedEnvelopeAlternative(format="ipv4", capture="envelope.source"),
                CoordinatedEnvelopeAlternative(format="ipv6", capture="envelope.source"),
                CoordinatedEnvelopeAlternative(format="hostname", capture="envelope.source"),
            ],
            terminator=" RuBackup: ",
            remainder="cef",
        ),
        body=CoordinatedCefExtraction(
            device_vendor="RuBackup",
            device_product="RuBackup",
            signature_id="603",
            name="Pool group deleted",
            extension=CoordinatedKeyValueExtension(),
        ),
        captures=captures,
        applicability=[
            CoordinatedApplicability(capture="cef.signature_id", equals="603"),
            CoordinatedApplicability(capture="cef.name", equals="Pool group deleted"),
        ],
    )


def parser_snapshot():
    parser = ParserDefinition(
        parser_id=PARSER_ID,
        family="rubackup.603",
        layers=[
            make_layer(id="envelope", composite="RUBACKUP_ENVELOPE", mode="probe"),
            make_layer(id="cef", kind="codec", codec="cef", source=SourceRef(layer="envelope", path="/$remainder"), params={}),
        ],
        applicability=[],
        required_fields=["source", "eventTime"],
        record_schema=[
            FieldSpec(name="source", source="$.source", description="Emitting host"),
            FieldSpec(name="device_vendor", source="$.device_vendor", category="static", value="RuBackup", description="Vendor"),
            FieldSpec(name="device_product", source="$.device_product", category="static", value="RuBackup", description="Product"),
            FieldSpec(name="device_version", source="$.device_version", category="static", value="1.0", description="Version"),
            FieldSpec(name="signature_id", source="$.signature_id", category="static", value="603", description="Message id"),
            FieldSpec(name="name", source="$.name", category="static", value="Pool group deleted", description="Event name"),
            FieldSpec(name="user", source="$.user", required=False, description="Account"),
            FieldSpec(name="src", source="$.src", required=False, description="Source path"),
            FieldSpec(name="eventTime", source="$.eventTime", description="Event timestamp"),
            FieldSpec(name="cef_version", source="$.cef_version", category="static", value="0", description="CEF version"),
            FieldSpec(name="severity", source="$.severity", required=False, type="integer", description="Severity"),
        ],
        evidence=[EvidenceCase(raw=RAW, expected={
            "source": "192.0.2.1",
            "device_vendor": "RuBackup",
            "device_product": "RuBackup",
            "device_version": "1.0",
            "signature_id": "603",
            "name": "Pool group deleted",
            "user": "admin",
            "src": "192.0.2.10/backup",
            "eventTime": "2026-12-18T12:00:00Z",
            "cef_version": "0",
            "severity": "6",
        })],
        negative_evidence=["not rubackup"],
        description="RuBackup 603 fixture",
    )
    return build_snapshot(
        literals=[Literal(name="RUBACKUP_SEPARATOR", values=[" RuBackup: "], negative_examples=[" Other: "], description="Envelope separator")],
        atoms=[Atom(
            name="RUBACKUP_SOURCE",
            pattern=r"[^ ]+",
            positive_examples=["192.0.2.1", "2001:db8::1", "backup01.example.com"],
            negative_examples=["has space"],
            description="Source token checked by the coordinated scope gate",
        )],
        composites=[Composite(
            name="RUBACKUP_ENVELOPE",
            pattern="%{RUBACKUP_SOURCE:source}%{RUBACKUP_SEPARATOR}",
            positive_examples=["192.0.2.1 RuBackup: ", "2001:db8::1 RuBackup: ", "backup01.example.com RuBackup: "],
            negative_examples=["missing separator"],
            description="Source and separator followed by CEF remainder",
        )],
        parsers=[parser],
        family_descriptions={"rubackup.603": "RuBackup 603 fixture"},
        enrich=False,
    )


def test_payload_scope_matches_real_parser_capture_contract():
    checked = validate_coordinated_parser_scope(payload(), parser_snapshot(), parser_snapshot().parsers[0], RAW)
    assert checked == {"ok": True}


def test_capture_required_flags_must_match_active_record_schema():
    wrong = payload().model_dump(mode="json")
    for item in wrong["captures"]:
        if item["path"] == "kv.user":
            item["required"] = True
    checked = validate_coordinated_parser_scope(
        CoordinatedExtractionPayload.model_validate(wrong),
        parser_snapshot(),
        parser_snapshot().parsers[0],
        RAW,
    )
    assert checked["ok"] is False
    assert "capture_required:kv.user" in checked["message"]
    assert checked["details"]["expected"] is False
    assert checked["details"]["actual"] is True


def test_payload_requires_complete_cef_header_capture_schema_on_submit():
    response = ParserResponse(
        decision="reuse",
        parser_id=PARSER_ID,
        log_description="RuBackup",
        reason="reuse",
    )
    incomplete = payload().model_dump(mode="json")
    incomplete["captures"] = [
        item for item in incomplete["captures"] if item["path"] != "cef.cef_version"
    ]
    # Legacy JSONB remains readable; completeness is a submit gate, not a storage migration trap.
    legacy = CoordinatedExtractionPayload.model_validate(incomplete)
    issue = check_coordinated_extraction(
        CaseForm(coordinated=True, coordinated_extraction=legacy),
        response,
        RAW,
    )
    assert issue["error"] == "coordinated_header_capture_required"
    assert issue["details"]["missing"] == ["cef.cef_version"]

    wrong_required = payload().model_dump(mode="json")
    for item in wrong_required["captures"]:
        if item["path"] == "cef.cef_version":
            item["required"] = False
    issue = check_coordinated_extraction(
        CaseForm(coordinated=True, coordinated_extraction=CoordinatedExtractionPayload.model_validate(wrong_required)),
        response,
        RAW,
    )
    assert issue["error"] == "coordinated_header_capture_required"
    assert issue["details"]["not_required"] == ["cef.cef_version"]


def test_payload_scope_rejects_static_and_required_capture_mismatch():
    wrong_id = payload().model_copy(update={
        "body": payload().body.model_copy(update={"signature_id": "604"}),
        "applicability": [CoordinatedApplicability(capture="cef.signature_id", equals="604")],
    })
    rejected = validate_coordinated_parser_scope(wrong_id, parser_snapshot(), parser_snapshot().parsers[0], RAW)
    assert rejected["ok"] is False
    assert rejected["error"] == "coordinated_parser_scope_mismatch"
    assert "signature_id" in rejected["message"]

    missing_time = RAW.replace(" eventTime=2026-12-18T12:00:00Z", "")
    rejected_missing = validate_coordinated_parser_scope(payload(), parser_snapshot(), parser_snapshot().parsers[0], missing_time)
    assert rejected_missing["ok"] is False
    assert "execution:missing_required_fields:eventTime" in rejected_missing["message"]


def test_payload_is_closed_and_legacy_case_defaults_are_compatible():
    with pytest.raises(ValueError, match="duplicate_coordinated_envelope_format"):
        CoordinatedProbeEnvelope(
            alternatives=[
                CoordinatedEnvelopeAlternative(format="ipv4", capture="envelope.source"),
                CoordinatedEnvelopeAlternative(format="ipv4", capture="envelope.source"),
            ],
            terminator=" RuBackup: ",
            remainder="cef",
        )
    with pytest.raises(ValueError, match="unknown_coordinated_capture"):
        payload().capture("kv.missing")
    invalid_namespace = payload().model_dump(mode="json")
    invalid_namespace["captures"] = [
        {**item, "path": "cef.user"} if item["path"] == "kv.user" else item
        for item in invalid_namespace["captures"]
    ]
    with pytest.raises(ValueError, match="coordinated_capture_namespace_forbidden:cef.user"):
        CoordinatedExtractionPayload.model_validate(invalid_namespace)
    with pytest.raises(ValueError, match="coordinated_payload_requires_coordinated"):
        CaseForm(coordinated=False, coordinated_extraction=payload())

    legacy = ObservationCase.model_validate({
        "case_id": "legacy",
        "raw": "legacy raw",
        "base_release": 0,
        "status": "open",
        "form": {"reason": "legacy"},
    })
    assert legacy.form.coordinated is False
    assert legacy.form.coordinated_extraction is None

    ordinary_mp = CaseForm(coordinated=False, mp_formula="TEXT = 'example'")
    assert ordinary_mp.mp_formula == "TEXT = 'example'"
    assert ordinary_mp.coordinated_extraction is None


def test_coordinated_submit_gate_requires_payload_before_scope_execution():
    response = ParserResponse(decision="reuse", parser_id=PARSER_ID, log_description="RuBackup", reason="reuse")
    issue = check_coordinated_extraction(CaseForm(coordinated=True), response, RAW)
    assert issue is not None
    assert issue["error"] == "coordinated_extraction_required"
