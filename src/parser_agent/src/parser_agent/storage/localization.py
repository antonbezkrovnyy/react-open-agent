from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from parser_agent.domain.models.primitives import canonical_hash

from .db import utc_datetime
from .models import LocalizedDescriptionRecord


def upsert_english(session: Session, entries: list[dict]) -> dict:
    changed = 0
    for entry in entries:
        key = (entry["entity_kind"], entry["entity_id"], entry["field_name"])
        text_en = entry["text_en"].strip()
        if not text_en:
            raise ValueError("english_description_empty")
        content_hash = canonical_hash(text_en)
        record = session.get(LocalizedDescriptionRecord, key)
        if record is not None and record.content_hash == content_hash:
            continue
        if record is None:
            session.execute(pg_insert(LocalizedDescriptionRecord).values(
                entity_kind=key[0],
                entity_id=key[1],
                field_name=key[2],
                text_en=text_en,
                content_hash=content_hash,
                updated_at=utc_datetime(),
            ).on_conflict_do_update(
                index_elements=[
                    LocalizedDescriptionRecord.entity_kind,
                    LocalizedDescriptionRecord.entity_id,
                    LocalizedDescriptionRecord.field_name,
                ],
                set_={
                    "text_en": text_en,
                    "content_hash": content_hash,
                    "updated_at": utc_datetime(),
                },
            ))
        else:
            record.text_en = text_en
            record.content_hash = content_hash
            record.updated_at = utc_datetime()
        changed += 1
    session.flush()
    return {"ok": True, "changed": changed}


def english_texts(session: Session) -> dict[tuple[str, str, str], str]:
    records = session.scalars(select(LocalizedDescriptionRecord)).all()
    return {(record.entity_kind, record.entity_id, record.field_name): record.text_en for record in records}
