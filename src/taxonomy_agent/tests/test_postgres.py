"""PostgreSQL integration; run only against a disposable taxonomy test database."""

import os

import pytest
from sqlalchemy import create_engine, inspect

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.runtime import TaxonomyService
from taxonomy_agent.storage.db import SCHEMA_READY
from taxonomy_agent.storage.migrations import migrate


pytestmark = pytest.mark.db


def test_postgres_migration_and_publication_roundtrip(
    candidate: TaxonomySnapshot,
    normalization_service,
    monkeypatch,
):
    url = os.getenv("TAXONOMY_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("TAXONOMY_DATABASE_URL must point to a disposable PostgreSQL database")
    target = create_engine(url)
    with target.begin() as connection:
        for table in (
            "taxonomy_feedback",
            "taxonomy_research",
            "taxonomy_cases",
            "taxonomy_semantic_embeddings",
            "taxonomy_drafts",
            "taxonomy_releases",
            "taxonomy_metadata",
            "taxonomy_alembic_version",
        ):
            connection.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")
    SCHEMA_READY.discard(url)
    migrate(target)
    assert "taxonomy_alembic_version" in inspect(target).get_table_names()

    service = TaxonomyService(normalization_service, embedding_model="postgres-test", semantic_mode="lexical")
    saved = service.save_draft(candidate, normalization_release=1)
    published = service.publish_draft(saved["draft_id"])
    assert published["ok"] is True, published
    assert published["version"] == 1
    assert service.load_active().mappings == candidate.mappings

    migrate(target, "base")
    remaining = set(inspect(target).get_table_names())
    assert not remaining.intersection({
        "taxonomy_metadata",
        "taxonomy_releases",
        "taxonomy_drafts",
        "taxonomy_semantic_embeddings",
        "taxonomy_cases",
        "taxonomy_research",
        "taxonomy_feedback",
    })
    SCHEMA_READY.discard(url)
