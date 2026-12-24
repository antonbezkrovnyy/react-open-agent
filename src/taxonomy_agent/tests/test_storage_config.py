"""Taxonomy storage requires an explicit DSN; isolated tests may still select SQLite explicitly."""

import pytest

from taxonomy_agent.storage import db


def test_taxonomy_database_url_is_required(monkeypatch):
    monkeypatch.delenv("TAXONOMY_DATABASE_URL", raising=False)
    assert db.DEFAULT_DATABASE_URL == ""
    with pytest.raises(RuntimeError, match="TAXONOMY_DATABASE_URL is required"):
        db.database_url()
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", "sqlite:///explicit-test.db")
    assert db.database_url() == "sqlite:///explicit-test.db"
