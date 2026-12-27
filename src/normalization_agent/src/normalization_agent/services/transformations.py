"""Normalization-owned bundled transformation controller with Parser escalation and replay closing."""

from collections.abc import Callable
import json
import logging
from typing import cast

from agent_core.requirements import RequirementEnvelope, expected_revision_error, merge_checkpoint
from normalization_agent.domain.models.registry import NormalizationContext
from normalization_agent.domain.models.transformations import (
    SemanticCapability,
    TransformationRequirement,
    TransformationStatus,
    TransformationTransition,
)
from normalization_agent.engine.normalize import same_value
from normalization_agent.storage import transformations as requirement_repository
from normalization_agent.storage.db import Session, engine, session_scope, utcnow
from parser_agent.engine import pointer_value
from parser_agent.domain.models.requirements import ExtractionContract, ExtractionGolden, ExtractionRequirement


CapabilityResolver = Callable[[TransformationRequirement], dict]
NormalizationResearchRunner = Callable[[TransformationRequirement, Callable[[dict], None]], dict]
NormalizationReplayRunner = Callable[[TransformationRequirement, int], dict]
ParserCreate = Callable[[dict], dict]
ParserExecute = Callable[[str, int | None, str | None], dict]

LOGGER = logging.getLogger("normalization_agent.requirements")
_MISSING = object()
_LOG_FIELDS = frozenset({
    "requirement_id",
    "parent_requirement_id",
    "parser_requirement_id",
    "runtime_run_id",
    "case_id",
    "research_id",
    "parser_release",
    "normalization_release",
    "revision",
    "status",
    "from_status",
    "to_status",
    "stage",
    "capability",
    "capabilities",
    "field",
    "satisfied",
    "capture_proven",
    "reason",
    "ok",
    "exception_type",
})


def _example_context(example) -> NormalizationContext:
    return example.context or NormalizationContext()


def _capture_value(captures: dict, source: str) -> tuple[object, str | None]:
    path = "/" + source[2:] if source.startswith("$.") else source
    return pointer_value(captures, path)


def prove_capability(service, capability: SemanticCapability, *, parser_id: str, candidates: list[str] | None = None) -> dict:
    """Prove one semantic field with type-strict values, exact lineage and original context."""
    observations = [
        service.normalize(parser_id, example.raw, _example_context(example))
        for example in capability.evidence
    ]
    field_types = {field.name: field for field in service.snapshot.normalization_fields}
    available = candidates
    if available is None:
        available = sorted({key for result in observations for key in result.get("normalized", {})})
    source_capture = capability.expected_contract.source_capture
    required_domain = capability.expected_contract.allowed_values

    def domain_matches(candidate: str) -> bool:
        if required_domain is None:
            return True
        definition = field_types.get(candidate)
        actual_domain = None if definition is None else definition.allowed_values
        if actual_domain is None or len(actual_domain) != len(required_domain):
            return False
        return (
            all(any(same_value(actual, required) for required in required_domain) for actual in actual_domain)
            and all(any(same_value(actual, required) for actual in actual_domain) for required in required_domain)
        )

    def matches(result: dict, example, candidate: str) -> bool:
        if not result.get("ok"):
            return False
        normalized = result.get("normalized", {})
        actual = normalized.get(candidate, _MISSING)
        if actual is _MISSING:
            if not capability.expected_contract.nullable:
                return False
            actual = None
        if actual is None and not capability.expected_contract.nullable:
            return False
        if not same_value(actual, example.value):
            return False
        minimum = capability.expected_contract.minimum
        maximum = capability.expected_contract.maximum
        if actual is not None and (minimum is not None or maximum is not None):
            if isinstance(actual, bool) or not isinstance(actual, (int, float)):
                return False
            if minimum is not None and actual < minimum or maximum is not None and actual > maximum:
                return False
        definition = field_types.get(candidate)
        if definition is None or definition.type != capability.expected_contract.type or not domain_matches(candidate):
            return False
        if source_capture is None:
            return True
        return any(
            item.get("field") == candidate and source_capture in (item.get("source_values") or {})
            for item in result.get("lineage", [])
        )

    field = next(
        (
            candidate
            for candidate in available
            if all(matches(result, example, candidate) for result, example in zip(observations, capability.evidence, strict=True))
        ),
        None,
    )
    capture_proven = False
    if source_capture is not None:
        capture_proven = all(
            result.get("ok")
            and error is None
            and same_value(value, example.source_value if example.source_value is not None else example.value)
            for result, example in zip(observations, capability.evidence, strict=True)
            for value, error in [_capture_value(result.get("captures", {}), source_capture)]
        )
    return {"field": field, "capture_proven": capture_proven, "observations": observations}


