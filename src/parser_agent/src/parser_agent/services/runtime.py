from contextlib import contextmanager

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from parser_agent.domain.models import ParserResponse, RegistrySnapshot, ResearchReport
from parser_agent.engine import compact_snapshot, execute_observation, execute_parser
from parser_agent.services import exchange as exchange_service
from parser_agent.services.publication import publish_draft as publish_release
from parser_agent.services.publication import with_evidence_history as merge_release_history
from parser_agent.services.research import save_research as save_research_result
from parser_agent.storage import drafts, dream_artifacts, dream_runs, feedback as feedback_repository, ingestion, localization, releases, research, trace_analysis as analysis_repository
from parser_agent.storage.db import SessionFactory, database_url, engine_for
from parser_agent.storage.models import (
    Base as Base,
    DraftRecord as DraftRecord,
    ReleaseRecord as ReleaseRecord,
    ResearchRecord as ResearchRecord,
    SemanticEmbeddingRecord,
)
from parser_agent.services.semantic import index_snapshot as _index_snapshot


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


def cleanup_drafts() -> dict:
    with session_scope() as session:
        return drafts.delete_published(session)


def load_active() -> RegistrySnapshot:
    ensure_schema()
    with Session(engine()) as session:
        return releases.load_active(session)


def load_release(version: int) -> RegistrySnapshot | None:
    with Session(engine()) as session:
        return releases.load_release(session, version)


def parse(raw: str, parser_id: str | None = None) -> dict:
    """Execute the active registry synchronously without creating an authoring case."""
    snapshot = load_active()
    if parser_id is None:
        result = execute_observation(snapshot, raw)
    else:
        parser = next((item for item in snapshot.parsers if item.parser_id == parser_id), None)
        if parser is None:
            result = {
                "status": "rejected",
                "dispatch_status": "unknown",
                "ok": False,
                "raw": raw,
                "parser_id": parser_id,
                "captures": {},
                "residual": raw,
                "trace": [],
                "error": "parser_not_found",
                "matches": [],
            }
        else:
            executed = execute_parser(snapshot, parser, raw)
            result = {
                "status": "parsed" if executed["ok"] else "rejected",
                "dispatch_status": "covered" if executed["ok"] else "unknown",
                "ok": executed["ok"],
                "raw": raw,
                "parser_id": parser_id,
                "captures": executed["captures"],
                "residual": executed["residual"],
                "trace": executed["trace"],
                "error": executed["error"],
            }
    return {**result, "parser_release": snapshot.version}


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
    with session_scope() as session:
        return feedback_repository.report_feedback(
            session, category, summary, evidence, blocking, agent, target_agent, proposed_contract, details,
        )


def list_feedback(
    status: str | None = "open",
    agent: str | None = None,
    target_agent: str = "",
    category: str = "",
    query: str = "",
    inbox: bool = False,
) -> list[dict]:
    with Session(engine()) as session:
        return feedback_repository.list_feedback(session, status, agent, target_agent, category, query, inbox)


def resolve_feedback(feedback_id: int, resolution: str) -> dict:
    with session_scope() as session:
        return feedback_repository.resolve_feedback(session, feedback_id, resolution)


def list_exchange_messages(
    *,
    status: str | None = "open",
    recipient: str = "",
    sender: str = "",
    kind: str = "",
) -> list[dict]:
    return exchange_service.list_messages(status=status, recipient=recipient, sender=sender, kind=kind)


def create_extraction_requirement(payload: dict) -> dict:
    """Typed parser-owned extraction requirement seam for Normalization.

    Replaces the legacy Exchange mailbox delivery: the requirement is stored in the
    parser's own durable `parser_extraction_requirements` contract and executed via
    `/v1/requirements/{id}/execute`, not as an `ExchangeRequest`.
    """
    from parser_agent.domain.models.requirements import ExtractionRequirement
    from parser_agent.services import requirements as requirement_service

    requirement = ExtractionRequirement(**payload)
    return requirement_service.create_requirement(requirement)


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


def list_research_records() -> list:
    with Session(engine()) as session:
        return research.list_research(session)


def localize_research(items: list[dict]) -> dict:
    with session_scope() as session:
        for item in items:
            research.update_localization(session, item["research_id"], item["response_ru"], item["report_ru"])
    return {"ok": True, "records": len(items)}


def english_descriptions() -> dict:
    with Session(engine()) as session:
        return localization.english_texts(session)


def save_english_descriptions(entries: list[dict]) -> dict:
    with session_scope() as session:
        return localization.upsert_english(session, entries)


def research_count() -> int:
    with Session(engine()) as session:
        return research.research_count(session)


def semantic_count() -> int:
    with Session(engine()) as session:
        # COUNT всегда даёт ровно одну строку (см. storage/research.research_count).
        return session.execute(select(func.count()).select_from(SemanticEmbeddingRecord)).scalar_one()


