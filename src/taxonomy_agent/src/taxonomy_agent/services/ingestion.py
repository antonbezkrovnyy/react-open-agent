"""Persistent typed ingestion with fenced research, exact publication and deterministic replay.

Mode-specific record processing lives in `services.mp.ingestion` (MP) and in
this module's native branch; the shared outbox, leases and finish/fail
handling are mode-neutral.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import UUID

from agent_core.trajectory import TrajectoryRecorder
from normalization_agent.domain.models.registry import NormalizationResult
from taxonomy_agent.services.authoring import AuthoringNativeTaxonomy
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.leases import LeaseHeartbeat
from taxonomy_agent.storage import ingestion as outbox
from taxonomy_agent.storage.db import (
    Session,
    advisory_unlock,
    engine,
    session_scope,
    try_advisory_lock,
    utc_datetime,
)

if TYPE_CHECKING:
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

    TaxonomyRuntime = RuntimeMpTaxonomy | RuntimeNativeTaxonomy

WORKER_LOCK = "taxonomy_ingestion_worker"
MP_TASK = (
    "Create or validate the taxonomy mapping for this normalized observation, submit the case and let the ingestion "
    "controller independently validate the official MP formula before publishing the exact saved draft."
)
NATIVE_TASK = "Create or validate the Factory event and reusable modules for this normalized observation."


class PermanentIngestionError(RuntimeError):
    """An invalid input or stale pinned release cannot be repaired by retrying the same record."""


def _service(mode: str, taxonomy: str | None = None) -> TaxonomyRuntime:
    if mode == "mp":
        if taxonomy is None:
            raise ValueError("taxonomy_reference_required")
        from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

        return RuntimeMpTaxonomy(taxonomy=taxonomy)
    return RuntimeNativeTaxonomy()


def _factory_metadata(record_id: str, tenant_id: str, received_timestamp: str, raw_reference: str) -> dict:
    try:
        parsed_record = str(UUID(record_id))
        parsed_tenant = str(UUID(tenant_id))
        received = datetime.fromisoformat(received_timestamp.replace("Z", "+00:00")).isoformat()
    except (ValueError, AttributeError) as error:
        raise ValueError("taxonomy_ingestion_factory_metadata_invalid") from error
    if not raw_reference.strip():
        raise ValueError("taxonomy_ingestion_factory_metadata_invalid")
    return {
        "record_id": parsed_record,
        "tenant_id": parsed_tenant,
        "received_timestamp": received,
        "raw_reference": raw_reference,
    }


def enqueue_normalized(normalized: NormalizationResult | dict, *, mode: str = "native", task: str = "",
                       factory_record: dict | None = None, service: TaxonomyRuntime | None = None,
                       taxonomy: str | None = None, max_pending: int = 10000) -> dict:
    """Admit one exact typed result against the currently selected upstream release identities."""
    selected = service or _service(mode, taxonomy)
    normalized = NormalizationResult.model_validate(normalized)
    parser_release = selected.normalization_service.parser_snapshot.version
    normalization_release = selected.normalization_service.snapshot.version
    metadata = factory_record or {}
    if mode == "native":
        metadata = _factory_metadata(
            str(metadata.get("record_id", "")), str(metadata.get("tenant_id", "")),
            str(metadata.get("received_timestamp", "")), str(metadata.get("raw_reference", "")),
        )
    identifier = outbox.identity(mode, normalized, parser_release, normalization_release, metadata)
    with session_scope() as session:
        return outbox.enqueue(
            session, mode, normalized, parser_release=parser_release, normalization_release=normalization_release,
            factory_record=metadata, task=task or (MP_TASK if mode == "mp" else NATIVE_TASK),
            trace_path=f"tmp/taxonomy_ingestion/{identifier}", max_pending=max_pending,
        )


def get_ingestion(ingestion_id: str) -> dict | None:
    """Read one exact outbox record."""
    with session_scope() as session:
        return outbox.get(session, ingestion_id)


def list_ingestion(status: str | None = None, limit: int = 100, mode: str | None = None) -> list[dict]:
    """List outbox records without claiming them."""
    with session_scope() as session:
        return outbox.list_records(session, status=status, limit=limit, mode=mode)


def _finish(record: dict, status: str, **kwargs) -> dict:
    with session_scope() as session:
        stored = outbox.mark_finished(
            session, record["ingestion_id"], status, lease_owner=record["lease_owner"],
            attempts=record["attempts"], **kwargs,
        )
    if stored is None:
        raise RuntimeError("taxonomy_ingestion_lease_lost")
    return stored


def _fail(record: dict, error: Exception, max_attempts: int) -> dict:
    terminal = isinstance(error, PermanentIngestionError) or record["attempts"] >= max_attempts
    delay = min(3600, 60 * (2 ** max(0, record["attempts"] - 1)))
    return _finish(
        record, "dead_letter" if terminal else "failed", error=f"{type(error).__name__}: {error}",
        next_retry_at=None if terminal else utc_datetime() + timedelta(seconds=delay),
    )


def _check_pins(service: TaxonomyRuntime, record: dict) -> NormalizationResult:
    normalized = NormalizationResult.model_validate(record["normalized"])
    parser_release = service.normalization_service.parser_snapshot.version
    normalization_release = service.normalization_service.snapshot.version
    if parser_release != record["parser_release"] or normalization_release != record["normalization_release"]:
        raise PermanentIngestionError("stale_taxonomy_ingestion_evidence")
    return normalized


def _research_native(service: RuntimeNativeTaxonomy, record: dict, normalized: NormalizationResult,
                     trajectory: TrajectoryRecorder, heartbeat: LeaseHeartbeat) -> tuple[dict, dict]:
    metadata = record["factory_record"]
    research = AuthoringNativeTaxonomy(service).research_normalized(
        normalized,
        record_id=UUID(metadata["record_id"]),
        tenant_id=UUID(metadata["tenant_id"]),
        received_timestamp=datetime.fromisoformat(metadata["received_timestamp"]),
        raw_reference=metadata["raw_reference"],
        parser_release=record["parser_release"],
        normalization_release=record["normalization_release"],
        task=record["task"] or NATIVE_TASK,
        trajectory=trajectory,
        lease_fence=heartbeat.fence,
        allow_save=True,
        allow_publish=True,
    )
    if not research.get("ok"):
        raise RuntimeError(str(research.get("error") or "taxonomy_ingestion_research_incomplete"))
    replay = service.map_normalized(
        normalized,
        record_id=UUID(metadata["record_id"]),
        tenant_id=UUID(metadata["tenant_id"]),
        received_timestamp=datetime.fromisoformat(metadata["received_timestamp"]),
        raw_reference=metadata["raw_reference"],
        parser_release=record["parser_release"],
        normalization_release=record["normalization_release"],
    )
    if not replay.ok:
        raise RuntimeError("taxonomy_ingestion_replay_failed")
    return research, replay.model_dump(mode="json")


def _process_record(record: dict, service: TaxonomyRuntime, trajectory: TrajectoryRecorder,
                    heartbeat: LeaseHeartbeat) -> dict:
    normalized = _check_pins(service, record)
    heartbeat.fence()
    if record["mode"] == "mp":
        from taxonomy_agent.services.mp.ingestion import research_and_publish
        from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

        assert isinstance(service, RuntimeMpTaxonomy)
        outcome = research_and_publish(service, record, normalized, trajectory, heartbeat)
        return _finish(record, outcome["status"], response=outcome["response"])
    assert isinstance(service, RuntimeNativeTaxonomy)
    metadata = record["factory_record"]
    mapped = service.map_normalized(
        normalized,
        record_id=UUID(metadata["record_id"]), tenant_id=UUID(metadata["tenant_id"]),
        received_timestamp=datetime.fromisoformat(metadata["received_timestamp"]),
        raw_reference=metadata["raw_reference"], parser_release=record["parser_release"],
        normalization_release=record["normalization_release"],
    )
    if mapped.ok:
        return _finish(record, "covered", response={"mapping": mapped.model_dump(mode="json")})
    researchable = any(error.startswith(("factory_mapping_not_found:", "factory_module_incomplete:"))
                       or error == "factory_active_release_missing" for error in mapped.errors)
    if not researchable:
        raise PermanentIngestionError(mapped.errors[0] if mapped.errors else "taxonomy_ingestion_replay_failed")
    trajectory.record("ingestion_research_start")
    research, replay = _research_native(service, record, normalized, trajectory, heartbeat)
    return _finish(record, "researched", response={
        "research_id": research["research_id"], "case_id": research["case"]["case_id"], "mapping": replay,
    })


def process_pending(limit: int = 100, *, ingestion_id: str | None = None, mode: str | None = None,
                    service_factory: Callable[[str], TaxonomyRuntime] | None = None, taxonomy: str | None = None,
                    lease_seconds: int = 3600, max_attempts: int = 2) -> dict:
    """Process due records without holding a DB transaction over official SDK or LLM work."""
    if mode == "mp" and service_factory is None and taxonomy is None:
        raise ValueError("taxonomy_reference_required")
    selected_factory = service_factory or (lambda selected_mode: _service(selected_mode, taxonomy))
    processed = []
    with Session(engine()) as lock_session:
        if not try_advisory_lock(lock_session, WORKER_LOCK):
            return {"ok": True, "leader": False, "processed": []}
        lock_session.commit()
        try:
            with session_scope() as session:
                outbox.recover_stale(session, max_attempts=max_attempts)
            for _ in range(limit):
                with session_scope() as session:
                    record = outbox.claim_next(
                        session, ingestion_id=ingestion_id, mode=mode, lease_seconds=lease_seconds,
                    )
                if record is None:
                    break
                claimed_id = record["ingestion_id"]
                claimed_owner = record["lease_owner"]
                claimed_attempts = record["attempts"]
                assert claimed_owner is not None
                trace_path = Path(record["trace_path"])
                trace_path.parent.mkdir(parents=True, exist_ok=True)
                trajectory = TrajectoryRecorder(trace_path, {
                    "agent": "taxonomy", "ingestion_id": claimed_id, "mode": record["mode"],
                    "parser_id": record["normalized"].get("parser_id"), "attempt": claimed_attempts,
                    "lease_owner": claimed_owner,
                })

                def renew() -> bool:
                    with session_scope() as session:
                        return outbox.renew_lease(
                            session, claimed_id, claimed_owner, claimed_attempts, lease_seconds=lease_seconds,
                        )

                heartbeat = LeaseHeartbeat(
                    renew, lease_seconds=lease_seconds, error_code="taxonomy_ingestion_lease_lost",
                )
                result = None
                lease_lost = False
                try:
                    heartbeat.start()
                    trajectory.record("ingestion_claimed", lease_expires_at=record["lease_expires_at"])
                    service = selected_factory(record["mode"])
                    result = _process_record(record, service, trajectory, heartbeat)
                except Exception as error:
                    trajectory.record("ingestion_error", error=f"{type(error).__name__}: {error}")
                    heartbeat.stop()
                    try:
                        result = _fail(record, error, max_attempts)
                    except RuntimeError as finish_error:
                        if str(finish_error) != "taxonomy_ingestion_lease_lost":
                            raise
                        lease_lost = True
                        result = get_ingestion(claimed_id)
                finally:
                    heartbeat.stop()
                    if lease_lost:
                        trajectory.record("ingestion_lease_lost", status=result["status"] if result else "running")
                    elif result is not None:
                        trajectory.record("ingestion_finished", status=result["status"])
                    trajectory.close()
                if result is None:
                    raise RuntimeError("taxonomy_ingestion_lease_lost")
                processed.append(result)
                if ingestion_id is not None:
                    break
        finally:
            try:
                advisory_unlock(lock_session, WORKER_LOCK)
                lock_session.commit()
            except Exception:
                lock_session.invalidate()
                raise
    return {
        "ok": all(item["status"] in {"covered", "researched"} for item in processed),
        "leader": True,
        "processed": processed,
    }
