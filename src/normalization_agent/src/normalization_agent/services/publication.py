"""Гейт публикации релиза нормализации: stale-проверки, валидация, семантический индекс.

Публикуется только прошедший обе валидации (реестр парсеров и профиль нормализации);
отказ пишется в репорт черновика, индексация — в той же транзакции (rollback при падении).
"""
from sqlalchemy import select

from normalization_agent.domain.models.mp_parser import MpParserSnapshot
from normalization_agent.engine.parser_contract import parser_validation_report
from normalization_agent.engine.validate import validate_normalization
from normalization_agent.services import parser_registry
from normalization_agent.services.mp_runtime import execute_mp_formula
from normalization_agent.storage import drafts, releases
from normalization_agent.storage.db import session_scope, utcnow
from normalization_agent.storage.models import (
    NormalizationDraftRecord,
    NormalizationMetadataRecord,
    NormalizationReleaseRecord,
)
from parser_agent.domain import RegistrySnapshot


def publish_draft(draft_id: str, parser_snapshot: RegistrySnapshot | None = None) -> dict:
    if parser_snapshot is None:
        parser_snapshot = parser_registry.load_active()
    candidate = drafts.get_draft(draft_id)
    if candidate is None:
        return {"ok": False, "error": "normalization_draft_not_found", "draft_id": draft_id}
    if candidate["status"] == "published":
        return {"ok": True, "draft_id": draft_id, **candidate["report"]}
    active_version = releases.load_active().version
    if candidate["base_release"] != active_version:
        return drafts.reject_draft(draft_id, "stale", {
            "error": "stale_normalization_draft",
            "base_release": candidate["base_release"],
            "active_release": active_version,
        })
    if candidate["parser_release"] != parser_snapshot.version:
        return drafts.reject_draft(draft_id, "stale", {
            "error": "stale_parser_release",
            "expected_parser_release": candidate["parser_release"],
            "actual_parser_release": parser_snapshot.version,
        })
    parser_report = parser_validation_report(parser_snapshot)
    normalization_issues = validate_normalization(
        parser_snapshot,
        candidate["snapshot"],
        formula_executor=execute_mp_formula,
    )
    if not parser_report["ok"] or normalization_issues:
        report = {
            "ok": False,
            "error": "normalization_validation_failed",
            "issues": [*parser_report["issues"], *normalization_issues],
            "evidence": parser_report["evidence"],
            "normalization_evidence": sum(len(profile.evidence) for profile in candidate["snapshot"].normalization_profiles),
        }
        return drafts.reject_draft(draft_id, "rejected", report)
    with session_scope() as session:
        draft = session.get(NormalizationDraftRecord, draft_id, with_for_update=True)
        metadata = session.get(NormalizationMetadataRecord, "active_release", with_for_update=True)
        if draft is None:
            return {"ok": False, "error": "normalization_draft_not_found", "draft_id": draft_id}
        if metadata is None:
            raise RuntimeError("normalization_active_release_metadata_missing")
        active_version = int(metadata.value)
        if draft.base_release != active_version:
            return {"ok": False, "error": "stale_normalization_draft", "draft_id": draft_id}
        # Close the researcher→publication gap as far as the registry seam allows:
        # a parser release advanced before this transaction can never publish the draft.
        fresh_parser = parser_snapshot if isinstance(parser_snapshot, MpParserSnapshot) else parser_registry.load_active()
        if draft.parser_release != fresh_parser.version:
            return {
                "ok": False,
                "error": "stale_parser_release",
                "expected_parser_release": draft.parser_release,
                "actual_parser_release": fresh_parser.version,
            }
        parser_snapshot = fresh_parser
        snapshot = candidate["snapshot"]
        content_hash = snapshot.content_hash()
        existing = session.scalar(select(NormalizationReleaseRecord).where(NormalizationReleaseRecord.content_hash == content_hash))
        if existing is not None:
            report = {
                "version": existing.version,
                "status": "unchanged",
                "ok": True,
                "issues": [],
                "evidence": parser_report["evidence"],
                "normalization_evidence": sum(len(profile.evidence) for profile in snapshot.normalization_profiles),
            }
            from normalization_agent.services.semantic import index_snapshot
            semantic_index = index_snapshot(session, snapshot)
            if not semantic_index.get("ok"):
                session.rollback()
                return {"ok": False, "error": "semantic_index_failed", "draft_id": draft_id, "semantic_index": semantic_index}
            report["semantic_index"] = semantic_index
            draft.status = "published"
            draft.report = report
            draft.updated_at = utcnow()
            return {"draft_id": draft_id, **report}
        version = active_version + 1
        snapshot = snapshot.model_copy(update={"version": version})
        session.add(NormalizationReleaseRecord(
            version=version,
            content_hash=content_hash,
            payload=snapshot.model_dump(mode="json"),
            parser_release=parser_snapshot.version,
            created_at=utcnow(),
        ))
        metadata.value = str(version)
        report = {
            "ok": True,
            "version": version,
            "status": "published",
            "issues": [],
            "evidence": parser_report["evidence"],
            "normalization_evidence": sum(len(profile.evidence) for profile in snapshot.normalization_profiles),
        }
        from normalization_agent.services.semantic import index_snapshot
        semantic_index = index_snapshot(session, snapshot)
        if not semantic_index.get("ok"):
            session.rollback()
            return {"ok": False, "error": "semantic_index_failed", "draft_id": draft_id, "semantic_index": semantic_index}
        report["semantic_index"] = semantic_index
        draft.status = "published"
        draft.report = report
        draft.updated_at = utcnow()
        return {"draft_id": draft_id, **report}
