"""Synthetic RuBackup 603 factory consumed by contract tests and later Native lowering."""

from rule_orchestration.domain.models.bundle import RuleBundle
from rule_orchestration.domain.models.evidence import (
    EvidenceContext,
    EvidenceCorpus,
    EvidenceProvenance,
    NegativeEvidenceCase,
    PositiveEvidenceCase,
)
from rule_orchestration.domain.models.extraction import (
    CaptureApplicability,
    CaptureDefinition,
    CefExtraction,
    EnvelopeAlternative,
    ExtractionGraph,
    KeyValueExtension,
    ProbeEnvelopeExtraction,
)
from rule_orchestration.domain.models.facts import EventFacts, ExpectedEventFacts
from rule_orchestration.domain.models.operations import (
    CaptureReference,
    IpConversion,
    IsoDateTimeConversion,
    SplitAndIndex,
    StringConversion,
    ValueReference,
)
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.mp_siem import MpSiemBackend
from rule_orchestration.services.native import NativeBackend, load_mp_siem_28_taxonomy


RULE_ID = "rubackup.603.pool_group_deleted"
SYNTHETIC_SOURCE = "MP_SIEM_GENERATION_PLAN.md RuBackup 603 formula"


def _captures() -> list[CaptureDefinition]:
    return [
        CaptureDefinition(
            path="envelope.source",
            description="IP address or hostname of the RuBackup server emitting the event",
            required=True,
        ),
        CaptureDefinition(path="cef.device_vendor", description="Constant RuBackup CEF device vendor", required=True),
        CaptureDefinition(path="cef.device_product", description="Constant RuBackup CEF device product", required=True),
        CaptureDefinition(path="cef.cef_version", description="Numeric CEF envelope version", required=True),
        CaptureDefinition(path="cef.device_version", description="RuBackup product version captured before the next pipe", required=True),
        CaptureDefinition(path="cef.signature_id", description="CEF message identifier used to select event 603", required=True),
        CaptureDefinition(path="cef.name", description="CEF event name used to select pool-group deletion", required=True),
        CaptureDefinition(path="cef.severity", description="Optional numeric CEF severity retained as parser metadata", required=False),
        CaptureDefinition(path="kv.user", description="Optional account that deleted the pool group", required=False),
        CaptureDefinition(path="kv.src", description="Optional source path whose first slash-delimited element is an IP", required=False),
        CaptureDefinition(path="kv.eventTime", description="Required ISO event timestamp from the key-value extension", required=True),
    ]


def _operations() -> list[StringConversion | SplitAndIndex | IpConversion | IsoDateTimeConversion]:
    return [
        StringConversion(
            output="account_name",
            source=CaptureReference(path="kv.user"),
            required=False,
        ),
        StringConversion(
            output="event_source",
            source=CaptureReference(path="envelope.source"),
            required=True,
        ),
        SplitAndIndex(
            output="source_text",
            source=CaptureReference(path="kv.src"),
            required=False,
        ),
        IpConversion(
            output="source_ip",
            source=ValueReference(name="source_text"),
            required=False,
        ),
        IsoDateTimeConversion(
            output="event_time",
            source=CaptureReference(path="kv.eventTime"),
            required=True,
        ),
    ]


def _event() -> EventFacts:
    return EventFacts(
        event_kind="pool_group_deleted",
        actor="account",
        account_name="account_name",
        operation="delete",
        object_kind="pool_group",
        result="success",
        product="Astra RuBackup",
        source_category="backup_server",
        importance="informational",
        event_source="event_source",
        source_ip="source_ip",
        event_time="event_time",
    )


def _raw(source: str, extension: str, *, signature_id: str = "603") -> str:
    return (
        f"{source} RuBackup: CEF:0|RuBackup|RuBackup|1.0|{signature_id}|"
        f"Pool group deleted|6|{extension}"
    )


def _expected_captures(source: str, extension_values: dict[str, object]) -> dict[str, object]:
    return {
        "envelope.source": source,
        "cef.device_vendor": "RuBackup",
        "cef.device_product": "RuBackup",
        "cef.cef_version": "0",
        "cef.device_version": "1.0",
        "cef.signature_id": "603",
        "cef.name": "Pool group deleted",
        "cef.severity": "6",
        **extension_values,
    }


def _expected_event(
    source: str,
    event_time: str,
    *,
    account_name: str | None,
    source_ip: str | None,
) -> ExpectedEventFacts:
    return ExpectedEventFacts(
        event_kind="pool_group_deleted",
        actor="account",
        account_name=account_name,
        operation="delete",
        object_kind="pool_group",
        result="success",
        product="Astra RuBackup",
        source_category="backup_server",
        importance="informational",
        event_source=source,
        source_ip=source_ip,
        event_time=event_time,
    )


