"""Taxonomy RequirementClient with durable upstream links and mapping replay closing."""

from collections.abc import Callable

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
            "checkpoint": {**current.checkpoint, **(checkpoint or {})},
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
    if expected_revision is not None and current.revision != expected_revision:
        return {
            "ok": False,
            "error": "requirement_revision_conflict",
            "expected_revision": expected_revision,
            "actual_revision": current.revision,
        }
    if current.status == "succeeded":
        return {"ok": True, "requirement": current.model_dump(mode="json"), "deduplicated": True}
    resume_existing_upstream = current.status != "waiting_normalization" and current.upstream_requirement_id is not None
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

    try:
        researched = research_runner(current, checkpoint)
    except Exception as error:
        return _transition(
            requirement_id,
            "failed",
            note=f"research_failed:{type(error).__name__}",
            checkpoint={"stage": "research_failed"},
        )
    if not researched.get("ok"):
        return _transition(
            requirement_id,
            "failed",
            note=str(researched.get("error", "requirement_research_failed")),
            checkpoint={"stage": "research_failed", "result": researched},
        )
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
