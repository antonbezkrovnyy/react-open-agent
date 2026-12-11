from collections.abc import Callable

from sqlalchemy.orm import Session

from parser_registry.domain.models import RegistrySnapshot
from parser_registry.storage import drafts, releases
from parser_registry.storage.db import SessionFactory, utc_datetime
from parser_registry.storage.models import DraftRecord, MetadataRecord, ReleaseRecord
from parser_registry.engine import ensure_near_miss_evidence, merge_parser_evidence, validate_snapshot


SemanticIndexer = Callable[[Session, RegistrySnapshot], dict]


def with_evidence_history(factory: SessionFactory, snapshot: RegistrySnapshot) -> RegistrySnapshot:
    with factory.session() as session:
        history = releases.release_history(session)
    parsers = []
    for parser in snapshot.parsers:
        merged = parser
        for release in history:
            previous = RegistrySnapshot.model_validate(release.payload)
            old = next((item for item in previous.parsers if item.parser_id == parser.parser_id), None)
            if old is not None:
                merged = merge_parser_evidence(old, merged)
        parsers.append(merged)
    return snapshot.model_copy(update={"parsers": parsers})


def publish_draft(factory: SessionFactory, draft_id: str, index_snapshot: SemanticIndexer) -> dict:
    with factory.session() as session:
        candidate = drafts.get_draft(session, draft_id)
    if candidate is None:
        return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
    if candidate["status"] == "published":
        return {"ok": True, "draft_id": draft_id, **candidate["report"]}

    factory.ensure_schema()
    with factory.session() as session:
        current_version = releases.active_version(session)
    if candidate["base_release"] != current_version:
        report = {
            "error": "stale_draft",
            "base_release": candidate["base_release"],
            "active_release": current_version,
        }
        with factory.session_scope() as session:
            drafts.update_draft(session, draft_id, "stale", report)
        return {"ok": False, "draft_id": draft_id, **report}

    snapshot = ensure_near_miss_evidence(with_evidence_history(factory, candidate["snapshot"]))
    validation = validate_snapshot(snapshot)
    if not validation["ok"]:
        with factory.session_scope() as session:
            drafts.update_draft(session, draft_id, "rejected", validation)
        return {"ok": False, "error": "registry_validation_failed", **validation}

    with factory.session_scope() as session:
        draft = session.get(DraftRecord, draft_id, with_for_update=True)
        metadata = session.get(MetadataRecord, "active_release", with_for_update=True)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        if metadata is None:
            raise RuntimeError("active_release metadata is missing")
        current_version = int(metadata.value)
        if draft.base_release != current_version:
            report = {
                "error": "stale_draft",
                "base_release": draft.base_release,
                "active_release": current_version,
            }
            draft.status = "stale"
            draft.report = report
            draft.updated_at = utc_datetime()
            return {"ok": False, "draft_id": draft_id, **report}

        content_hash = snapshot.content_hash()
        existing = releases.find_by_content_hash(session, content_hash)
        if existing is not None:
            report = {"version": existing.version, "status": "unchanged", **validation}
            report["semantic_index"] = index_snapshot(session, snapshot)
            if not report["semantic_index"].get("ok", False):
                session.rollback()
                return {
                    "ok": False,
                    "error": "semantic_index_failed",
                    "draft_id": draft_id,
                    "semantic_index": report["semantic_index"],
                }
            draft.status = "published"
            draft.report = report
            draft.updated_at = utc_datetime()
            return {"ok": True, "draft_id": draft_id, **report}

        version = int(metadata.value) + 1
        snapshot = snapshot.model_copy(update={"version": version})
        session.add(ReleaseRecord(
            version=version,
            content_hash=content_hash,
            payload=snapshot.model_dump(mode="json"),
            created_at=utc_datetime(),
        ))
        metadata.value = str(version)
        report = {"version": version, "status": "published", **validation}
        report["semantic_index"] = index_snapshot(session, snapshot)
        if not report["semantic_index"].get("ok", False):
            session.rollback()
            return {
                "ok": False,
                "error": "semantic_index_failed",
                "draft_id": draft_id,
                "semantic_index": report["semantic_index"],
            }
        draft.status = "published"
        draft.report = report
        draft.updated_at = utc_datetime()
        return {"ok": True, "draft_id": draft_id, **report}
