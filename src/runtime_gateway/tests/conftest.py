import pytest


@pytest.fixture(autouse=True)
def isolate_runtime_mode(monkeypatch, tmp_path):
    """Keep ambient modes and persistent local databases out of isolated tests."""
    monkeypatch.setenv("RUNTIME_TAXONOMY_MODE", "factory")
    monkeypatch.setenv("TAXONOMY_MODE", "factory")
    monkeypatch.setenv("RUNTIME_STATE_DATABASE_URL", f"sqlite:///{tmp_path / 'default-runtime.db'}")
