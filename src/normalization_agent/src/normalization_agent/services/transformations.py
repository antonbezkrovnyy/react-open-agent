"""Normalization-owned bundled transformation controller with Parser escalation and replay closing."""

from collections.abc import Callable

from normalization_agent.domain.models.transformations import (
    SemanticCapability,
    TransformationRequirement,
    TransformationStatus,
    TransformationTransition,
)
from normalization_agent.storage import transformations as requirement_repository
from normalization_agent.storage.db import Session, engine, session_scope, utcnow


CapabilityResolver = Callable[[TransformationRequirement], dict]
NormalizationResearchRunner = Callable[[TransformationRequirement, Callable[[dict], None]], dict]
NormalizationReplayRunner = Callable[[TransformationRequirement, int], dict]
ParserCreate = Callable[[dict], dict]
ParserExecute = Callable[[str, int | None, str | None], dict]


def create_requirement(requirement: TransformationRequirement) -> dict:
    requirement = requirement.identified()
    with session_scope() as session:
        return requirement_repository.save_requirement(session, requirement)


def get_requirement(requirement_id: str) -> dict | None:
    with Session(engine()) as session:
        requirement = requirement_repository.get_requirement(session, requirement_id)
        return None if requirement is None else requirement.model_dump(mode="json")


def list_requirements(
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    parent_requirement_id: str | None = None,
    limit: int = 100,
) -> list[dict]:
    with Session(engine()) as session:
        return requirement_repository.list_requirements(
            session,
            status=status,
            runtime_run_id=runtime_run_id,
            parent_requirement_id=parent_requirement_id,
            limit=max(1, min(limit, 100)),
        )


def _merged_checkpoint(current: dict, update: dict | None) -> dict:
    merged = dict(current)
    for key, value in (update or {}).items():
        if key == "capabilities" and isinstance(value, dict):
            capabilities = dict(merged.get("capabilities", {}))
            for capability, state in value.items():
                capabilities[capability] = {**capabilities.get(capability, {}), **state}
            merged["capabilities"] = capabilities
        else:
            merged[key] = value
    return merged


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
            "checkpoint": _merged_checkpoint(current.checkpoint, checkpoint),
            "readback_evidence": current.readback_evidence if readback is None else readback,
        })
        return requirement_repository.update_requirement(session, updated)


def checkpoint_requirement(requirement_id: str, target: TransformationStatus, checkpoint: dict, *, note: str) -> dict:
    return _transition(requirement_id, target, checkpoint=checkpoint, note=note)


def _capability_view(current: TransformationRequirement, capability: SemanticCapability) -> TransformationRequirement:
    return current.model_copy(update={
        "semantic_capability": capability.semantic_capability,
        "expected_contract": capability.expected_contract,
        "evidence": capability.evidence,
    })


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
    if expected_revision is not None and current.revision != expected_revision:
        return {
            "ok": False,
            "error": "requirement_revision_conflict",
            "expected_revision": expected_revision,
            "actual_revision": current.revision,
        }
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
            )
        if resolved.get("satisfied"):
            resolved_fields[name] = resolved["field"]
            resolved_releases[name] = resolved["normalization_release"]
            parser_release = max(parser_release, resolved.get("parser_release", parser_release))
            continue

        needs_research = True
        parser_field = resolved["field"]
        parser_requirement_id = saved.get("parser_requirement_id")
        if parser_requirement_id is None and name == current.semantic_capability:
            parser_requirement_id = current.parser_requirement_id
        if parser_requirement_id is None:
            created = parser_create({
                "parent_requirement_id": current.requirement_id,
                "causation_ids": [*current.causation_ids, current.requirement_id],
                "runtime_run_id": current.runtime_run_id,
                "parser_id": current.parser_id,
                "field": parser_field,
                "expected_contract": resolved.get(
                    "expected_contract",
                    capability.expected_contract.model_dump(mode="json"),
                ),
                "evidence": [item.raw for item in capability.evidence],
                "golden_tests": [
                    {"raw": item.raw, "expected": {parser_field: item.value}}
                    for item in capability.evidence
                ],
                "blocking": current.blocking,
                "base_parser_release": current.base_parser_release,
            })
            if not created.get("ok") or not created.get("requirement", {}).get("requirement_id"):
                return _transition(
                    requirement_id,
                    "failed",
                    note=str(created.get("error", "requirement_research_failed")),
                )
            parser_requirement_id = created["requirement"]["requirement_id"]
            saved["parser_revision"] = created["requirement"]["revision"]
        waiting = _transition(
            requirement_id,
            "waiting_parser",
            note=f"Parser extraction required for {name}",
            parser_requirement_id=parser_requirement_id if name == current.semantic_capability else None,
            checkpoint={"capabilities": {name: {
                "status": "waiting_parser",
                "parser_requirement_id": parser_requirement_id,
                "parser_revision": saved.get("parser_revision", 0),
            }}},
        )
        if not waiting.get("ok"):
            return waiting
        current = TransformationRequirement.model_validate(waiting["requirement"])
        upstream = parser_execute(
            parser_requirement_id,
            saved.get("parser_revision"),
            current.runtime_run_id,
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
                checkpoint={"capabilities": {name: {"status": "failed", "upstream": upstream}}},
            )
        upstream_requirement = upstream["requirement"]
        parser_release = upstream_requirement["parser_release"]
        resolved_fields[name] = parser_field
        resumed = _transition(
            requirement_id,
            "running",
            note=f"Parser extraction closed for {name}",
            parser_release=parser_release,
            checkpoint={"capabilities": {name: {
                "status": "parser_succeeded",
                "parser_requirement_id": parser_requirement_id,
                "parser_release": parser_release,
                "field": parser_field,
                "upstream_readback": upstream.get("readback"),
            }}},
        )
        if not resumed.get("ok"):
            return resumed
        current = TransformationRequirement.model_validate(resumed["requirement"])

    if needs_research:
        def checkpoint(values: dict) -> None:
            saved = checkpoint_requirement(requirement_id, "running", values, note="Normalization bundle research checkpoint")
            if not saved.get("ok"):
                raise RuntimeError(saved.get("error", "requirement_revision_conflict"))

        try:
            researched = research_runner(current, checkpoint)
        except Exception as error:
            return _transition(
                requirement_id,
                "failed",
                note=f"research_failed:{type(error).__name__}",
                parser_release=parser_release,
                checkpoint={"stage": "research_failed"},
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
