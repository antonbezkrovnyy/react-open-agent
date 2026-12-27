"""MP taxonomy ingestion: research gating, official artifact validation and exact publication.

Shared orchestration lives in `services.ingestion`; this module owns everything
MP-specific — the researchable-error gate, `AuthoringMpTaxonomy` research and
publication with the controller-validated XP artifact.
"""

from agent_core.trajectory import TrajectoryRecorder
from normalization_agent.domain.models.registry import NormalizationResult
from taxonomy_agent.domain.models.mapping import TaxonomyObservation
from taxonomy_agent.services.authoring import AuthoringMpTaxonomy
from taxonomy_agent.services.ingestion import MP_TASK, PermanentIngestionError
from taxonomy_agent.services.leases import LeaseHeartbeat
from taxonomy_agent.services.mp.artifacts import prepare_mp_artifact, store_unchanged_mp_artifact
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy


def publish_mp_candidate(service: RuntimeMpTaxonomy, record: dict, normalized: NormalizationResult,
                         research: dict, heartbeat: LeaseHeartbeat) -> tuple[dict, dict]:
    """Validate and publish only the exact saved draft produced by this research attempt."""
    case = research.get("case") or {}
    validation = research.get("validation") or {}
    preview = research.get("preview") or {}
    draft_result = research.get("draft") or {}
    if case.get("status") != "submitted" or not validation.get("ok") or not preview.get("ok"):
        raise RuntimeError("taxonomy_ingestion_research_incomplete")
    active = service.load_active()
    draft_id = draft_result.get("draft_id")
    candidate_hash = validation.get("state_hash")
    if draft_id is not None:
        stored = service.get_draft(draft_id)
        if (
            stored is None or stored["status"] != "draft" or stored["base_release"] != active.version
            or stored["normalization_release"] != record["normalization_release"]
            or stored["snapshot"].content_hash != candidate_hash
        ):
            raise RuntimeError("stale_taxonomy_draft")
    elif active.content_hash != candidate_hash:
        raise RuntimeError("taxonomy_ingestion_research_incomplete")
    stored_research = service.research(research["research_id"])
    formula = (case.get("form") or {}).get("mp_formula")
    if stored_research is None or not formula:
        raise RuntimeError("taxonomy_ingestion_research_incomplete")
    observation = TaxonomyObservation.model_validate(stored_research["observation"]["observation"])
    parser = next(
        (item for item in service.normalization_service.parser_snapshot.parsers if item.parser_id == normalized.parser_id),
        None,
    )
    if parser is None:
        raise PermanentIngestionError("stale_taxonomy_ingestion_evidence")
    heartbeat.fence()
    prepared = prepare_mp_artifact(
        observation,
        negative_evidence=list(parser.negative_evidence),
        case_id=case["case_id"],
        research_id=research["research_id"],
        runtime_run_id=None,
        taxonomy=service.taxonomy,
        formula=formula,
        expected_event=preview["event"],
        parser_observation=(
            getattr(parser, "observation", None)
            if getattr(parser, "raw", None) == observation.raw_evidence
            else None
        ),
    )
    if not prepared.get("ok"):
        raise RuntimeError(str(prepared.get("error") or "taxonomy_mp_validation_failed"))
    heartbeat.fence()
    if draft_id is not None:
        publication = service.publish_draft(draft_id, mp_artifact=prepared["artifact"])
    else:
        publication = {
            "ok": True,
            "status": "unchanged",
            "version": active.version,
            "mp_artifact": store_unchanged_mp_artifact(prepared["artifact"], taxonomy_release=active.version),
        }
    if not publication.get("ok"):
        raise RuntimeError(str(publication.get("error") or "taxonomy_release_not_published"))
    released = service.load_active()
    if released.content_hash != candidate_hash:
        raise RuntimeError("taxonomy_release_not_published")
    replay = service.map_normalized(
        normalized, parser_release=record["parser_release"], normalization_release=record["normalization_release"],
    )
    if not replay.ok:
        raise RuntimeError("taxonomy_ingestion_replay_failed")
    return publication, replay.model_dump(mode="json")


def research_and_publish(service: RuntimeMpTaxonomy, record: dict, normalized: NormalizationResult,
                         trajectory: TrajectoryRecorder, heartbeat: LeaseHeartbeat) -> dict:
    """MP branch of the shared record processing: map, or research then publish exactly."""
    assert isinstance(service, RuntimeMpTaxonomy)
    mapped = service.map_normalized(
        normalized, parser_release=record["parser_release"], normalization_release=record["normalization_release"],
    )
    if mapped.ok:
        return {"status": "covered", "response": {"mapping": mapped.model_dump(mode="json")}}
    researchable = any(error.startswith(("taxonomy_mapping_not_found:", "taxonomy_mp_artifact_not_found:"))
                       for error in mapped.errors)
    if not researchable:
        raise PermanentIngestionError(mapped.errors[0] if mapped.errors else "taxonomy_ingestion_replay_failed")
    trajectory.record("ingestion_research_start")
    research = AuthoringMpTaxonomy(service).research(
        normalized.parser_id,
        normalized.raw,
        task=record["task"] or MP_TASK,
        context=normalized.context.model_dump(mode="json"),
        create_case=True,
        allow_save=True,
        allow_publish=False,
        trajectory=trajectory,
        target_mode="mp",
    )
    if not research.get("ok"):
        raise RuntimeError(str(research.get("error") or "taxonomy_ingestion_research_incomplete"))
    publication, replay = publish_mp_candidate(service, record, normalized, research, heartbeat)
    return {"status": "researched", "response": {
        "research_id": research["research_id"], "case_id": research["case"]["case_id"],
        "publication": publication, "mapping": replay,
    }}
