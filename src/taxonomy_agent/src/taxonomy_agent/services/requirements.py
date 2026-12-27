"""Taxonomy RequirementClient with durable upstream links and mapping replay closing."""

from collections.abc import Callable
from typing import cast

from agent_core.requirements import RequirementEnvelope, expected_revision_error, merge_checkpoint
from normalization_agent.domain.models.transformations import SemanticCapability
from taxonomy_agent.domain.models.requirements import SemanticRequirement, SemanticRequirementStatus, SemanticTransition
from taxonomy_agent.storage import requirements as requirement_repository
from taxonomy_agent.storage.db import Session, engine, session_scope, utcnow


NormalizationCreate = Callable[[dict], dict]
NormalizationExecute = Callable[[str, int | None, str | None], dict]
TaxonomyResearchRunner = Callable[[SemanticRequirement, Callable[[dict], None]], dict]
TaxonomyReplayRunner = Callable[[SemanticRequirement, int], dict]


def create_requirement(requirement: SemanticRequirement) -> dict:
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
    limit: int = 100,
) -> list[dict]:
    with Session(engine()) as session:
        return requirement_repository.list_requirements(
            session,
            status=status,
            runtime_run_id=runtime_run_id,
            limit=max(1, min(limit, 100)),
        )


def _transition(
    requirement_id: str,
    target: SemanticRequirementStatus,
    *,
    note: str,
    upstream_requirement_id: str | None = None,
    parser_release: int | None = None,
    normalization_release: int | None = None,
    normalization_field: str | None = None,
    taxonomy_release: int | None = None,
    checkpoint: dict | None = None,
    readback: dict | None = None,
) -> dict:
    with session_scope() as session:
        current = requirement_repository.get_requirement(session, requirement_id)
        if current is None:
            return {"ok": False, "error": "requirement_not_found"}
        parser_version = current.parser_release if parser_release is None else parser_release
        normalization_version = current.normalization_release if normalization_release is None else normalization_release
        taxonomy_version = current.taxonomy_release if taxonomy_release is None else taxonomy_release
        event = SemanticTransition(
            from_status=current.status,
            to_status=target,
            at=utcnow(),
            parser_release=parser_version,
            normalization_release=normalization_version,
            taxonomy_release=taxonomy_version,
            note=note,
        )
        updated = current.model_copy(update={
            "status": target,
            "upstream_requirement_id": (
                current.upstream_requirement_id if upstream_requirement_id is None else upstream_requirement_id
            ),
            "parser_release": parser_version,
            "normalization_release": normalization_version,
            "normalization_field": current.normalization_field if normalization_field is None else normalization_field,
            "taxonomy_release": taxonomy_version,
            "revision": current.revision + 1,
            "history": [*current.history, event],
            "checkpoint": merge_checkpoint(current.checkpoint, checkpoint),
            "readback_evidence": current.readback_evidence if readback is None else readback,
        })
        return requirement_repository.update_requirement(session, updated)


def checkpoint_requirement(requirement_id: str, checkpoint: dict, *, note: str) -> dict:
    return _transition(requirement_id, "running", checkpoint=checkpoint, note=note)


