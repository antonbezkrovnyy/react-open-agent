"""Storage configuration requires explicit isolated PostgreSQL without implicit fallbacks."""

import pytest

from normalization_agent.storage import db


def test_normalization_database_url_is_required_and_postgresql_only(monkeypatch):
    monkeypatch.delenv("NORMALIZATION_DATABASE_URL", raising=False)
    assert db.DEFAULT_DATABASE_URL == ""
    with pytest.raises(RuntimeError, match="NORMALIZATION_DATABASE_URL is required"):
        db.database_url()

    selected = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test"
    monkeypatch.setenv("NORMALIZATION_DATABASE_URL", selected)
    assert db.database_url() == selected
    with pytest.raises(ValueError, match="normalization_database_url_requires_postgresql"):
        db.engine_for("sqlite:///forbidden.db")
