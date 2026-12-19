"""Pure lowering of the closed RuBackup Semantic RuleSpec into the taxonomy MP AST."""

from typing import NoReturn, cast

from rule_orchestration.domain.models.operations import (
    CaptureReference,
    IpConversion,
    IsoDateTimeConversion,
    SplitAndIndex,
    StringConversion,
    ValueReference,
)
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from taxonomy_agent.domain.models.mp_siem import (
    MpAssignment,
    MpCsvIndex,
    MpFieldRef,
    MpKeyLookup,
    MpKeyValueToken,
    MpSiemRule,
    MpSimpleToken,
    MpStaticCapture,
    MpStringLiteral,
    MpTextCapture,
    MpTextChoice,
    MpTextLiteral,
    MpTextTemplate,
    MpUntilToken,
    MpVariableRef,
)


MP_BACKEND_VERSION = "wp4-mp-siem-lowering"
COORDINATED_MP_TAXONOMY = "mp_siem_28.0"
RUBACKUP_RULE_ID = "rubackup.603.pool_group_deleted"


def expected_mp_events(spec: SemanticRuleSpec) -> dict[str, dict[str, object]]:
    """Return exact MP-specific non-automatic expectations for the RuBackup fixture."""
    if spec.rule_id != RUBACKUP_RULE_ID:
        return {}

    def event(time: str, source: str, account: str | None, ip: str | None) -> dict[str, object]:
        result: dict[str, object] = {
            "time": time,
            "id": "PT_Astra_RuBackup_syslog_603_Pool_group_deleted",
            "event_src.vendor": "astra",
            "event_src.title": "rubackup",
            "event_src.category": "Backup server",
            "action": "remove",
            "object": "resource",
            "status": "success",
            "importance": "info",
            "subject": "account",
            "object.type": "pool group",
            "msgid": "603",
        }
        if account is not None:
            result["subject.account.name"] = account
        if ip is not None:
            result["src.ip"] = ip
        if source == "backup01.example.com":
            result["event_src.hostname"] = source
        else:
            result["event_src.ip"] = source
        return result

    return {
        "ipv4_full_aware_timestamp": event("2026-12-18T12:34:56.000+03:00", "192.0.2.1", "admin", "192.0.2.10"),
        "ipv6_naive_timestamp_with_context": event(
            "2026-12-18T12:34:56.000Z", "2001:db8::1", "backup-operator", "2001:db8::20"
        ),
        "hostname_missing_optional_user_and_src": event(
            "2026-12-18T12:00:00.000Z", "backup01.example.com", None, None
        ),
        "reject_invalid_source_ip": event("2026-12-18T12:00:00.000Z", "192.0.2.1", None, None),
    }


def expected_mp_rejections(spec: SemanticRuleSpec) -> list[str]:
    """Return evidence cases that MP must reject for the current fixture."""
    return ["reject_missing_event_time", "reject_other_message_id"] if spec.rule_id == RUBACKUP_RULE_ID else []