def execute_requirement(
    requirement_id: str,
    *,
    expected_revision: int | None = None,
    normalization_create: NormalizationCreate,
    normalization_execute: NormalizationExecute,
    research_runner: TaxonomyResearchRunner,
    replay_runner: TaxonomyReplayRunner,
) -> dict:
    """Resume the upstream chain and close the Taxonomy mapping only after exact replay."""
    with Session(engine()) as session:
        current = requirement_repository.get_requirement(session, requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    revision_error = expected_revision_error(cast(RequirementEnvelope, current), expected_revision)
    if revision_error is not None:
        return revision_error
    if current.status == "succeeded":
        return {"ok": True, "requirement": current.model_dump(mode="json"), "deduplicated": True}
    resume_existing_upstream = current.status != "waiting_normalization" and current.upstream_requirement_id is not None
    resume_running_upstream = current.status == "running" and current.upstream_requirement_id is not None
    if current.status != "waiting_normalization":
        if current.upstream_requirement_id is None:
            created = normalization_create({
                "parent_requirement_id": current.requirement_id,
                "causation_ids": [*current.causation_ids, current.requirement_id],
                "runtime_run_id": current.runtime_run_id,
                "parser_id": current.parser_id,
                "semantic_capability": current.semantic_capability,
                "expected_contract": current.primary_contract.model_dump(mode="json"),
                "evidence": [item.model_dump(mode="json") for item in current.evidence],
                "capabilities": [item.model_dump(mode="json") for item in current.capabilities],
                "blocking": current.blocking,
                "base_parser_release": current.base_parser_release,
                "base_normalization_release": current.base_normalization_release,
            })
            if not created.get("ok") or not created.get("requirement", {}).get("requirement_id"):
                return _transition(
                    requirement_id,
                    "failed",
                    note=str(created.get("error", "requirement_research_failed")),
                )
            upstream_id = created["requirement"]["requirement_id"]
        else:
            upstream_id = current.upstream_requirement_id
            created = {"requirement": {"revision": current.checkpoint.get("normalization_revision", 0)}}
        if not resume_running_upstream:
            waiting = _transition(
                requirement_id,
                "waiting_normalization",
                note="Normalization capability required",
                upstream_requirement_id=upstream_id,
                checkpoint={
                    "stage": "waiting_normalization",
                    "normalization_revision": created["requirement"].get("revision", 0),
                },
            )
            if not waiting.get("ok"):
                return waiting
            current = SemanticRequirement.model_validate(waiting["requirement"])
    assert current.upstream_requirement_id is not None
    upstream = normalization_execute(
        current.upstream_requirement_id,
        None if resume_existing_upstream else current.checkpoint.get("normalization_revision"),
        current.runtime_run_id,
    )
    if not upstream.get("ok"):
        upstream_status = (upstream.get("requirement") or {}).get("status")
        if upstream_status in {"pending", "running", "waiting_parser"}:
            return {
                "ok": False,
                "error": "normalization_requirement_pending",
                "requirement": current.model_dump(mode="json"),
                "upstream": upstream,
            }
        return _transition(
            requirement_id,
            "failed",
            note=str(upstream.get("error", "requirement_research_failed")),
            checkpoint={"stage": "normalization_failed", "upstream": upstream},
        )
    upstream_requirement = upstream["requirement"]
    parser_release = upstream_requirement["parser_release"]
    normalization_release = upstream_requirement["normalization_release"]
    normalization_field = upstream_requirement["normalization_field"]
    if parser_release <= 0 or normalization_release <= 0 or not normalization_field:
        failed = _transition(
            requirement_id,
            "failed",
            note="requirement_readback_required",
            checkpoint={"stage": "normalization_readback_invalid", "upstream": upstream},
        )
        if not failed.get("ok"):
            return failed
        return {"ok": False, "error": "requirement_readback_required", "requirement": failed["requirement"]}
    resumed = _transition(
        requirement_id,
        "running",
        note="Normalization capability closed",
        parser_release=parser_release,
        normalization_release=normalization_release,
        normalization_field=normalization_field,
        checkpoint={
            "stage": "normalization_succeeded",
            "normalization_revision": upstream_requirement.get("revision", current.checkpoint.get("normalization_revision", 0)),
            "upstream_readback": upstream.get("readback") or upstream_requirement.get("readback_evidence"),
        },
    )
    if not resumed.get("ok"):
        return resumed
    current = SemanticRequirement.model_validate(resumed["requirement"])

    def checkpoint(values: dict) -> None:
        saved = checkpoint_requirement(requirement_id, values, note="Taxonomy research checkpoint")
        if not saved.get("ok"):
            raise RuntimeError(saved.get("error", "requirement_revision_conflict"))

    def resume_followup(
        parent: SemanticRequirement,
        followup_id: str,
        followup_revision: int,
    ) -> tuple[SemanticRequirement | None, dict | None, dict | None]:
        followed = execute_requirement(
            followup_id,
            expected_revision=followup_revision,
            normalization_create=normalization_create,
            normalization_execute=normalization_execute,
            research_runner=research_runner,
            replay_runner=replay_runner,
        )
        followed_requirement = followed.get("requirement") or {}
        if not followed.get("ok") or followed_requirement.get("status") != "succeeded":
            latest = get_requirement(requirement_id) or parent.model_dump(mode="json")
            error = followed.get("error")
            if error in {"normalization_requirement_pending", "parser_requirement_pending"}:
                return None, None, {
                    "ok": False,
                    "error": error,
                    "requirement": latest,
                    "followup": followed,
                    "upstream": followed.get("upstream"),
                }
            history = followed_requirement.get("history") or []
            error = error or (history[-1].get("note") if history else None) or "requirement_research_failed"
            failed = _transition(
                requirement_id,
                "failed",
                note=str(error),
                checkpoint={"stage": "followup_failed", "followup_requirement_id": followup_id},
            )
            return None, None, {**failed, "ok": False, "error": error, "followup": followed}
        refreshed = _transition(
            requirement_id,
            "running",
            note="Follow-up semantic requirement closed",
            parser_release=followed_requirement["parser_release"],
            normalization_release=followed_requirement["normalization_release"],
            checkpoint={
                "stage": "followup_succeeded",
                "followup_requirement_id": followup_id,
                "followup_readback": followed.get("readback") or followed_requirement.get("readback_evidence"),
            },
        )
        if not refreshed.get("ok"):
            return None, None, refreshed
        refreshed_parent = SemanticRequirement.model_validate(refreshed["requirement"])
        followup_checkpoint = followed_requirement.get("checkpoint") or {}
        return refreshed_parent, {
            "ok": True,
            "taxonomy_release": followed_requirement["taxonomy_release"],
            "case_id": followup_checkpoint.get("case_id"),
            "research_id": followup_checkpoint.get("research_id"),
            "draft_id": followup_checkpoint.get("draft_id"),
        }, None

    existing_followup_id = current.checkpoint.get("followup_requirement_id")
    if isinstance(existing_followup_id, str):
        existing_followup = get_requirement(existing_followup_id)
        if existing_followup is None:
            return _transition(requirement_id, "failed", note="requirement_not_found")
        current, researched, followup_error = resume_followup(
            current,
            existing_followup_id,
            existing_followup["revision"],
        )
        if followup_error is not None:
            return followup_error
    else:
        try:
            researched = research_runner(current, checkpoint)
        except Exception as error:
            return _transition(
                requirement_id,
                "failed",
                note=f"research_failed:{type(error).__name__}",
                checkpoint={"stage": "research_failed"},
            )
        if researched.get("error") == "factory_semantic_input_required":
            try:
                capabilities = [
                    SemanticCapability.model_validate(item)
                    for item in researched.get("capabilities", [])
                ]
                followup = SemanticRequirement(
                    causation_ids=[*current.causation_ids, current.requirement_id],
                    runtime_run_id=current.runtime_run_id,
                    factory_record=current.factory_record,
                    parser_id=current.parser_id,
                    capabilities=capabilities,
                    blocking=current.blocking,
                    base_parser_release=current.parser_release,
                    base_normalization_release=current.normalization_release,
                    base_taxonomy_release=max(current.base_taxonomy_release, current.taxonomy_release),
                )
            except (TypeError, ValueError):
                return _transition(
                    requirement_id,
                    "failed",
                    note="factory_semantic_input_required",
                    checkpoint={"stage": "research_failed", "result": researched},
                )
            created_followup = create_requirement(followup)
            followup_requirement = created_followup.get("requirement") or {}
            followup_id = followup_requirement.get("requirement_id")
            followup_revision = followup_requirement.get("revision")
            if (
                not created_followup.get("ok")
                or not isinstance(followup_id, str)
                or not isinstance(followup_revision, int)
            ):
                error = created_followup.get("error") or "requirement_research_failed"
                failed = _transition(requirement_id, "failed", note=str(error))
                return {**failed, "ok": False, "error": error}
            linked = _transition(
                requirement_id,
                "running",
                note="Additional normalization capability required",
                checkpoint={
                    "stage": "waiting_followup",
                    "followup_requirement_id": followup_id,
                    "followup_revision": followup_revision,
                },
            )
            if not linked.get("ok"):
                return linked
            current = SemanticRequirement.model_validate(linked["requirement"])
            current, researched, followup_error = resume_followup(current, followup_id, followup_revision)
            if followup_error is not None:
                return followup_error
        elif not researched.get("ok"):
            error = str(researched.get("error", "requirement_research_failed"))
            failed = _transition(
                requirement_id,
                "failed",
                note=error,
                checkpoint={"stage": "research_failed", "result": researched},
            )
            return {**failed, "error": error}
    assert current is not None and researched is not None
    taxonomy_release = researched.get("taxonomy_release")
    if not isinstance(taxonomy_release, int):
        return _transition(requirement_id, "failed", note="requirement_release_mismatch")
    checkpoint({
        "stage": "research_succeeded",
        "case_id": researched.get("case_id"),
        "research_id": researched.get("research_id"),
        "draft_id": researched.get("draft_id"),
        "taxonomy_release": taxonomy_release,
    })
    try:
        replayed = replay_runner(current, taxonomy_release)
    except Exception as error:
        return _transition(
            requirement_id,
            "failed",
            note=f"replay_failed:{type(error).__name__}",
            taxonomy_release=taxonomy_release,
        )
    readback = replayed.get("readback") if isinstance(replayed, dict) else None
    if not replayed.get("ok") or not isinstance(readback, dict):
        return _transition(
            requirement_id,
            "failed",
            note=str(replayed.get("error", "requirement_replay_failed")),
            taxonomy_release=taxonomy_release,
            checkpoint={"stage": "replay_failed", "result": replayed},
        )
    closed = _transition(
        requirement_id,
        "succeeded",
        note="Exact taxonomy replay and read-back passed",
        taxonomy_release=taxonomy_release,
        checkpoint={"stage": "replay_passed"},
        readback=readback,
    )
    if closed.get("ok"):
        closed["readback"] = readback
    return closed
