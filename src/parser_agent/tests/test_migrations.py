from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import time

import pytest
from sqlalchemy import DateTime, String, inspect, text

from parser_agent.domain.models.primitives import canonical_hash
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
    assert {
        "parser_dream_runs", "parser_dream_artifacts", "parser_ingestion_outbox",
        "parser_observation_traces", "parser_analysis_runs", "parser_analysis_findings",
        "parser_extraction_requirements",
    }.issubset(inspect(target).get_table_names())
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


def test_semantic_embedding_model_migration_preserves_rows_and_round_trips(postgres_registry):
    target = postgres_registry.engine()
    migrate(target)
    migrate(target, "0006")
    with target.begin() as connection:
        connection.execute(text(
            "INSERT INTO parser_semantic_embeddings "
            "(entity_kind, entity_id, content_hash, model_name, vector) "
            "VALUES ('parser', 'legacy.parser', 'legacy-hash', 'model-a', '[1.0, 0.0]'::jsonb)"
        ))
        connection.execute(text(
            "INSERT INTO parser_metadata (key, value) VALUES ('semantic_index:model-a', 'legacy-state')"
        ))

    expected_columns = ["entity_kind", "entity_id", "model_name"]
    for revision in ("head", "0006", "head"):
        migrate(target, revision)
        primary_key = inspect(target).get_pk_constraint("parser_semantic_embeddings")
        assert primary_key["constrained_columns"] == (
            expected_columns if revision == "head" else expected_columns[:2]
        )
        with target.connect() as connection:
            row = connection.execute(text(
                "SELECT content_hash, model_name, vector FROM parser_semantic_embeddings "
                "WHERE entity_kind = 'parser' AND entity_id = 'legacy.parser'"
            )).one()
        assert row.content_hash == "legacy-hash"
        assert row.model_name == "model-a"
        assert row.vector == [1.0, 0.0]
        with target.connect() as connection:
            state = connection.execute(text(
                "SELECT value FROM parser_metadata WHERE key = 'semantic_index:model-a'"
            )).scalar_one_or_none()
        assert state is None

    with target.begin() as connection:
        connection.execute(text(
            "INSERT INTO parser_semantic_embeddings "
            "(entity_kind, entity_id, content_hash, model_name, vector) "
            "VALUES ('parser', 'legacy.parser', 'model-b-hash', 'model-b', '[0.0, 1.0]'::jsonb)"
        ))
        count = connection.execute(text("SELECT count(*) FROM parser_semantic_embeddings")).scalar_one()
    assert count == 2

    migrate(target, "0006")
    with target.connect() as connection:
        models = connection.execute(text(
            "SELECT model_name FROM parser_semantic_embeddings WHERE entity_kind = 'parser' AND entity_id = 'legacy.parser'"
        )).scalars().all()
        primary_key = inspect(target).get_pk_constraint("parser_semantic_embeddings")
    assert models == ["model-a"]
    assert primary_key["constrained_columns"] == expected_columns[:2]

    migrate(target, "head")
    with target.connect() as connection:
        count = connection.execute(text("SELECT count(*) FROM parser_semantic_embeddings")).scalar_one()
    assert count == 2


def test_ingestion_target_mode_migration_preserves_legacy_rows(postgres_registry):
    from parser_agent.entrypoints import ingest

    target = postgres_registry.engine()
    legacy_raw = "legacy raw with canonical identity"
    legacy_id = canonical_hash(legacy_raw)
    migrate(target)
    migrate(target, "0008")
    with target.begin() as connection:
        connection.execute(text(
            "INSERT INTO parser_ingestion_outbox "
            "(ingestion_id, raw, status, attempts, trace_path, created_at, updated_at) "
            "VALUES (:identifier, :raw, 'pending', 0, 'tmp/legacy.jsonl', now(), now())"
        ), {"identifier": legacy_id, "raw": legacy_raw})

    migrate(target, "head")
    columns = {column["name"] for column in inspect(target).get_columns("parser_ingestion_outbox")}
    assert "target_mode" in columns
    with target.connect() as connection:
        mode = connection.execute(text(
            "SELECT target_mode FROM parser_ingestion_outbox WHERE ingestion_id = :identifier"
        ), {"identifier": legacy_id}).scalar_one()
    assert mode == "native"

    existing = ingest.enqueue_raw(legacy_raw, target_mode="native")
    assert existing["ingestion_id"] == legacy_id
    with target.connect() as connection:
        count = connection.execute(text("SELECT count(*) FROM parser_ingestion_outbox")).scalar_one()
    assert count == 1

    migrate(target, "0008")
    columns = {column["name"] for column in inspect(target).get_columns("parser_ingestion_outbox")}
    assert "target_mode" not in columns
    migrate(target, "head")


@pytest.mark.parametrize("status", ["pending", "covered"])
def test_ingestion_downgrade_refuses_any_non_native_rows(postgres_registry, status):
    target = postgres_registry.engine()
    migrate(target)
    with target.begin() as connection:
        connection.execute(text(
            "INSERT INTO parser_ingestion_outbox "
            "(ingestion_id, raw, target_mode, status, attempts, trace_path, created_at, updated_at) "
            "VALUES (:identifier, 'raw', 'mp', :status, 0, 'tmp/mp.jsonl', now(), now())"
        ), {"identifier": f"mp-{status}", "status": status})

    with pytest.raises(RuntimeError, match="ingestion_downgrade_non_native_rows"):
        migrate(target, "0008")
    columns = {column["name"] for column in inspect(target).get_columns("parser_ingestion_outbox")}
    assert "target_mode" in columns


def test_ensure_schema_serializes_concurrent_alembic_calls(postgres_registry, monkeypatch):
    """Parallel inspect/case_status не делят Alembic proxy `script`."""
    active = 0
    peak = 0
    calls = 0
    counter_lock = Lock()

    def controlled_migrate(engine):
        nonlocal active, peak, calls
        with counter_lock:
            active += 1
            calls += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with counter_lock:
            active -= 1

    monkeypatch.setattr(db, "migrate", controlled_migrate)
    db.reset_schema_cache()
    factory = db.SessionFactory(target_engine=postgres_registry.engine(), session_class=db.Session)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: factory.ensure_schema(), range(8)))
    assert peak == 1
    assert calls == 1
    factory.ensure_schema()
    assert calls == 1
    db.reset_schema_cache()
    factory.ensure_schema()
    assert calls == 2