def proof_case(result: dict) -> dict:
    """Sanitized exact replay evidence with lineage and no duplicated RAW payload."""
    return {
        "ok": result.get("ok"),
        "normalized": result.get("normalized", {}),
        "lineage": result.get("lineage", []),
        "context": result.get("context", {}),
        "errors": result.get("errors", []),
    }


def _log_event(event: str, **fields: object) -> None:
    """Emit stable lifecycle metadata only; upstream/model/RAW text stays out of external logs."""
    safe = {key: fields[key] for key in sorted(_LOG_FIELDS.intersection(fields))}
    LOGGER.info(json.dumps({"event": event, **safe}, ensure_ascii=False, default=str))


def create_requirement(requirement: TransformationRequirement) -> dict:
    requirement = requirement.identified()
    with session_scope() as session:
        result = requirement_repository.save_requirement(session, requirement)
    _log_event(
        "normalization_requirement_created",
        requirement_id=requirement.requirement_id,
        runtime_run_id=requirement.runtime_run_id,
        status=requirement.status,
        revision=requirement.revision,
        capabilities=len(requirement.capabilities),
        ok=result.get("ok"),
    )
    return result


def get_requirement(requirement_id: str) -> dict | None:
    with Session(engine()) as session:
        requirement = requirement_repository.get_requirement(session, requirement_id)
        return None if requirement is None else requirement.model_dump(mode="json")


def list_requirements(
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    parent_requirement_id: str | None = None,
    parser_id: str | None = None,
    limit: int = 100,
) -> list[dict]:
    with Session(engine()) as session:
        return requirement_repository.list_requirements(
            session,
            status=status,
            runtime_run_id=runtime_run_id,
            parent_requirement_id=parent_requirement_id,
            parser_id=parser_id,
            limit=max(1, min(limit, 100)),
        )


def _transition(
    requirement_id: str,
    target: TransformationStatus,
    *,
    note: str,
    parser_requirement_id: str | None = None,
    parser_release: int | None = None,
    normalization_release: int | None = None,
    normalization_field: str | None = None,
    checkpoint: dict | None = None,
    readback: dict | None = None,
) -> dict:
    with session_scope() as session:
        current = requirement_repository.get_requirement(session, requirement_id)
        if current is None:
            return {"ok": False, "error": "requirement_not_found"}
        parser_version = current.parser_release if parser_release is None else parser_release
        normalization_version = current.normalization_release if normalization_release is None else normalization_release
        event = TransformationTransition(
            from_status=current.status,
            to_status=target,
            at=utcnow(),
            parser_release=parser_version,
            normalization_release=normalization_version,
            note=note,
        )
        updated = current.model_copy(update={
            "status": target,
            "parser_requirement_id": (
                current.parser_requirement_id if parser_requirement_id is None else parser_requirement_id
            ),
            "parser_release": parser_version,
            "normalization_release": normalization_version,
            "normalization_field": current.normalization_field if normalization_field is None else normalization_field,
            "revision": current.revision + 1,
            "history": [*current.history, event],
            "checkpoint": merge_checkpoint(current.checkpoint, checkpoint, nested_keys=("capabilities",)),
            "readback_evidence": current.readback_evidence if readback is None else readback,
        })
        result = requirement_repository.update_requirement(session, updated)
    _log_event(
        "normalization_requirement_transition",
        requirement_id=requirement_id,
        runtime_run_id=current.runtime_run_id,
        from_status=current.status,
        to_status=target,
        note=note,
        stage=None if checkpoint is None else checkpoint.get("stage"),
        case_id=None if checkpoint is None else checkpoint.get("case_id"),
        revision=current.revision + 1,
        ok=result.get("ok"),
    )
    return result


def checkpoint_requirement(requirement_id: str, target: TransformationStatus, checkpoint: dict, *, note: str) -> dict:
    return _transition(requirement_id, target, checkpoint=checkpoint, note=note)


def _capability_view(current: TransformationRequirement, capability: SemanticCapability) -> TransformationRequirement:
    return current.model_copy(update={
        "semantic_capability": capability.semantic_capability,
        "expected_contract": capability.expected_contract,
        "evidence": capability.evidence,
        "capabilities": [capability],
    })


