from sqlalchemy import func, select
from sqlalchemy.orm import Session

from parser_agent.domain.models import ParserResponse, ResearchReport

from .db import utc_datetime
from .models import ResearchRecord


def add_research(
    session: Session,
    response: ParserResponse,
    report: ResearchReport | None = None,
) -> ResearchRecord:
    report = report or response.research_report
    record = ResearchRecord(
        response=response.model_dump(mode="json", exclude={"research_report"}),
        report=report.model_dump(mode="json") if report is not None else None,
        created_at=utc_datetime(),
    )
    session.add(record)
    session.flush()
    return record


def get_research(session: Session, research_id: int) -> dict | None:
    record = session.get(ResearchRecord, research_id)
    if record is None:
        return None
    return {
        "response": ParserResponse.model_validate(record.response),
        "report": ResearchReport.model_validate(record.report) if record.report is not None else None,
        "response_ru": record.response_ru,
        "report_ru": record.report_ru,
    }


def list_research(session: Session) -> list[ResearchRecord]:
    return list(session.scalars(select(ResearchRecord).order_by(ResearchRecord.id)).all())


def update_localization(session: Session, research_id: int, response_ru: dict, report_ru: dict | None) -> None:
    record = session.get(ResearchRecord, research_id)
    if record is None:
        raise ValueError("research_not_found")
    record.response_ru = response_ru
    record.report_ru = report_ru
    session.flush()


def research_count(session: Session) -> int:
    # COUNT всегда даёт ровно одну строку; scalar_one честно кодирует инвариант
    # (пустого результата быть не может) и не оставляет None в типе.
    return session.execute(select(func.count()).select_from(ResearchRecord)).scalar_one()
