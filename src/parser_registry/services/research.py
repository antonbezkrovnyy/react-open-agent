from parser_registry.domain.models import ParserResponse, ResearchReport
from parser_registry.storage import releases, research
from parser_registry.storage.db import SessionFactory
from parser_registry.services.publication import SemanticIndexer


def save_research(
    factory: SessionFactory,
    response: ParserResponse,
    report: ResearchReport | None,
    index_snapshot: SemanticIndexer,
) -> dict:
    with factory.session_scope() as session:
        record = research.add_research(session, response, report)
        semantic_index = index_snapshot(session, releases.load_active(session))
        if not semantic_index.get("ok", False):
            session.rollback()
            return {"ok": False, "error": "semantic_index_failed", "semantic_index": semantic_index}
        return {"ok": True, "id": record.id, "semantic_index": semantic_index}