def _parser_extraction_payload(
    current: TransformationRequirement,
    capability: SemanticCapability,
    fallback_field: str,
) -> dict:
    """Project semantic output requirements into Parser-owned capture requirements without contract drift."""
    source_capture = capability.expected_contract.source_capture
    source_values = [
        item.source_value if item.source_value is not None else item.value
        for item in capability.evidence
    ]

    def source_type(value: object) -> str:
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, int):
            return "integer"
        if isinstance(value, float):
            return "number"
        if isinstance(value, str):
            return "string"
        if value is None:
            return capability.expected_contract.type
        return "json"

    source_types = {source_type(value) for value in source_values}
    parser_type = source_types.pop() if len(source_types) == 1 else "json"
    parser_field = source_capture[2:] if source_capture is not None else fallback_field
    expected = ExtractionContract(
        type=parser_type,
        nullable=capability.expected_contract.nullable,
        minimum=capability.expected_contract.minimum if parser_type == capability.expected_contract.type else None,
        maximum=capability.expected_contract.maximum if parser_type == capability.expected_contract.type else None,
        grammar=capability.expected_contract.grammar,
        source_capture=source_capture,
        keep_raw=capability.expected_contract.keep_raw,
    )
    requirement = ExtractionRequirement(
        parent_requirement_id=current.requirement_id,
        causation_ids=[*current.causation_ids, current.requirement_id],
        runtime_run_id=current.runtime_run_id,
        parser_id=current.parser_id,
        field=parser_field,
        expected_contract=expected,
        evidence=[item.raw for item in capability.evidence],
        golden_tests=[
            ExtractionGolden(
                raw=item.raw,
                expected={
                    parser_field: item.source_value if item.source_value is not None else item.value,
                },
            )
            for item in capability.evidence
        ],
        blocking=current.blocking,
        base_parser_release=current.base_parser_release,
    )
    payload = requirement.model_dump(mode="json")
    return {
        key: payload[key]
        for key in (
            "parent_requirement_id",
            "causation_ids",
            "runtime_run_id",
            "parser_id",
            "field",
            "expected_contract",
            "evidence",
            "golden_tests",
            "blocking",
            "base_parser_release",
        )
    }


