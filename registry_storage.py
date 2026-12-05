from contextlib import contextmanager

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from parser_registry.domain.models import ParserResponse, RegistrySnapshot, ResearchReport
from parser_registry.domain.primitives import canonical_hash
from parser_registry.services.publication import publish_draft as publish_release
from parser_registry.services.publication import with_evidence_history as merge_release_history
from parser_registry.services.research import save_research as save_research_result
from parser_registry.storage import drafts, releases, research
from parser_registry.storage.db import SessionFactory, database_url, engine_for, utcnow
from parser_registry.storage.models import (
    JSON_VALUE as JSON_VALUE,
    Base as Base,
    DraftRecord as DraftRecord,
    FeedbackRecord,
    MetadataRecord as MetadataRecord,
    ReleaseRecord as ReleaseRecord,
    ResearchRecord as ResearchRecord,
    SemanticEmbeddingRecord,
)
from registry_semantic import index_snapshot as _index_snapshot


def engine():
    return engine_for(database_url())


def ensure_schema() -> None:
    SessionFactory(target_engine=engine(), session_class=Session).ensure_schema()


def _factory() -> SessionFactory:
    return SessionFactory(
        target_engine=engine(),
        session_class=Session,
        schema_initializer=ensure_schema,
    )


@contextmanager
def session_scope():
    with _factory().session_scope() as session:
        yield session


def save_draft(snapshot: RegistrySnapshot, base_release: int | None = None) -> dict:
    with session_scope() as session:
        return drafts.save_draft(session, snapshot, base_release)


def get_draft(draft_id: str) -> dict | None:
    with Session(engine()) as session:
        return drafts.get_draft(session, draft_id)


def load_active() -> RegistrySnapshot:
    ensure_schema()
    with Session(engine()) as session:
        return releases.load_active(session)


def load_release(version: int) -> RegistrySnapshot | None:
    with Session(engine()) as session:
        return releases.load_release(session, version)


def with_evidence_history(snapshot: RegistrySnapshot) -> RegistrySnapshot:
    return merge_release_history(_factory(), snapshot)


def publish_draft(draft_id: str) -> dict:
    return publish_release(_factory(), draft_id, _index_snapshot)


def counts() -> dict:
    snapshot = load_active()
    return {
        "release": snapshot.version,
        "literals": len(snapshot.literals),
        "atoms": len(snapshot.atoms),
        "composites": len(snapshot.composites),
        "parsers": len(snapshot.parsers),
        "families": len({item.family for item in snapshot.parsers}),
        "semantic_embeddings": semantic_count(),
        **feedback_counts(),
    }


def report_feedback(
    category: str,
    summary: str,
    evidence: list[str] | None = None,
    blocking: bool = False,
    agent: str = "parser",
    target_agent: str = "",
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    category = category.strip()
    summary = summary.strip()
    if agent not in {"parser", "normalization"}:
        raise ValueError("feedback_agent_must_be_parser_or_normalization")
    if target_agent not in {"", "parser", "normalization"}:
        raise ValueError("feedback_target_agent_must_be_parser_or_normalization")
    if not category or not summary:
        raise ValueError("feedback_category_and_summary_required")
    signature = {"agent": agent, "target_agent": target_agent, "category": category, "summary": summary}
    key = canonical_hash(signature)
    with session_scope() as session:
        record = session.scalar(select(FeedbackRecord).where(
            FeedbackRecord.dedup_key == key,
            FeedbackRecord.status == "open",
        ))
        now = utcnow()
        if record is None:
            record = FeedbackRecord(
                dedup_key=key,
                category=category,
                summary=summary,
                evidence=evidence or [],
                blocking=blocking,
                agent=agent,
                target_agent=target_agent,
                proposed_contract=proposed_contract.strip(),
                details=details or {},
                created_at=now,
                updated_at=now,
            )
            session.add(record)
        else:
            record.evidence = list(dict.fromkeys([*record.evidence, *(evidence or [])]))
            record.blocking = record.blocking or blocking
            record.proposed_contract = proposed_contract.strip() or record.proposed_contract
            record.details = {**record.details, **(details or {})}
            record.occurrences += 1
            record.updated_at = now
        session.flush()
        return {
            "ok": True,
            "id": record.id,
            "blocking": record.blocking,
            "agent": record.agent,
            "target_agent": record.target_agent,
        }


def list_feedback(
    status: str | None = "open",
    agent: str | None = None,
    target_agent: str = "",
    category: str = "",
    query: str = "",
    inbox: bool = False,
) -> list[dict]:
    with Session(engine()) as session:
        statement = select(FeedbackRecord).order_by(FeedbackRecord.id.desc())
        if status is not None:
            statement = statement.where(FeedbackRecord.status == status)
        if agent is not None and inbox:
            statement = statement.where(or_(FeedbackRecord.agent == agent, FeedbackRecord.target_agent == agent))
        elif agent is not None:
            statement = statement.where(FeedbackRecord.agent == agent)
        if target_agent:
            statement = statement.where(FeedbackRecord.target_agent == target_agent)
        if category:
            statement = statement.where(FeedbackRecord.category == category)
        records = session.scalars(statement).all()
        normalized_query = query.strip().lower()
        if normalized_query:
            records = [item for item in records if normalized_query in " ".join([
                item.category,
                item.summary,
                item.proposed_contract,
                *item.evidence,
            ]).lower()]
        return [{
            "id": item.id,
            "agent": item.agent,
            "target_agent": item.target_agent,
            "category": item.category,
            "summary": item.summary,
            "evidence": item.evidence,
            "blocking": item.blocking,
            "status": item.status,
            "occurrences": item.occurrences,
            "resolution": item.resolution,
            "proposed_contract": item.proposed_contract,
            "details": item.details,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        } for item in records]


def resolve_feedback(feedback_id: int, resolution: str) -> dict:
    with session_scope() as session:
        record = session.get(FeedbackRecord, feedback_id)
        if record is None:
            return {"ok": False, "error": "feedback_not_found"}
        record.status = "resolved"
        record.resolution = resolution
        record.updated_at = utcnow()
        return {"ok": True, "id": feedback_id}


def feedback_counts() -> dict:
    open_items = list_feedback("open")
    return {
        "open_feedback": len(open_items),
        "blocking_feedback": sum(item["blocking"] for item in open_items),
    }


def save_research(response: ParserResponse, report: ResearchReport | None = None) -> dict:
    return save_research_result(_factory(), response, report, _index_snapshot)


def get_research(research_id: int) -> dict | None:
    with Session(engine()) as session:
        return research.get_research(session, research_id)


def research_count() -> int:
    with Session(engine()) as session:
        return research.research_count(session)


def semantic_count() -> int:
    with Session(engine()) as session:
        return len(session.scalars(select(SemanticEmbeddingRecord)).all())
