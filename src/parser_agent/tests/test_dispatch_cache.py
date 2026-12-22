import importlib

from parser_agent.engine import clear_dispatch_cache, clear_validation_cache, dispatch, validate_snapshot
from tests.characterization_support import JSON_RAW, characterization_snapshot


def test_dispatch_is_cached_by_content_and_returns_independent_results(monkeypatch):
    clear_dispatch_cache()
    dispatch_module = importlib.import_module("parser_agent.engine.dispatch")
    original = dispatch_module.execute_parser
    calls = []

    def counted(snapshot, parser, raw):
        calls.append((parser.parser_id, raw))
        return original(snapshot, parser, raw)

    monkeypatch.setattr(dispatch_module, "execute_parser", counted)
    snapshot = characterization_snapshot()
    try:
        first = dispatch(snapshot, JSON_RAW)
        assert len(calls) == len(snapshot.parsers)
        assert dispatch(snapshot, JSON_RAW) == first
        assert len(calls) == len(snapshot.parsers)

        first["result"]["captures"]["action"] = "mutated"
        assert dispatch(snapshot, JSON_RAW)["result"]["captures"]["action"] == "denied"
        assert dispatch(characterization_snapshot(), JSON_RAW)["status"] == "covered"
        assert len(calls) == len(snapshot.parsers)
    finally:
        clear_dispatch_cache()


def test_validation_executes_each_parser_raw_pair_once_and_caches_success(monkeypatch):
    clear_dispatch_cache()
    clear_validation_cache()
    validate_module = importlib.import_module("parser_agent.engine.validate")
    original = validate_module.execute_parser
    calls = []

    def counted(snapshot, parser, raw):
        calls.append((parser.parser_id, raw))
        return original(snapshot, parser, raw)

    monkeypatch.setattr(validate_module, "execute_parser", counted)
    snapshot = characterization_snapshot()
    try:
        first = validate_snapshot(snapshot)
        assert first["ok"] is True
        assert len(calls) == len(set(calls))
        second = validate_snapshot(snapshot)
        assert second == first
        assert len(calls) == len(set(calls))
        second["ok"] = False
        assert validate_snapshot(snapshot)["ok"] is True
        assert len(calls) == len(set(calls))
    finally:
        clear_dispatch_cache()
        clear_validation_cache()


def test_failed_validation_is_not_cached(monkeypatch):
    clear_validation_cache()
    validate_module = importlib.import_module("parser_agent.engine.validate")
    calls = []

    class Snapshot:
        def content_hash(self):
            return "invalid-snapshot"

    def invalid(snapshot):
        calls.append(snapshot)
        return {"ok": False, "issues": []}

    monkeypatch.setattr(validate_module, "_validate_snapshot_uncached", invalid)
    try:
        assert validate_snapshot(Snapshot())["ok"] is False
        assert validate_snapshot(Snapshot())["ok"] is False
        assert len(calls) == 2
    finally:
        clear_validation_cache()
