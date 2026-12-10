import importlib

from parser_registry.engine import clear_dispatch_cache, dispatch, validate_snapshot
from parser_registry.tests.characterization_support import JSON_RAW, characterization_snapshot


def test_dispatch_is_cached_by_content_and_returns_independent_results(monkeypatch):
    clear_dispatch_cache()
    dispatch_module = importlib.import_module("parser_registry.engine.dispatch")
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


def test_validation_executes_each_parser_raw_pair_once(monkeypatch):
    clear_dispatch_cache()
    validate_module = importlib.import_module("parser_registry.engine.validate")
    original = validate_module.execute_parser
    calls = []

    def counted(snapshot, parser, raw):
        calls.append((parser.parser_id, raw))
        return original(snapshot, parser, raw)

    monkeypatch.setattr(validate_module, "execute_parser", counted)
    snapshot = characterization_snapshot()
    try:
        assert validate_snapshot(snapshot)["ok"] is True
        assert len(calls) == len(set(calls))
    finally:
        clear_dispatch_cache()
