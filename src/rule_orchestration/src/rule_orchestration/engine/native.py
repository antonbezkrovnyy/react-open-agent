"""Lower the closed Semantic RuleSpec into existing Native registry definitions and replay them."""

from dataclasses import dataclass
from typing import Literal, NoReturn, cast

from normalization_agent.domain.models.registry import (
    EvidenceCase as NormalizationEvidenceCase,
    FieldDefinition,
    NormalizationContext,
    NormalizationDefinition,
    NormalizationResult,
    NormalizationSnapshot,
    Rule,
    TransformDefinition,
    TransformExample,
    TransformNegativeExample,
)
from normalization_agent.engine.normalize import normalize, same_value
from normalization_agent.engine.validate import validate_normalization
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.domain.models.registry import (
    Atom,
    CaptureCondition,
    Composite,
    EvidenceCase as ParserEvidenceCase,
    FieldSpec,
    Literal as ParserLiteral,
    ParserDefinition,
    RegistrySnapshot,
    SourceRef,
    make_layer,
)
from parser_agent.engine import build_snapshot, validate_snapshot
from rule_orchestration.domain.models.evidence import NegativeEvidenceCase, PositiveEvidenceCase
from rule_orchestration.domain.models.facts import ExpectedEventFacts
from rule_orchestration.domain.models.operations import (
    CaptureReference,
    IpConversion,
    IsoDateTimeConversion,
    SemanticOperation,
    SplitAndIndex,
    StringConversion,
    ValueReference,
)
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from taxonomy_agent.domain.models.mapping import (
    MappingCondition,
    MappingDefinition,
    MappingEvidenceCase,
    MappingResult,
    MappingRule,
    TaxonomyObservation,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mapping import apply_mapping, validate_mapping
from taxonomy_agent.engine.observation import build_observation


NATIVE_BACKEND_VERSION = "wp3-native-lowering"
COORDINATED_TAXONOMY = "mp_siem_28.0"
PARSER_ID = "rubackup.603.pool_group_deleted"
PARSER_FAMILY = "rubackup.603"


class NativeLoweringError(ValueError):
    """A catalogued candidate-construction or replay-contract failure."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class NativeUnsupportedError(NativeLoweringError):
    """A semantic construct has no exact lowering into the existing Native contracts."""


@dataclass(frozen=True)
class NativeCandidate:
    """Real version-zero Native registry artifacts ready for a later release controller."""

    spec_hash: str
    evidence_hash: str
    backend_version: str
    taxonomy_reference_hash: str
    parser: RegistrySnapshot
    normalization: NormalizationSnapshot
    taxonomy: TaxonomySnapshot


@dataclass(frozen=True)
class NativeReplayCase:
    """One exact replay observation with upstream and target lineage."""

    case_id: str
    kind: Literal["positive", "negative"]
    ok: bool
    captures: dict[str, object]
    values: dict[str, object]
    event: ExpectedEventFacts | None
    normalization: NormalizationResult
    observation: TaxonomyObservation | None
    mapping: MappingResult | None
    expected_error: str | None
    errors: list[str]


@dataclass(frozen=True)
class NativeReplayReport:
    """Complete deterministic replay report pinned to semantic and Native reference identities."""

    ok: bool
    spec_hash: str
    evidence_hash: str
    taxonomy_reference_hash: str
    cases: list[NativeReplayCase]


def _unsupported(code: str) -> NoReturn:
    raise NativeUnsupportedError(code)


def _capture_names(spec: SemanticRuleSpec) -> dict[str, str]:
    names: dict[str, str] = {}
    owners: dict[str, str] = {}
    for capture in spec.extraction.captures:
        prefix, separator, native = capture.path.partition(".")
        if not separator or prefix not in {"envelope", "cef", "kv"} or not native:
            _unsupported(f"native_unsupported_capture:{capture.path}")
        previous = owners.get(native)
        if previous is not None and previous != capture.path:
            _unsupported(f"native_capture_collision:{native}:{previous}:{capture.path}")
        owners[native] = capture.path
        names[capture.path] = native
    return names


def _static_capture_value(spec: SemanticRuleSpec, path: str) -> str | None:
    body = spec.extraction.body
    return {
        "cef.device_vendor": body.device_vendor,
        "cef.device_product": body.device_product,
        "cef.signature_id": body.signature_id,
        "cef.name": body.name,
    }.get(path)


def _parser_snapshot(spec: SemanticRuleSpec, captures: dict[str, str]) -> RegistrySnapshot:
    fields = []
    for capture in spec.extraction.captures:
        native = captures[capture.path]
        static = _static_capture_value(spec, capture.path)
        if native == "cef_version":
            static = str(spec.extraction.body.cef_version)
        fields.append(FieldSpec(
            name=native,
            source=f"$.{native}",
            required=capture.required,
            category="static" if static is not None else "dynamic",
            type="integer" if native == "severity" else "string",
            description=capture.description,
            value=static,
        ))
    existing = {field.name for field in fields}
    if "cef_version" not in existing:
        fields.append(FieldSpec(
            name="cef_version",
            source="$.cef_version",
            required=True,
            category="static",
            type="string",
            description="CEF envelope version required by the coordinated extraction graph",
            value=str(spec.extraction.body.cef_version),
        ))
    if "severity" not in existing:
        fields.append(FieldSpec(
            name="severity",
            source="$.severity",
            required=False,
            type="integer",
            description="Numeric CEF severity retained as parser metadata",
        ))
    required = [field.name for field in fields if field.required]
    positive = [case for case in spec.evidence.cases if isinstance(case, PositiveEvidenceCase)]
    negative = [
        case for case in spec.evidence.cases
        if isinstance(case, NegativeEvidenceCase) and case.expected_error != "invalid_capture"
    ]
    if not negative:
        _unsupported("native_unsupported_operation:parser_negative_evidence_required")
    parser = ParserDefinition(
        parser_id=PARSER_ID,
        family=PARSER_FAMILY,
        layers=[
            make_layer(id="envelope", composite="RUBACKUP_603_ENVELOPE", mode="probe"),
            make_layer(
                id="cef",
                kind="codec",
                codec="cef",
                source=SourceRef(layer="envelope", path="/$remainder"),
                params={},
            ),
        ],
        applicability=[
            CaptureCondition(field=captures[item.capture], equals=item.equals)
            for item in spec.extraction.applicability
        ],
        required_fields=required,
        record_schema=fields,
        evidence=[
            ParserEvidenceCase(
                raw=case.raw,
                expected={
                    **{captures[path]: value for path, value in case.expected_captures.items()},
                    "cef_version": str(spec.extraction.body.cef_version),
                },
            )
            for case in positive
        ],
        negative_evidence=[case.raw for case in negative],
        description=spec.description,
    )
    source_values = [case.expected_event.event_source for case in positive]
    examples = [f"{source}{spec.extraction.envelope.terminator}" for source in source_values]
    snapshot = build_snapshot(
        literals=[ParserLiteral(
            name="RUBACKUP_603_TERMINATOR",
            values=[spec.extraction.envelope.terminator],
            negative_examples=[" Other: "],
            description="Literal separator between the source envelope and RuBackup CEF body",
        )],
        atoms=[
            Atom(
                name="RUBACKUP_603_IPV4",
                pattern=(
                    r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
                    r"(?:\.(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}"
                ),
                positive_examples=["192.0.2.1"],
                negative_examples=["not-an-ip"],
                description="IPv4 source token for the probe envelope",
            ),
            Atom(
                name="RUBACKUP_603_IPV6",
                pattern=r"(?=[0-9A-Fa-f:]*:[0-9A-Fa-f:]*)[0-9A-Fa-f:]+",
                positive_examples=["2001:db8::1"],
                negative_examples=["backup01.example.com"],
                description="Colon-bearing IPv6 source token for the probe envelope",
            ),
            Atom(
                name="RUBACKUP_603_HOSTNAME",
                pattern=r"(?=[A-Za-z0-9_.-]*[A-Za-z])[A-Za-z0-9_.-]+",
                positive_examples=["backup01.example.com"],
                negative_examples=["192.0.2.1"],
                description="Hostname source token containing at least one ASCII letter",
            ),
        ],
        composites=[Composite(
            name="RUBACKUP_603_ENVELOPE",
            pattern=(
                "(?:%{RUBACKUP_603_IPV4:source}|%{RUBACKUP_603_IPV6:source}|"
                "%{RUBACKUP_603_HOSTNAME:source})%{RUBACKUP_603_TERMINATOR}"
            ),
            positive_examples=examples,
            negative_examples=["not-a-source Other: "],
            description="Probe source alternatives and preserve the CEF remainder",
        )],
        parsers=[parser],
        family_descriptions={PARSER_FAMILY: spec.description},
        enrich=False,
    )
    report = validate_snapshot(snapshot)
    if not report["ok"]:
        raise NativeLoweringError(f"native_candidate_validation_failed:parser:{report['issues']}")
    return snapshot


def _transform_definitions() -> list[TransformDefinition]:
    return [
        TransformDefinition(
            name="split_slash_first",
            description="Select the exact first slash-delimited string segment",
            input_type="string",
            output_type="string",
            implementation="split_slash_first_v1",
            positive_examples=[
                TransformExample(input="alpha/beta/gamma", expected="alpha"),
                TransformExample(input="alpha", expected="alpha"),
            ],
            negative_examples=[
                TransformNegativeExample(input=None, error="invalid_field_type:expected=string"),
            ],
        ),
        TransformDefinition(
            name="iso_datetime",
            description="Parse ISO datetime and require explicit context timezone only for naive input",
            input_type="string",
            output_type="timestamp",
            implementation="iso_datetime_v1",
            positive_examples=[
                TransformExample(input="2026-12-18T12:00:00Z", expected="2026-12-18T12:00:00+00:00"),
                TransformExample(
                    input="2026-12-18 12:34:56",
                    expected="2026-12-18T12:34:56+03:00",
                    context=NormalizationContext(timezone="Europe/Moscow"),
                ),
            ],
            negative_examples=[
                TransformNegativeExample(input="not-a-timestamp", error="invalid_field_type:expected=timestamp"),
                TransformNegativeExample(input="2026-12-18 12:34:56", error="timestamp_requires_timezone"),
                TransformNegativeExample(
                    input="2026-12-18 12:34:56",
                    error="invalid_context:timezone",
                    context=NormalizationContext(timezone="Not/AZone"),
                ),
            ],
        ),
    ]


def _capture_source(path: str) -> str:
    return path.partition(".")[2]


def _operation_rules(
    operations: list[SemanticOperation],
) -> list[Rule]:
    by_output = {operation.output: operation for operation in operations}
    ip_consumers = {
        operation.source.name
        for operation in operations
        if isinstance(operation, IpConversion) and isinstance(operation.source, ValueReference)
    }
    rules = []
    for operation in operations:
        if isinstance(operation, StringConversion):
            operation_source = operation.source
            if not isinstance(operation_source, CaptureReference):
                _unsupported(f"native_unsupported_operation:string:value:{operation_source.name}")
            source = f"capture:$.{_capture_source(operation_source.path)}"
        elif isinstance(operation, SplitAndIndex):
            operation_source = operation.source
            if not isinstance(operation_source, CaptureReference):
                _unsupported(f"native_unsupported_operation:split_and_index:value:{operation.output}")
            if operation.output not in ip_consumers:
                _unsupported(
                    f"native_unsupported_operation:split_and_index:{operation.output}:empty_part_requires_ip_consumer"
                )
            source = f"transform:split_slash_first:$.{_capture_source(operation_source.path)}"
        elif isinstance(operation, IsoDateTimeConversion):
            operation_source = operation.source
            if not isinstance(operation_source, CaptureReference):
                _unsupported(f"native_unsupported_operation:iso_datetime:value:{operation.output}")
            source = f"transform:iso_datetime:$.{_capture_source(operation_source.path)}"
        elif isinstance(operation, IpConversion):
            operation_source = operation.source
            if isinstance(operation_source, CaptureReference):
                source = f"capture:$.{_capture_source(operation_source.path)}"
            else:
                upstream = by_output[operation_source.name]
                upstream_source = upstream.source
                if not isinstance(upstream, SplitAndIndex) or not isinstance(upstream_source, CaptureReference):
                    _unsupported(f"native_unsupported_operation:ip:value:{operation_source.name}")
                source = f"transform:split_slash_first:$.{_capture_source(upstream_source.path)}"
        else:
            _unsupported(f"native_unsupported_operation:{type(operation).__name__}:{operation.output}")
        rules.append(Rule(
            name=operation.output,
            field=operation.output,
            source=source,
            required=operation.required,
        ))
    return rules


def _normalization_snapshot(
    spec: SemanticRuleSpec,
    parser: RegistrySnapshot,
) -> NormalizationSnapshot:
    definition = parser.parsers[0]
    operations = list(spec.transformations)
    snapshot = NormalizationSnapshot(
        normalization_fields=[
            FieldDefinition(
                name=operation.output,
                type=operation.output_type,
                description=f"Typed logical value {operation.output} produced by {operation.kind}",
            )
            for operation in operations
        ],
        transforms=_transform_definitions(),
        normalization_profiles=[NormalizationDefinition(
            parser_id=PARSER_ID,
            parser_release=parser.version,
            parser_schema_version=parser_output_contract(definition, parser.version).schema_version,
            rules=_operation_rules(operations),
            required_fields=[operation.output for operation in operations if operation.required],
            allowed_fields=[operation.output for operation in operations],
            evidence=[
                NormalizationEvidenceCase(
                    raw=case.raw,
                    context=NormalizationContext(timezone=case.context.timezone),
                    expected=case.expected_values,
                    exact=True,
                    lineage_required=True,
                )
                for case in spec.evidence.cases
                if isinstance(case, PositiveEvidenceCase)
            ],
            negative_evidence=[
                case.raw for case in spec.evidence.cases if isinstance(case, NegativeEvidenceCase)
            ],
        )],
    ).identified()
    issues = validate_normalization(parser, snapshot)
    if issues:
        raise NativeLoweringError(f"native_candidate_validation_failed:normalization:{issues}")
    return snapshot


def _normalized(source: str, target: str, condition: str | None = None) -> MappingRule:
    return MappingRule(
        source=source,
        target=target,
        source_kind="normalized_field",
        condition=MappingCondition(format=condition) if condition is not None else None,
    )


def _constant(target: str, value: object) -> MappingRule:
    return MappingRule(source=None, target=target, constant=value, source_kind="constant")


def _mapping_rules(spec: SemanticRuleSpec) -> list[MappingRule]:
    message_id = spec.extraction.body.signature_id
    event_name = spec.extraction.body.name.replace(" ", "_")
    return [
        _normalized(spec.event.event_time, "time"),
        _constant("id", f"PT_Astra_RuBackup_syslog_{message_id}_{event_name}"),
        _constant("event_src.vendor", "astra"),
        _constant("event_src.title", "rubackup"),
        _constant("event_src.category", "Backup server"),
        _constant("action", "remove"),
        _constant("object", "resource"),
        _constant("status", "success"),
        _constant("importance", "info"),
        _constant("subject", "account"),
        _normalized(spec.event.account_name, "subject.account.name"),
        _constant("object.type", "pool group"),
        _normalized(spec.event.source_ip, "src.ip"),
        _normalized(spec.event.event_source, "event_src.ip", "ip"),
        _normalized(spec.event.event_source, "event_src.hostname", "hostname"),
        _constant("msgid", message_id),
    ]


def _observation(
    result: NormalizationResult,
    parser: RegistrySnapshot,
    normalization: NormalizationSnapshot,
) -> TaxonomyObservation:
    built = build_observation(
        result,
        parser_description=parser.parsers[0].description,
        family=parser.parsers[0].family,
        parser_release=parser.version,
        normalization_release=normalization.version,
        field_metadata=normalization.normalization_fields,
    )
    if not built.ok or built.observation is None:
        raise NativeLoweringError(f"native_candidate_validation_failed:observation:{built.errors}")
    return built.observation


def _taxonomy_snapshot(
    spec: SemanticRuleSpec,
    parser: RegistrySnapshot,
    normalization: NormalizationSnapshot,
    taxonomy: TaxonomySnapshot,
) -> TaxonomySnapshot:
    mappings = _mapping_rules(spec)
    unused = {
        "source_text": "Intermediate slash-first text; the typed source_ip field carries the endpoint meaning.",
    }
    evidence = []
    for case in spec.evidence.cases:
        if not isinstance(case, PositiveEvidenceCase):
            continue
        result = normalize(
            parser,
            normalization,
            PARSER_ID,
            case.raw,
            NormalizationContext(timezone=case.context.timezone),
        )
        if not result.ok:
            raise NativeLoweringError(f"native_candidate_validation_failed:mapping_input:{case.case_id}:{result.errors}")
        observation = _observation(result, parser, normalization)
        provisional = MappingDefinition.model_construct(
            parser_id=PARSER_ID,
            normalization_release=normalization.version,
            taxonomy=taxonomy.taxonomy,
            mappings=mappings,
            evidence=[],
            unused_normalized_reasons=unused,
        )
        mapped = apply_mapping(provisional, taxonomy, observation)
        if not mapped.ok:
            raise NativeLoweringError(
                f"native_candidate_validation_failed:mapping_evidence:{case.case_id}:{mapped.errors}"
            )
        evidence.append(MappingEvidenceCase(input=observation, expected_event=mapped.event))
    definition = MappingDefinition(
        parser_id=PARSER_ID,
        normalization_release=normalization.version,
        taxonomy=taxonomy.taxonomy,
        mappings=mappings,
        evidence=evidence,
        unused_normalized_reasons=unused,
    )
    candidate = taxonomy.model_copy(update={
        "version": 0,
        "mappings": [definition],
        "content_hash": "",
    }).identified()
    normalized_fields = {
        field.name
        for case in definition.evidence
        for field in case.input.normalized
    }
    issues = validate_mapping(definition, candidate, normalized_fields)
    if issues:
        raise NativeLoweringError(f"native_candidate_validation_failed:taxonomy:{issues}")
    return candidate


def _check_supported_shape(spec: SemanticRuleSpec) -> None:
    if spec.rule_id != PARSER_ID:
        _unsupported(f"native_unsupported_operation:rule_id:{spec.rule_id}")
    alternatives = spec.extraction.envelope.alternatives
    if {item.format for item in alternatives} != {"ipv4", "ipv6", "hostname"} or any(
        item.capture != "envelope.source" for item in alternatives
    ):
        _unsupported("native_unsupported_operation:envelope_alternatives")
    body = spec.extraction.body
    identity = (body.device_vendor, body.device_product, body.signature_id, body.name)
    if identity != ("RuBackup", "RuBackup", "603", "Pool group deleted"):
        _unsupported("native_unsupported_operation:rubackup_cef_identity")
    if spec.event.product != "Astra RuBackup":
        _unsupported(f"native_unsupported_operation:product:{spec.event.product}")


def lower_native(spec: SemanticRuleSpec, taxonomy: TaxonomySnapshot) -> NativeCandidate:
    """Compile a Semantic RuleSpec into validated version-zero Native registry artifacts."""
    identified = spec.identified()
    _check_supported_shape(identified)
    reference = taxonomy.identified()
    if reference.taxonomy != COORDINATED_TAXONOMY:
        _unsupported(f"native_taxonomy_mismatch:expected={COORDINATED_TAXONOMY}:actual={reference.taxonomy}")
    parser = _parser_snapshot(identified, _capture_names(identified))
    normalization = _normalization_snapshot(identified, parser)
    candidate_taxonomy = _taxonomy_snapshot(identified, parser, normalization, reference)
    return NativeCandidate(
        spec_hash=identified.content_hash,
        evidence_hash=identified.evidence_hash,
        backend_version=NATIVE_BACKEND_VERSION,
        taxonomy_reference_hash=reference.content_hash,
        parser=parser,
        normalization=normalization,
        taxonomy=candidate_taxonomy,
    )


def _neutral_event(spec: SemanticRuleSpec, result: NormalizationResult) -> ExpectedEventFacts:
    return ExpectedEventFacts(
        event_kind=spec.event.event_kind,
        actor=spec.event.actor,
        account_name=cast(str | None, result.normalized.get(spec.event.account_name)),
        operation=spec.event.operation,
        object_kind=spec.event.object_kind,
        result=spec.event.result,
        product=spec.event.product,
        source_category=spec.event.source_category,
        importance=spec.event.importance,
        event_source=cast(str, result.normalized[spec.event.event_source]),
        source_ip=cast(str | None, result.normalized.get(spec.event.source_ip)),
        event_time=cast(str, result.normalized[spec.event.event_time]),
    )


def _negative_category(result: NormalizationResult) -> str:
    errors = result.errors
    if any(
        "missing_required_fields:eventTime" in error
        or "missing_source_path:/eventTime" in error
        or "missing_required_normalized_field:event_time" in error
        for error in errors
    ):
        return "missing_required_value"
    if any("invalid_field_type" in error or "timestamp_requires_" in error for error in errors):
        return "invalid_capture"
    if any(error.startswith("parser_context_not_proven:") for error in errors):
        return "no_match"
    if result.ok:
        return "accepted"
    return "invalid_capture"


def _mismatch(case_id: str, detail: str) -> str:
    return f"native_replay_mismatch:{case_id}:{detail}"


def _replay_positive(
    spec: SemanticRuleSpec,
    candidate: NativeCandidate,
    case: PositiveEvidenceCase,
    expected_target: dict[str, object],
) -> NativeReplayCase:
    result = normalize(
        candidate.parser,
        candidate.normalization,
        PARSER_ID,
        case.raw,
        NormalizationContext(timezone=case.context.timezone),
    )
    reverse = {native: path for path, native in _capture_names(spec).items()}
    captures = {
        reverse[native]: value
        for native, value in result.captures.items()
        if native in reverse
    }
    values = {
        operation.output: result.normalized[operation.output]
        for operation in spec.transformations
        if operation.output in result.normalized
    }
    errors = list(result.errors)
    event = None
    observation = None
    mapping = None
    if result.ok:
        event = _neutral_event(spec, result)
        if not same_value(captures, case.expected_captures):
            errors.append(_mismatch(case.case_id, "captures"))
        if not same_value(values, case.expected_values):
            errors.append(_mismatch(case.case_id, "values"))
        if event != case.expected_event:
            errors.append(_mismatch(case.case_id, "event_facts"))
        observation = _observation(result, candidate.parser, candidate.normalization)
        definition = candidate.taxonomy.mappings[0]
        mapping = apply_mapping(definition, candidate.taxonomy, observation)
        errors.extend(mapping.errors)
        if not same_value(mapping.event, expected_target):
            errors.append(_mismatch(case.case_id, "target_event"))
    return NativeReplayCase(
        case_id=case.case_id,
        kind="positive",
        ok=not errors and mapping is not None and mapping.ok,
        captures=captures,
        values=values,
        event=event,
        normalization=result,
        observation=observation,
        mapping=mapping,
        expected_error=None,
        errors=errors,
    )


def _replay_negative(
    spec: SemanticRuleSpec,
    candidate: NativeCandidate,
    case: NegativeEvidenceCase,
) -> NativeReplayCase:
    result = normalize(
        candidate.parser,
        candidate.normalization,
        PARSER_ID,
        case.raw,
        NormalizationContext(timezone=case.context.timezone),
    )
    reverse = {native: path for path, native in _capture_names(spec).items()}
    captures = {
        reverse[native]: value
        for native, value in result.captures.items()
        if native in reverse
    }
    values = {
        operation.output: result.normalized[operation.output]
        for operation in spec.transformations
        if operation.output in result.normalized
    }
    actual = _negative_category(result)
    matched = not result.ok and actual == case.expected_error
    errors = [] if matched else [
        _mismatch(case.case_id, f"expected={case.expected_error}:actual={actual}:engine={result.errors}")
    ]
    return NativeReplayCase(
        case_id=case.case_id,
        kind="negative",
        ok=matched,
        captures=captures,
        values=values,
        event=None,
        normalization=result,
        observation=None,
        mapping=None,
        expected_error=case.expected_error,
        errors=errors,
    )


def replay_native(candidate: NativeCandidate, spec: SemanticRuleSpec) -> NativeReplayReport:
    """Replay exact semantic and target evidence exclusively through existing Native engines."""
    identified = spec.identified()
    if candidate.spec_hash != identified.content_hash or candidate.evidence_hash != identified.evidence_hash:
        raise NativeLoweringError(f"native_spec_identity_mismatch:{identified.rule_id}")
    cases = []
    positive_index = 0
    for case in identified.evidence.cases:
        if isinstance(case, PositiveEvidenceCase):
            expected_target = candidate.taxonomy.mappings[0].evidence[positive_index].expected_event
            positive_index += 1
            cases.append(_replay_positive(identified, candidate, case, expected_target))
        else:
            cases.append(_replay_negative(identified, candidate, case))
    return NativeReplayReport(
        ok=all(case.ok for case in cases),
        spec_hash=identified.content_hash,
        evidence_hash=identified.evidence_hash,
        taxonomy_reference_hash=candidate.taxonomy_reference_hash,
        cases=cases,
    )
