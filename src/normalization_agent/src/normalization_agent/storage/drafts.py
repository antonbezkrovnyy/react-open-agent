"""Репозиторий черновиков нормализации: хэш-id, статусы, репорты отказов."""
from parser_agent.domain.models.primitives import canonical_hash

from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.storage.db import Session, engine, ensure_schema, insert_for, session_scope, utcnow
from normalization_agent.storage.legacy import convert_snapshot_payload
from normalization_agent.storage.models import (
    NormalizationDraftRecord,
    NormalizationMetadataRecord,
)


def save_draft(snapshot: NormalizationSnapshot, base_release: int | None = None, parser_release: int = 0) -> dict:
    if snapshot.version != 0:
        raise ValueError("normalization draft version must be zero")
    with session_scope() as session:
        if base_release is None:
            metadata = session.get(NormalizationMetadataRecord, "active_release")
            if metadata is None:
                # миграция сеет metadata.active_release; отсутствие строки — сломанный инвариант, не данные
                raise RuntimeError("normalization_active_release_metadata_missing")
            base_release = int(metadata.value)
        identifier = canonical_hash({
            "base_release": base_release,
            "parser_release": parser_release,
            "snapshot": snapshot.model_dump(mode="json"),
        })
        record = session.get(NormalizationDraftRecord, identifier)
        if record is None:
            now = utcnow()
            session.execute(insert_for(session, NormalizationDraftRecord).values(
                draft_id=identifier,
                base_release=base_release,
                parser_release=parser_release,
                payload=snapshot.model_dump(mode="json"),
                status="draft",
                report={},
                created_at=now,
                updated_at=now,
            ).on_conflict_do_nothing(index_elements=[NormalizationDraftRecord.draft_id]))
            session.flush()
            record = session.get(NormalizationDraftRecord, identifier)
        if record is None:
            raise RuntimeError("normalization_draft_not_found")
        return {
            "ok": True,
            "draft_id": identifier,
            "status": record.status,
            "base_release": record.base_release,
            "parser_release": record.parser_release,
        }


def get_draft(draft_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        record = session.get(NormalizationDraftRecord, draft_id)
        if record is None:
            return None
        return {
            "draft_id": record.draft_id,
            "base_release": record.base_release,
            "parser_release": record.parser_release,
            "status": record.status,
            "report": record.report,
            "snapshot": NormalizationSnapshot.model_validate(convert_snapshot_payload(record.payload)),
            "updated_at": record.updated_at,
        }


def reject_draft(draft_id: str, status: str, report: dict) -> dict:
    with session_scope() as session:
        record = session.get(NormalizationDraftRecord, draft_id, with_for_update=True)
        if record is None:
            # вызывающий проверил существование через get_draft; исчезновение — параллельная гонка
            raise RuntimeError("normalization_draft_not_found")
        record.status = status
        record.report = report
        record.updated_at = utcnow()
    return {"ok": False, "draft_id": draft_id, **report}
