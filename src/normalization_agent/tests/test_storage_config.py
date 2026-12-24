"""Storage configuration never creates an implicit local database."""

import pytest

from normalization_agent.storage import db


def test_normalization_database_url_is_required(monkeypatch):
    monkeypatch.delenv("NORMALIZATION_DATABASE_URL", raising=False)
    assert db.DEFAULT_DATABASE_URL == ""
    with pytest.raises(RuntimeError, match="NORMALIZATION_DATABASE_URL is required"):
        db.database_url()
    monkeypatch.setenv("NORMALIZATION_DATABASE_URL", "sqlite:///explicit-test.db")
    assert db.database_url() == "sqlite:///explicit-test.db"