def run_dream(request=None, raws: list[str] | None = None) -> dict:
    from parser_agent.services.dream import run_dream as _run_dream

    return _run_dream(
        load_active(),
        request,
        raws,
        english_texts=english_descriptions(),
        research_records=list_research_records(),
    )


def get_dream_run(dream_run_id: str) -> dict | None:
    with Session(engine()) as session:
        return dream_runs.get_run(session, dream_run_id)


def list_dream_runs(status: str | None = None, limit: int = 50) -> list[dict]:
    with Session(engine()) as session:
        return dream_runs.list_runs(session, status=status, limit=limit)


def get_dream_artifact(dream_run_id: str, kind: str) -> dict | None:
    with Session(engine()) as session:
        return dream_artifacts.get_artifact(session, dream_run_id, kind)


def list_dream_artifacts(dream_run_id: str) -> list[dict]:
    with Session(engine()) as session:
        return dream_artifacts.list_artifacts(session, dream_run_id)


def persist_observation_trace(**trace) -> dict:
    from parser_agent.services import observation_traces

    return observation_traces.save_from_file(**trace)


def get_observation_trace(trace_id: str) -> dict | None:
    from parser_agent.services import observation_traces

    return observation_traces.get(trace_id)


def list_observation_traces(
    *,
    include_content: bool = False,
    runtime_run_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    from parser_agent.services import observation_traces

    return observation_traces.list_latest(
        per_status=limit,
        include_content=include_content,
        runtime_run_id=runtime_run_id,
    )


def get_analysis_run(analysis_id: str) -> dict | None:
    with Session(engine()) as session:
        return analysis_repository.get_run(session, analysis_id)


def list_analysis_runs(
    status: str | None = None,
    runtime_run_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    with Session(engine()) as session:
        return analysis_repository.list_runs(session, status=status, runtime_run_id=runtime_run_id, limit=limit)


def list_analysis_findings(analysis_id: str = "", limit: int = 100) -> list[dict]:
    with Session(engine()) as session:
        return analysis_repository.list_findings(session, analysis_id=analysis_id, limit=limit)


def get_ingestion(ingestion_id: str) -> dict | None:
    with Session(engine()) as session:
        return ingestion.get(session, ingestion_id)


def list_ingestion(status: str | None = None, limit: int = 100) -> list[dict]:
    with Session(engine()) as session:
        return ingestion.list_records(session, status=status, limit=limit)


def start_case(raw: str) -> dict:
    from parser_agent.services import cases

    return cases.start_case(raw)


def get_case(case_id: str) -> dict | None:
    from parser_agent.services import cases

    return cases.get_case(case_id)


def fill_case(case_id: str, **slots) -> dict:
    from parser_agent.services import cases

    return cases.fill_form(case_id, **slots)


def attach_case_draft(
    case_id: str,
    draft_id: str,
    *,
    expected_draft_id: str | None = None,
    check_draft_unchanged: bool = False,
) -> dict:
    from parser_agent.services import cases

    return cases.attach_draft(
        case_id,
        draft_id,
        expected_draft_id=expected_draft_id,
        check_draft_unchanged=check_draft_unchanged,
    )


def attach_case_publication(
    case_id: str,
    draft_id: str,
    release: int,
    *,
    expected_draft_id: str | None = None,
    check_draft_unchanged: bool = False,
) -> dict:
    from parser_agent.services import cases

    return cases.attach_publication(
        case_id,
        draft_id,
        release,
        expected_draft_id=expected_draft_id,
        check_draft_unchanged=check_draft_unchanged,
    )


def case_status(case_id: str) -> dict:
    from parser_agent.services import cases

    return cases.case_status(case_id)


def mark_case_submitted(case_id: str, response) -> dict:
    from parser_agent.services import cases

    return cases.mark_submitted(case_id, response)


def attach_case_research(case_id: str, research_id: int) -> dict:
    from parser_agent.services import cases

    return cases.attach_research(case_id, research_id)


def case_was_submitted(case_id: str, response) -> bool:
    from parser_agent.services import cases

    return cases.case_was_submitted(case_id, response)

def apply_compaction() -> dict:
    snapshot = load_active()
    compacted, compaction = compact_snapshot(snapshot)
    if not compaction["changed"]:
        return {"ok": True, "status": "unchanged", "version": snapshot.version, "compaction": compaction}
    if not compaction["equivalence"]["ok"]:
        return {"ok": False, "error": "compaction_equivalence_failed", "compaction": compaction}
    saved = save_draft(
        compacted.model_copy(update={"version": 0}),
        base_release=snapshot.version,
    )
    published = publish_draft(saved["draft_id"])
    return {**published, "compaction": compaction}