def execute_requirement(
    requirement_id: str,
    *,
    expected_revision: int | None = None,
    capability_resolver: CapabilityResolver,
    parser_create: ParserCreate,
    parser_execute: ParserExecute,
    research_runner: NormalizationResearchRunner,
    replay_runner: NormalizationReplayRunner,
) -> dict:
    """Resolve all capabilities, then run one bundled research/replay and close atomically."""
    with Session(engine()) as session:
        current = requirement_repository.get_requirement(session, requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    revision_error = expected_revision_error(cast(RequirementEnvelope, current), expected_revision)
    if revision_error is not None:
        return revision_error
    _log_event(
        "normalization_requirement_execute_started",
        requirement_id=requirement_id,
        runtime_run_id=current.runtime_run_id,
        status=current.status,
        revision=current.revision,
        capabilities=len(current.capabilities),
    )
    if current.status == "succeeded":
        return {"ok": True, "requirement": current.model_dump(mode="json"), "deduplicated": True}
    if current.status not in {"running", "waiting_parser"}:
        started = _transition(requirement_id, "running", note="Semantic capability bundle resolution started")
        if not started.get("ok"):
            return started
        current = TransformationRequirement.model_validate(started["requirement"])

    parser_release = current.parser_release
    normalization_release = current.normalization_release
    resolved_fields: dict[str, str] = {}
    resolved_releases: dict[str, int] = {}
    needs_research = False

    for capability in current.capabilities:
        name = capability.semantic_capability
        saved = current.checkpoint.get("capabilities", {}).get(name, {})
        if saved.get("status") == "succeeded" and saved.get("field"):
            resolved_fields[name] = saved["field"]
            resolved_releases[name] = saved.get("normalization_release", normalization_release)
            continue
        if saved.get("status") == "parser_succeeded" and saved.get("field"):
            needs_research = True
            resolved_fields[name] = saved["field"]
            parser_release = max(parser_release, saved.get("parser_release", parser_release))
            continue
        view = _capability_view(current, capability)
        try:
            resolved = capability_resolver(view)
        except Exception as error:
            return _transition(
                requirement_id,
                "failed",
                note=f"capability_resolution_failed:{name}:{type(error).__name__}",
                checkpoint={
                    "stage": "capability_resolution_failed",
                    "capabilities": {name: {
                        "status": "failed",
                        "exception_type": type(error).__name__,
                    }},
                },
            )
        _log_event(
            "normalization_capability_resolved",
            requirement_id=requirement_id,
            runtime_run_id=current.runtime_run_id,
            capability=name,
            satisfied=bool(resolved.get("satisfied")),
            capture_proven=bool(resolved.get("capture_proven")),
            field=resolved.get("field"),
        )
        if resolved.get("satisfied"):
            resolved_fields[name] = resolved["field"]
            resolved_releases[name] = resolved["normalization_release"]
            parser_release = max(parser_release, resolved.get("parser_release", parser_release))
            continue
        if resolved.get("capture_proven") is True:
            # Existing exact capture evidence needs a Normalization transform, not Parser research.
            needs_research = True
            resolved_fields[name] = resolved["field"]
            parser_release = max(parser_release, resolved.get("parser_release", parser_release))
            _log_event(
                "normalization_parser_escalation_skipped",
                requirement_id=requirement_id,
                runtime_run_id=current.runtime_run_id,
                capability=name,
                reason="capture_proven",
            )
            continue

        needs_research = True
        parser_field = resolved["field"]
        parser_requirement_id = saved.get("parser_requirement_id")
        if parser_requirement_id is None and name == current.semantic_capability:
            parser_requirement_id = current.parser_requirement_id
        if parser_requirement_id is None:
            try:
                created = parser_create(_parser_extraction_payload(current, capability, parser_field))
            except ValueError as error:
                created = {"ok": False, "error": str(error), "exception_type": type(error).__name__}
            except Exception as error:
                created = {
                    "ok": False,
                    "error": "requirement_research_failed",
                    "exception_type": type(error).__name__,
                }
            _log_event(
                "normalization_parser_requirement_created",
                requirement_id=requirement_id,
                runtime_run_id=current.runtime_run_id,
                capability=name,
                ok=bool(created.get("ok")),
                error=created.get("error"),
                exception_type=created.get("exception_type"),
            )
            if not created.get("ok") or not created.get("requirement", {}).get("requirement_id"):
                return _transition(
                    requirement_id,
                    "failed",
                    note=str(created.get("error", "requirement_research_failed")),
                    checkpoint={
                        "stage": "parser_create_failed",
                        "capabilities": {name: {
                            "status": "parser_create_failed",
                            "upstream": created,
                        }},
                    },
                )
            parser_requirement_id = created["requirement"]["requirement_id"]
            saved["parser_revision"] = created["requirement"]["revision"]
        waiting = _transition(
            requirement_id,
            "waiting_parser",
            note=f"Parser extraction required for {name}",
            parser_requirement_id=parser_requirement_id if name == current.semantic_capability else None,
            checkpoint={
                "stage": "waiting_parser",
                "capabilities": {name: {
                    "status": "waiting_parser",
                    "parser_requirement_id": parser_requirement_id,
                    "parser_revision": saved.get("parser_revision", 0),
                }},
            },
        )
        if not waiting.get("ok"):
            return waiting
        current = TransformationRequirement.model_validate(waiting["requirement"])
        try:
            upstream = parser_execute(
                parser_requirement_id,
                saved.get("parser_revision"),
                current.runtime_run_id,
            )
        except Exception as error:
            upstream = {
                "ok": False,
                "error": "requirement_research_failed",
                "exception_type": type(error).__name__,
            }
        _log_event(
            "normalization_parser_requirement_executed",
            requirement_id=requirement_id,
            runtime_run_id=current.runtime_run_id,
            capability=name,
            ok=bool(upstream.get("ok")),
            error=upstream.get("error"),
            exception_type=upstream.get("exception_type"),
        )
        if not upstream.get("ok"):
            upstream_status = (upstream.get("requirement") or {}).get("status")
            if upstream_status in {"pending", "running", "waiting_parser"}:
                return {
                    "ok": False,
                    "error": "parser_requirement_pending",
                    "requirement": current.model_dump(mode="json"),
                    "upstream": upstream,
                }
            return _transition(
                requirement_id,
                "failed",
                note=str(upstream.get("error", "requirement_research_failed")),
                checkpoint={
                    "stage": "parser_execution_failed",
                    "capabilities": {name: {"status": "failed", "upstream": upstream}},
                },
            )
        upstream_requirement = upstream["requirement"]
        parser_release = upstream_requirement["parser_release"]
        resolved_fields[name] = parser_field
        resumed = _transition(
            requirement_id,
            "running",
            note=f"Parser extraction closed for {name}",
            parser_release=parser_release,
            checkpoint={
                "stage": "parser_succeeded",
                "capabilities": {name: {
                    "status": "parser_succeeded",
                    "parser_requirement_id": parser_requirement_id,
                    "parser_release": parser_release,
                    "field": parser_field,
                    "upstream_readback": upstream.get("readback"),
                }},
            },
        )
        if not resumed.get("ok"):
            return resumed
        current = TransformationRequirement.model_validate(resumed["requirement"])

    if needs_research:
        def checkpoint(values: dict) -> None:
            saved = checkpoint_requirement(requirement_id, "running", values, note="Normalization bundle research checkpoint")
            if not saved.get("ok"):
                raise RuntimeError(saved.get("error", "requirement_revision_conflict"))

        _log_event(
            "normalization_requirement_research_started",
            requirement_id=requirement_id,
            runtime_run_id=current.runtime_run_id,
            capabilities=len(current.capabilities),
        )
        try:
            researched = research_runner(current, checkpoint)
        except Exception as error:
            return _transition(
                requirement_id,
                "failed",
                note=f"research_failed:{type(error).__name__}",
                parser_release=parser_release,
                checkpoint={"stage": "research_failed", "exception_type": type(error).__name__},
            )
        _log_event(
            "normalization_requirement_research_finished",
            requirement_id=requirement_id,
            runtime_run_id=current.runtime_run_id,
            ok=bool(researched.get("ok")),
            error=researched.get("error"),
            exception_type=researched.get("exception_type"),
            case_id=researched.get("case_id"),
            research_id=researched.get("research_id"),
            normalization_release=researched.get("normalization_release"),
        )
        if not researched.get("ok"):
            return _transition(
                requirement_id,
                "failed",
                note=str(researched.get("error", "requirement_research_failed")),
                parser_release=parser_release,
                checkpoint={"stage": "research_failed", "result": researched},
            )
        normalization_release = researched.get("normalization_release")
        researched_fields = researched.get("normalization_fields") or {}
        for name in resolved_fields:
            actual = researched_fields.get(name) or researched.get("normalization_field")
            if actual:
                resolved_fields[name] = actual
        checkpoint({
            "stage": "research_succeeded",
            "case_id": researched.get("case_id"),
            "research_id": researched.get("research_id"),
            "draft_id": researched.get("draft_id"),
            "normalization_release": normalization_release,
            "normalization_fields": resolved_fields,
        })
    else:
        normalization_release = max(resolved_releases.values(), default=normalization_release)

    if not isinstance(normalization_release, int) or any(not field for field in resolved_fields.values()):
        return _transition(
            requirement_id,
            "failed",
            note="requirement_readback_required",
            parser_release=parser_release,
            checkpoint={"stage": "field_identity_unresolved", "normalization_fields": resolved_fields},
        )
    normalization_field = resolved_fields.get(current.primary_capability)
    prepared = _transition(
        requirement_id,
        "running",
        note="Bundle field identities resolved",
        parser_release=parser_release,
        normalization_release=normalization_release,
        normalization_field=normalization_field,
        checkpoint={
            "capabilities": {
                name: {"field": field, "normalization_release": normalization_release}
                for name, field in resolved_fields.items()
            },
        },
    )
    if not prepared.get("ok"):
        return prepared
    current = TransformationRequirement.model_validate(prepared["requirement"])
    try:
        replayed = replay_runner(current, normalization_release)
    except Exception as error:
        return _transition(
            requirement_id,
            "failed",
            note=f"replay_failed:{type(error).__name__}",
            parser_release=parser_release,
            normalization_release=normalization_release,
            normalization_field=normalization_field,
            checkpoint={"stage": "replay_failed", "exception_type": type(error).__name__},
        )
    readback = replayed.get("readback") if isinstance(replayed, dict) else None
    if not replayed.get("ok") or not isinstance(readback, dict):
        return _transition(
            requirement_id,
            "failed",
            note=str(replayed.get("error", "requirement_replay_failed")),
            parser_release=parser_release,
            normalization_release=normalization_release,
            normalization_field=normalization_field,
            checkpoint={"stage": "replay_failed", "result": replayed},
        )
    closed = _transition(
        requirement_id,
        "succeeded",
        note="Exact bundled normalized replay and read-back passed",
        parser_release=parser_release,
        normalization_release=normalization_release,
        normalization_field=normalization_field,
        checkpoint={"stage": "replay_passed"},
        readback=readback,
    )
    if closed.get("ok"):
        closed["readback"] = readback
    return closed
