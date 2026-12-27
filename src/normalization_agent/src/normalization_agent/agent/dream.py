"""LLM-оркестрация dream-прогона: discovery -> компакты -> localization -> publish.

Детерминированные отчёты и компакты берутся из services.dream/maintenance,
находки — из agent.discovery, перевод — из agent.localization. Публикация
идёт через общий гейт services.publication: ничего не публикуется, пока
equivalence и валидации обеих схем не зелёные.
"""
from collections.abc import Callable
from pathlib import Path

from agent_core.trajectory import TrajectoryRecorder
from normalization_agent.agent.discovery import discover_semantic_issues, merge_candidates
from normalization_agent.agent.localization import apply_localization
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.engine.parser_contract import parser_validation_report
from normalization_agent.engine.validate import validate_normalization
from normalization_agent.services.batch import normalization_queue
from normalization_agent.services.dream import (
    cleanup_published_drafts,
    compact_definitions,
    dream_report,
    process_feedback,
    refresh_parser_pins,
)
from normalization_agent.services.maintenance import (
    compact_semantic_structures,
    extract_shared_components,
    semantic_replay_equivalence,
)
from normalization_agent.services.publication import publish_draft
from normalization_agent.storage.drafts import save_draft
from normalization_agent.storage.releases import load_active
from parser_agent.domain import RegistrySnapshot


def run_dream(
    parser_snapshot: RegistrySnapshot,
    snapshot: NormalizationSnapshot,
    apply: bool = False,
    localization_model=None,
    discovery_model=None,
    force_discovery: bool = False,
    *,
    dream_run_id: str = "",
    trace_dir: Path | None = None,
    trajectory: TrajectoryRecorder | None = None,
    lease_fence: Callable[[], None] | None = None,
    formula_executor=None,
) -> dict:
    analysis = dream_report(parser_snapshot, snapshot, formula_executor=formula_executor)
    if trajectory is not None:
        trajectory.record("analysis_completed", candidates=analysis["summary"]["candidates"])
    if not apply:
        return analysis

    if force_discovery:
        if trajectory is not None:
            trajectory.record("discovery_start")
        discovery = discover_semantic_issues(
            parser_snapshot,
            snapshot,
            discovery_model or localization_model,
            trajectory=trajectory,
            formula_executor=formula_executor,
        )
    else:
        discovery = {
            "ok": True,
            "status": "skipped_no_discovery_requested",
            "candidates": [],
            "model_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
    if not discovery["ok"]:
        analysis["read_only"] = False
        analysis["can_apply"] = True
        analysis["application"] = {
            "ok": False,
            "discovery": discovery,
            "publication": {"ok": True, "status": "unchanged", "version": snapshot.version},
            "deferred_research": normalization_queue(parser_snapshot, snapshot),
        }
        analysis["summary"]["applied_ok"] = False
        return analysis
    merge_candidates(analysis, discovery["candidates"])

    candidate, compaction = compact_definitions(snapshot)
    candidate, refreshed = refresh_parser_pins(parser_snapshot, candidate)
    compaction["refreshed_profiles"] = refreshed
    selected_semantic = [item for item in analysis["candidates"] if item["kind"] in {"semantic_value_drift", "missing_event_timestamp"}]
    candidate, semantic = compact_semantic_structures(
        parser_snapshot,
        candidate,
        selected_semantic,
        formula_executor=formula_executor,
    )
    candidate, semantic["components"] = extract_shared_components(candidate)
    candidate = candidate.identified()
    if semantic["ok"]:
        if lease_fence is not None:
            lease_fence()
        localization_trace = None
        if trace_dir is not None:
            localization_trace = TrajectoryRecorder(
                trace_dir / "localization.trace.jsonl",
                {"dream_run_id": dream_run_id, "stage": "localization"},
            )
        try:
            candidate, localization = apply_localization(
                candidate,
                localization_model,
                trajectory=localization_trace,
            )
        finally:
            if localization_trace is not None:
                localization_trace.close()
    else:
        localization = {
            "ok": False,
            "status": "skipped_semantic_compaction_failed",
            "descriptions": 0,
            "research": 0,
            "model_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
    equivalence = semantic_replay_equivalence(
        parser_snapshot,
        snapshot,
        candidate,
        require_timestamps=any(
            item["kind"] == "missing_event_timestamp"
            for item in selected_semantic
        ),
        canonical_fields={item["field"] for item in selected_semantic if item["kind"] == "semantic_value_drift"},
        formula_executor=formula_executor,
    )
    parser_report = parser_validation_report(parser_snapshot)
    issues = validate_normalization(parser_snapshot, candidate, formula_executor=formula_executor)
    publication = {"ok": True, "status": "unchanged", "version": snapshot.version}
    if semantic["ok"] and localization["ok"] and equivalence["ok"] and parser_report["ok"] and not issues and candidate.content_hash() != snapshot.content_hash():
        if lease_fence is not None:
            lease_fence()
        saved = save_draft(candidate.model_copy(update={"version": 0}), base_release=snapshot.version, parser_release=parser_snapshot.version)
        if lease_fence is not None:
            lease_fence()
        publication = publish_draft(saved["draft_id"], parser_snapshot, formula_executor=formula_executor) if saved.get("ok") else saved
    elif issues or not parser_report["ok"]:
        publication = {"ok": False, "error": "normalization_validation_failed", "issues": [*parser_report["issues"], *issues]}
    normalization_verified = all([
        semantic["ok"],
        localization["ok"],
        equivalence["ok"],
        publication.get("ok", False),
    ])
    if lease_fence is not None:
        lease_fence()
    feedback = process_feedback(parser_snapshot, load_active() if normalization_verified else None)
    if lease_fence is not None:
        lease_fence()
    cleanup = cleanup_published_drafts()
    application = {
        "ok": normalization_verified and feedback["ok"] and cleanup["ok"],
        "compaction": compaction,
        "discovery": discovery,
        "semantic_compaction": semantic,
        "localization": localization,
        "equivalence": equivalence,
        "publication": publication,
        "feedback": feedback,
        "draft_cleanup": cleanup,
        "deferred_research": normalization_queue(parser_snapshot, snapshot),
    }
    analysis["read_only"] = False
    analysis["can_apply"] = True
    analysis["application"] = application
    analysis["summary"]["applied_ok"] = application["ok"]
    if trajectory is not None:
        trajectory.record("application_completed", ok=application["ok"])
    return analysis