def _evidence() -> EvidenceCorpus:
    ipv4_time = "2026-12-18T12:34:56+03:00"
    ipv6_time = "2026-12-18T12:34:56+03:00"
    hostname_time = "2026-12-18T12:00:00+00:00"
    return EvidenceCorpus(
        provenance=EvidenceProvenance(
            source=SYNTHETIC_SOURCE,
            note=(
                "Synthetic examples derived from the documented formula. They are not vendor-confirmed RAW records "
                "and do not prove MP import, MP differential replay or production RuBackup coverage."
            ),
        ),
        cases=[
            PositiveEvidenceCase(
                case_id="ipv4_full_aware_timestamp",
                raw=_raw(
                    "192.0.2.1",
                    "user=admin src=192.0.2.10/backup/pool eventTime=2026-12-18T12:34:56+03:00",
                ),
                expected_captures=_expected_captures("192.0.2.1", {
                    "kv.user": "admin",
                    "kv.src": "192.0.2.10/backup/pool",
                    "kv.eventTime": "2026-12-18T12:34:56+03:00",
                }),
                expected_values={
                    "account_name": "admin",
                    "event_source": "192.0.2.1",
                    "source_text": "192.0.2.10",
                    "source_ip": "192.0.2.10",
                    "event_time": ipv4_time,
                },
                expected_event=_expected_event(
                    "192.0.2.1",
                    ipv4_time,
                    account_name="admin",
                    source_ip="192.0.2.10",
                ),
            ),
            PositiveEvidenceCase(
                case_id="ipv6_naive_timestamp_with_context",
                raw=_raw(
                    "2001:db8::1",
                    "user=backup-operator src=2001:db8::20/pool eventTime=2026-12-18 12:34:56",
                ),
                context=EvidenceContext(timezone="Europe/Moscow"),
                expected_captures=_expected_captures("2001:db8::1", {
                    "kv.user": "backup-operator",
                    "kv.src": "2001:db8::20/pool",
                    "kv.eventTime": "2026-12-18 12:34:56",
                }),
                expected_values={
                    "account_name": "backup-operator",
                    "event_source": "2001:db8::1",
                    "source_text": "2001:db8::20",
                    "source_ip": "2001:db8::20",
                    "event_time": ipv6_time,
                },
                expected_event=_expected_event(
                    "2001:db8::1",
                    ipv6_time,
                    account_name="backup-operator",
                    source_ip="2001:db8::20",
                ),
            ),
            PositiveEvidenceCase(
                case_id="hostname_missing_optional_user_and_src",
                raw=_raw("backup01.example.com", "eventTime=2026-12-18T12:00:00Z"),
                expected_captures=_expected_captures("backup01.example.com", {
                    "kv.eventTime": "2026-12-18T12:00:00Z",
                }),
                expected_values={
                    "event_source": "backup01.example.com",
                    "event_time": hostname_time,
                },
                expected_event=_expected_event(
                    "backup01.example.com",
                    hostname_time,
                    account_name=None,
                    source_ip=None,
                ),
            ),
            NegativeEvidenceCase(
                case_id="reject_other_message_id",
                raw=_raw("192.0.2.1", "eventTime=2026-12-18T12:00:00Z", signature_id="604"),
                expected_error="no_match",
            ),
            NegativeEvidenceCase(
                case_id="reject_invalid_source_ip",
                raw=_raw("192.0.2.1", "src=not-an-ip/pool eventTime=2026-12-18T12:00:00Z"),
                expected_error="invalid_capture",
            ),
            NegativeEvidenceCase(
                case_id="reject_missing_event_time",
                raw=_raw("192.0.2.1", "user=admin"),
                expected_error="missing_required_value",
            ),
        ],
    ).identified()


def synthetic_rubackup_603_spec() -> SemanticRuleSpec:
    """Return a fresh, fully identified synthetic RuBackup 603 Semantic RuleSpec."""
    return SemanticRuleSpec(
        rule_id=RULE_ID,
        description="Astra RuBackup event 603: an account successfully deleted a backup pool group.",
        extraction=ExtractionGraph(
            envelope=ProbeEnvelopeExtraction(
                alternatives=[
                    EnvelopeAlternative(format="ipv4", capture="envelope.source"),
                    EnvelopeAlternative(format="ipv6", capture="envelope.source"),
                    EnvelopeAlternative(format="hostname", capture="envelope.source"),
                ],
                terminator=" RuBackup: ",
                remainder="cef",
            ),
            body=CefExtraction(
                device_vendor="RuBackup",
                device_product="RuBackup",
                signature_id="603",
                name="Pool group deleted",
                extension=KeyValueExtension(),
            ),
            captures=_captures(),
            applicability=[
                CaptureApplicability(capture="cef.device_vendor", equals="RuBackup"),
                CaptureApplicability(capture="cef.device_product", equals="RuBackup"),
                CaptureApplicability(capture="cef.signature_id", equals="603"),
                CaptureApplicability(capture="cef.name", equals="Pool group deleted"),
            ],
        ),
        transformations=_operations(),
        event=_event(),
        evidence=_evidence(),
    ).identified()


def synthetic_rubackup_603_bundle() -> RuleBundle:
    """Return an offline Native/MP bundle with generated, statically validated MP artifacts."""
    candidate = RuleController.create_bundle(synthetic_rubackup_603_spec())
    return MpSiemBackend.run(candidate, load_mp_siem_28_taxonomy()).bundle


def replay_synthetic_rubackup_603() -> RuleBundle:
    """Run both deterministic offline backends while keeping external MP acceptance unavailable."""
    taxonomy = load_mp_siem_28_taxonomy()
    return NativeBackend.run(synthetic_rubackup_603_bundle(), taxonomy).bundle
