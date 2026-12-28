"""Deterministic Taxonomy Registry review and narrowly gated maintenance apply."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import TYPE_CHECKING

from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.domain.models.dream import TaxonomyDreamCandidate
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.research import list_feedback
from taxonomy_agent.storage import dream_artifacts, dream_runs
from taxonomy_agent.storage.db import Session, engine, ensure_schema

if TYPE_CHECKING:
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

    TaxonomyRuntime = RuntimeMpTaxonomy | RuntimeNativeTaxonomy


def _is_mp_service(service: object) -> bool:
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

    return isinstance(service, RuntimeMpTaxonomy)


def review_registry(service: TaxonomyRuntime) -> dict:
    """Return objective registry candidates without LLM calls or registry mutations."""
    active = service.load_active()
    normalization_release = service.normalization_service.snapshot.version
    mappings = [] if active is None else active.mappings
    candidates: list[TaxonomyDreamCandidate] = []
    signatures: dict[str, list[str]] = defaultdict(list)
    for definition in mappings:
        signatures[canonical_hash(definition.model_dump(mode="json"))].append(definition.parser_id)
        if definition.normalization_release == normalization_release:
            continue
        candidates.append(TaxonomyDreamCandidate(
            kind="stale_normalization_release",
            parser_ids=[definition.parser_id],
            summary=(
                f"Mapping pins normalization release {definition.normalization_release}; "
                f"active release is {normalization_release}."
            ),
            action="Replay exact evidence and publish a rebase only when the complete event remains identical.",
            normalization_release=definition.normalization_release,
            current_normalization_release=normalization_release,
        ))
    for signature, parser_ids in signatures.items():
        if len(parser_ids) < 2:
            continue
        candidates.append(TaxonomyDreamCandidate(
            kind="duplicate_mapping",
            parser_ids=sorted(parser_ids),
            summary=f"Multiple parser mappings have identical content hash {signature}.",
            action="Review semantic reuse explicitly; deterministic Dream never merges mappings on its own.",
            normalization_release=normalization_release,
            current_normalization_release=normalization_release,
        ))
    candidates.sort(key=lambda item: (item.kind, item.parser_ids))
    feedback = list_feedback("open")
    return {
        "release": 0 if active is None else active.version,
        "normalization_release": normalization_release,
        "registry_mode": "mp" if _is_mp_service(service) else "factory",
        "read_only": True,
        "can_apply": False,
        "summary": {
            "candidates": len(candidates),
            "stale_mappings": sum(item.kind == "stale_normalization_release" for item in candidates),
            "duplicate_mappings": sum(item.kind == "duplicate_mapping" for item in candidates),
            "open_feedback": len(feedback),
            "blocking_feedback": sum(bool(item["blocking"]) for item in feedback),
        },
        "candidates": [item.model_dump(mode="json") for item in candidates],
    }


def execute_dream(service: TaxonomyRuntime, *, apply: bool = False,
                  lease_fence: Callable[[], None] | None = None) -> dict:
    """Review both modes; apply only the existing exact-evidence MP rebase operation."""
    report = review_registry(service)
    if not apply:
        return report
    stale = [item for item in report["candidates"] if item["kind"] == "stale_normalization_release"]
    if not stale:
        application = {"ok": True, "status": "unchanged", "version": report["release"], "refreshed_parsers": []}
    elif _is_mp_service(service):
        from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

        assert isinstance(service, RuntimeMpTaxonomy)
        application = service.refresh_normalization_release(lease_fence=lease_fence)
    else:
        application = {
            "ok": False,
            "error": "taxonomy_maintenance_failed",
            "reason": "Factory normalization rebase requires a typed exact-evidence maintenance operation; none was applied.",
            "refreshed_parsers": [],
        }
    return {**report, "read_only": False, "application": application}


def get_dream_run(dream_run_id: str) -> dict | None:
    """Read one durable Dream run by exact identity."""
    ensure_schema()
    with Session(engine()) as session:
        return dream_runs.get_run(session, dream_run_id)


def list_dream_runs(status: str | None = None, limit: int = 50) -> list[dict]:
    """List durable Dream metadata without changing baselines or registries."""
    ensure_schema()
    with Session(engine()) as session:
        return dream_runs.list_runs(session, status=status, limit=limit)


def get_dream_artifact(dream_run_id: str, kind: str) -> dict | None:
    """Read and verify one decoded Dream artifact."""
    ensure_schema()
    with Session(engine()) as session:
        return dream_artifacts.get_artifact(session, dream_run_id, kind)


def list_dream_artifacts(dream_run_id: str) -> list[dict]:
    """List one run's artifact metadata without compressed content."""
    ensure_schema()
    with Session(engine()) as session:
        return dream_artifacts.list_artifacts(session, dream_run_id)