class MpSiemLoweringError(ValueError):
    """Catalogued MP artifact construction or public render failure."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class MpSiemUnsupportedError(MpSiemLoweringError):
    """A non-RuBackup semantic shape has no exact MP lowering."""


def _unsupported(code: str) -> NoReturn:
    raise MpSiemUnsupportedError(code)


def _field(name: str) -> MpFieldRef:
    return MpFieldRef(kind="field", name=name)


def _variable(name: str) -> MpVariableRef:
    return MpVariableRef(kind="variable", name=name)


def _string(value: str) -> MpStringLiteral:
    return MpStringLiteral(kind="string", value=value)


def _lookup(path: str) -> MpKeyLookup:
    namespace, separator, key = path.partition(".")
    if namespace != "kv" or not separator or not key:
        _unsupported(f"mp_unsupported_operation:key_lookup:{path}")
    return MpKeyLookup(kind="key_lookup", variable=_variable("kv"), key=_string(key))


def _require_capture(operation: object, path: str, output: str) -> CaptureReference:
    source = getattr(operation, "source", None)
    if not isinstance(source, CaptureReference) or source.path != path:
        _unsupported(f"mp_unsupported_operation:{output}")
    return source


def _check_supported_shape(spec: SemanticRuleSpec) -> None:
    if spec.rule_id != RUBACKUP_RULE_ID:
        _unsupported(f"mp_unsupported_rule:rule_id:{spec.rule_id}")
    if spec.event.product != "Astra RuBackup":
        _unsupported(f"mp_unsupported_rule:product:{spec.event.product}")

    extraction = spec.extraction
    envelope = extraction.envelope
    alternatives = {(item.format, item.capture) for item in envelope.alternatives}
    expected_alternatives = {
        ("ipv4", "envelope.source"),
        ("ipv6", "envelope.source"),
        ("hostname", "envelope.source"),
    }
    if (
        alternatives != expected_alternatives
        or envelope.terminator != " RuBackup: "
        or envelope.remainder != "cef"
    ):
        _unsupported("mp_unsupported_extraction:envelope")
    body = extraction.body
    identity = (body.cef_version, body.device_vendor, body.device_product, body.signature_id, body.name)
    if identity != (0, "RuBackup", "RuBackup", "603", "Pool group deleted"):
        _unsupported("mp_unsupported_extraction:cef_identity")
    extension = body.extension
    if (extension.pair_separator, extension.key_value_separator, extension.quote) != (" ", "=", ""):
        _unsupported("mp_unsupported_extraction:keyvalue_extension")

    expected_captures = {
        "envelope.source": True,
        "cef.cef_version": True,
        "cef.device_vendor": True,
        "cef.device_product": True,
        "cef.device_version": True,
        "cef.signature_id": True,
        "cef.name": True,
        "cef.severity": False,
        "kv.user": False,
        "kv.src": False,
        "kv.eventTime": True,
    }
    actual_captures = {item.path: item.required for item in extraction.captures}
    if actual_captures != expected_captures:
        _unsupported("mp_unsupported_extraction:capture_schema")
    expected_applicability = {
        ("cef.device_vendor", "RuBackup"),
        ("cef.device_product", "RuBackup"),
        ("cef.signature_id", "603"),
        ("cef.name", "Pool group deleted"),
    }
    if {(item.capture, item.equals) for item in extraction.applicability} != expected_applicability:
        _unsupported("mp_unsupported_extraction:applicability")

    operations = {item.output: item for item in spec.transformations}
    if set(operations) != {"account_name", "event_source", "source_text", "source_ip", "event_time"}:
        _unsupported("mp_unsupported_operation:outputs")
    account = operations["account_name"]
    if not isinstance(account, StringConversion) or account.required:
        _unsupported("mp_unsupported_operation:account_name")
    _require_capture(account, "kv.user", "account_name")
    event_source = operations["event_source"]
    if not isinstance(event_source, StringConversion) or not event_source.required:
        _unsupported("mp_unsupported_operation:event_source")
    _require_capture(event_source, "envelope.source", "event_source")
    split = operations["source_text"]
    if not isinstance(split, SplitAndIndex) or split.required:
        _unsupported("mp_unsupported_operation:source_text")
    _require_capture(split, "kv.src", "source_text")
    source_ip = operations["source_ip"]
    if (
        not isinstance(source_ip, IpConversion)
        or source_ip.required
        or not isinstance(source_ip.source, ValueReference)
        or source_ip.source.name != "source_text"
    ):
        _unsupported("mp_unsupported_operation:source_ip")
    event_time = operations["event_time"]
    if not isinstance(event_time, IsoDateTimeConversion) or not event_time.required:
        _unsupported("mp_unsupported_operation:event_time")
    _require_capture(event_time, "kv.eventTime", "event_time")

    event = spec.event
    expected_references = {
        "account_name": "account_name",
        "event_source": "event_source",
        "source_ip": "source_ip",
        "event_time": "event_time",
    }
    if any(getattr(event, name) != reference for name, reference in expected_references.items()):
        _unsupported("mp_unsupported_event:value_references")
    expected_facts = (
        event.event_kind == "pool_group_deleted"
        and event.actor == "account"
        and event.operation == "delete"
        and event.object_kind == "pool_group"
        and event.result == "success"
        and event.source_category == "backup_server"
        and event.importance == "informational"
    )
    if not expected_facts:
        _unsupported("mp_unsupported_event:facts")


def _text(spec: SemanticRuleSpec) -> MpTextTemplate:
    token_by_format = {
        "ipv4": ("event_src.ip", "IPV4"),
        "ipv6": ("event_src.ip", "IPV6"),
        "hostname": ("event_src.hostname", "HOSTNAME"),
    }
    options = []
    for format_name in ("ipv4", "ipv6", "hostname"):
        target, token = token_by_format[format_name]
        options.append(MpTextCapture(
            kind="capture",
            target=_field(target),
            token=MpSimpleToken(kind=token),  # type: ignore[arg-type]
        ))
    body = spec.extraction.body
    return MpTextTemplate(parts=(
        MpTextChoice(kind="choice", options=tuple(options)),
        MpTextLiteral(kind="literal", text=f"{spec.extraction.envelope.terminator}CEF:"),
        MpTextCapture(kind="capture", target=None, token=MpSimpleToken(kind="NUMBER")),
        MpTextLiteral(kind="literal", text=f"|{body.device_vendor}|{body.device_product}|"),
        MpTextCapture(
            kind="capture",
            target=_variable("version"),
            token=MpUntilToken(kind="UNTIL", delimiter="|"),
        ),
        MpStaticCapture(kind="static_capture", target=_field("msgid"), value=body.signature_id),
        MpTextLiteral(kind="literal", text=f"|{body.name}|"),
        MpTextCapture(kind="capture", target=None, token=MpSimpleToken(kind="NUMBER")),
        MpTextLiteral(kind="literal", text="|"),
        MpTextCapture(
            kind="capture",
            target=_variable("kv"),
            token=MpKeyValueToken(
                kind="KEYVALUE",
                pair_separator=body.extension.pair_separator,
                key_separator=body.extension.key_value_separator,
                value_escape=body.extension.quote,
            ),
        ),
    ))


def _assignments(spec: SemanticRuleSpec) -> tuple[MpAssignment, ...]:
    operations = {item.output: item for item in spec.transformations}
    account = cast(StringConversion, operations["account_name"])
    split = cast(SplitAndIndex, operations["source_text"])
    event_time = cast(IsoDateTimeConversion, operations["event_time"])
    account_source = cast(CaptureReference, account.source)
    split_source = cast(CaptureReference, split.source)
    time_source = cast(CaptureReference, event_time.source)
    body = spec.extraction.body
    return (
        MpAssignment(target=_field("subject"), expression=_string("account")),
        MpAssignment(target=_field("action"), expression=_string("remove")),
        MpAssignment(target=_field("object"), expression=_string("resource")),
        MpAssignment(target=_field("status"), expression=_string("success")),
        MpAssignment(target=_field("subject.account.name"), expression=_lookup(account_source.path)),
        MpAssignment(target=_field("object.type"), expression=_string(spec.event.object_kind.replace("_", " "))),
        MpAssignment(
            target=_field("src.ip"),
            expression=MpCsvIndex(
                kind="csv_index",
                source=_lookup(split_source.path),
                delimiter=_string(split.delimiter),
                escape=_string(body.extension.quote),
                index=split.index,
            ),
        ),
        MpAssignment(target=_field("time"), expression=_lookup(time_source.path)),
        MpAssignment(target=_field("importance"), expression=_string("info")),
        MpAssignment(target=_field("event_src.vendor"), expression=_string("astra")),
        MpAssignment(target=_field("event_src.title"), expression=_string("rubackup")),
        MpAssignment(target=_field("event_src.category"), expression=_string("Backup server")),
        MpAssignment(
            target=_field("id"),
            expression=_string(
                f"PT_Astra_RuBackup_syslog_{body.signature_id}_{body.name.replace(' ', '_')}",
            ),
        ),
    )


def lower_mp_siem(spec: SemanticRuleSpec) -> MpSiemRule:
    """Lower exactly the supported RuBackup semantic shape without reading files or executing MP."""
    identified = spec.identified()
    _check_supported_shape(identified)
    return MpSiemRule(text=_text(identified), assignments=_assignments(identified))
