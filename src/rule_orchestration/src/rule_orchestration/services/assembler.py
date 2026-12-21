"""Assemble coordinated agent payloads without importing agent runtimes or payload classes."""

from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import TypeAdapter
from mp_siem_sdk import MpGraphArtifact, MpSiemSdkConfig, MpValidationReport

from rule_orchestration.domain.models.bundle import RuleBundle
from rule_orchestration.domain.models.evidence import EvidenceCorpus
from rule_orchestration.domain.models.extraction import ExtractionGraph
from rule_orchestration.domain.models.facts import EventFacts
from rule_orchestration.domain.models.operations import SemanticOperation
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.mp_siem import MpSiemBackend, MpSiemRun
from rule_orchestration.services.native import NativeBackend, NativeRun, load_mp_siem_28_taxonomy


PayloadMapping = Mapping[str, object]
"""JSON-compatible package-local agent payload; no agent Python model is required."""

_OPERATION_LIST = TypeAdapter(list[SemanticOperation])
_PAYLOAD_FIELDS = {
    "parser": {"rule_id", "description", "extraction"},
    "normalization": {"rule_id", "transformations"},
    "taxonomy": {"rule_id", "event"},
}


@dataclass(frozen=True)
class AgentCandidateRun:
    """Canonical spec, both deterministic backend results and their final coordinated bundle."""

    spec: SemanticRuleSpec
    mp: MpSiemRun
    native: NativeRun
    bundle: RuleBundle


def _check_shape(payload: PayloadMapping, source: str) -> None:
    if not isinstance(payload, Mapping):
        raise ValueError(f"coordinated_payload_invalid:{source}:expected_mapping")
    expected = _PAYLOAD_FIELDS[source]
    actual = set(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise ValueError(f"coordinated_payload_invalid:{source}:missing={missing}:extra={extra}")


def _require_evidence(evidence: EvidenceCorpus | None) -> EvidenceCorpus:
    if not isinstance(evidence, EvidenceCorpus):
        raise ValueError("coordinated_evidence_required")
    if not evidence.cases:
        raise ValueError("coordinated_evidence_empty")
    return evidence


def assemble_agent_candidate(
    parser_payload: PayloadMapping,
    normalization_payload: PayloadMapping,
    taxonomy_payload: PayloadMapping,
    *,
    evidence: EvidenceCorpus | None,
) -> SemanticRuleSpec:
    """Validate three JSON-compatible payloads and return one identified canonical RuleSpec.

    This is onboarding/reuse of submitted candidates, not clean-slate generation or an agent loop.
    Canonical Pydantic/domain errors deliberately propagate for invalid references and value types.
    """
    corpus = _require_evidence(evidence)
    _check_shape(parser_payload, "parser")
    _check_shape(normalization_payload, "normalization")
    _check_shape(taxonomy_payload, "taxonomy")

    rule_id = parser_payload["rule_id"]
    for source, payload in (
        ("normalization", normalization_payload),
        ("taxonomy", taxonomy_payload),
    ):
        if payload["rule_id"] != rule_id:
            raise ValueError(
                f"coordinated_rule_id_mismatch:{source}:expected={rule_id}:actual={payload['rule_id']}"
            )

    extraction = ExtractionGraph.model_validate(parser_payload["extraction"])
    transformations = _OPERATION_LIST.validate_python(normalization_payload["transformations"])
    event = EventFacts.model_validate(taxonomy_payload["event"])
    return SemanticRuleSpec.model_validate({
        "rule_id": rule_id,
        "description": parser_payload["description"],
        "extraction": extraction,
        "transformations": transformations,
        "event": event,
        "evidence": corpus,
    }).identified()


def run_agent_candidate(
    parser_payload: PayloadMapping,
    normalization_payload: PayloadMapping,
    taxonomy_payload: PayloadMapping,
    *,
    evidence: EvidenceCorpus | None,
    mp_artifact: MpGraphArtifact | None = None,
    mp_formula: str | None = None,
    mp_validation: MpValidationReport | None = None,
    mp_config: MpSiemSdkConfig | None = None,
) -> AgentCandidateRun:
    """Run deterministic assembly or consume one already validated official MP artifact."""
    spec = assemble_agent_candidate(
        parser_payload,
        normalization_payload,
        taxonomy_payload,
        evidence=evidence,
    )
    taxonomy = load_mp_siem_28_taxonomy()
    candidate = RuleController.create_bundle(spec)
    supplied = (mp_artifact, mp_formula, mp_validation)
    if any(item is not None for item in supplied) and not all(item is not None for item in supplied):
        raise ValueError("coordinated_payload_invalid:mp_artifact:formula_graph_validation")
    if any(item is not None for item in supplied) and mp_config is None:
        raise ValueError("coordinated_payload_invalid:mp_config:required")
    if mp_artifact is not None and mp_formula is not None and mp_validation is not None:
        assert mp_config is not None
        mp = MpSiemBackend.supply(candidate, mp_formula, mp_artifact, mp_validation, mp_config)
    else:
        if mp_config is not None:
            raise ValueError("coordinated_payload_invalid:mp_config:artifact_required")
        mp = MpSiemBackend.run(candidate, taxonomy)
    native = NativeBackend.run(mp.bundle, taxonomy)
    return AgentCandidateRun(spec=spec, mp=mp, native=native, bundle=native.bundle)
