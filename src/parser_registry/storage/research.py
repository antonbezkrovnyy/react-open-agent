from sqlalchemy import select
from sqlalchemy.orm import Session

from parser_registry.domain.models import ParserResponse, ResearchReport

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
    }


def research_count(session: Session) -> int:
    return len(session.scalars(select(ResearchRecord)).all())
