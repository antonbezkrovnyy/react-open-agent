import pytest


@pytest.fixture(autouse=True)
def isolate_runtime_mode(monkeypatch):
    """Keep ambient shell/uv .env MP selections out of the default-Factory tests."""
    monkeypatch.setenv("RUNTIME_TAXONOMY_MODE", "factory")
    monkeypatch.setenv("TAXONOMY_MODE", "factory")
