"""Хранилище локализации: журнал research и запись перевода response_ru.

Перевод делает LLM (agent.localization), здесь только чтение записей и
аккуратная запись response_ru с привязкой source_text к исходному тексту.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from normalization_agent.storage.models import NormalizationResearchRecord


def research_records(session: Session) -> list[NormalizationResearchRecord]:
    return list(session.scalars(select(NormalizationResearchRecord).order_by(NormalizationResearchRecord.id)).all())


def set_response_ru(session: Session, research_id: int, text: str, source_text: str, updated_at) -> None:
    record = session.get(NormalizationResearchRecord, research_id)
    if record is None:
        # перевод пишется только по research-записи, полученной тем же прогоном; исчезновение — гонка
        raise RuntimeError("normalization_research_not_found")
    record.response_ru = {"text": text, "source_text": source_text}
    record.updated_at = updated_at
