from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import time

from sqlalchemy import DateTime, String, inspect, text

from parser_agent.storage import db
from parser_agent.storage.migrations import migrate


def test_parser_migrations_round_trip(postgres_registry):
    target = postgres_registry.engine()
    with target.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))

    migrate(target)
    feedback_columns = {
        column["name"]: column["type"]
        for column in inspect(target).get_columns("parser_feedback")
    }
    assert isinstance(feedback_columns["created_at"], DateTime)
    assert feedback_columns["created_at"].timezone is True
    index_names = {index["name"] for index in inspect(target).get_indexes("parser_feedback")}
    assert "uq_parser_feedback_open_dedup" in index_names
    assert "parser_localized_descriptions" in inspect(target).get_table_names()
    assert {"parser_dream_runs", "parser_dream_artifacts", "parser_ingestion_outbox"}.issubset(inspect(target).get_table_names())
    research_columns = {column["name"] for column in inspect(target).get_columns("parser_research")}
    assert {"response_ru", "report_ru"}.issubset(research_columns)

    migrate(target, "0001")
    feedback_columns = {
        column["name"]: column["type"]
        for column in inspect(target).get_columns("parser_feedback")
    }
    assert isinstance(feedback_columns["created_at"], String)
    index_names = {index["name"] for index in inspect(target).get_indexes("parser_feedback")}
    assert "uq_parser_feedback_open_dedup" not in index_names

    migrate(target)
    feedback_columns = {
        column["name"]: column["type"]
        for column in inspect(target).get_columns("parser_feedback")
    }
    assert isinstance(feedback_columns["created_at"], DateTime)
    assert feedback_columns["created_at"].timezone is True


def test_ensure_schema_serializes_concurrent_alembic_calls(postgres_registry, monkeypatch):
    """Parallel inspect/case_status не делят Alembic proxy `script`."""
    active = 0
    peak = 0
    counter_lock = Lock()

    def controlled_migrate(engine):
        nonlocal active, peak
        with counter_lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with counter_lock:
            active -= 1

    monkeypatch.setattr(db, "migrate", controlled_migrate)
    factory = db.SessionFactory(target_engine=postgres_registry.engine(), session_class=db.Session)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: factory.ensure_schema(), range(8)))
    assert peak == 1
