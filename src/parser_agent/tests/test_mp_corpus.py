import json
from types import SimpleNamespace

import pytest

from parser_agent.domain.mp.response import MpParserResponse

pytestmark = pytest.mark.mp


def test_mp_corpus_researches_only_unknown_and_replays_official(monkeypatch, tmp_path):
    from parser_agent.entrypoints import mp_corpus

    source = tmp_path / "corpus.log"
    source.write_text("raw-one\nraw-two\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mp_corpus, "make_agent", lambda mode: object())
    monkeypatch.setattr(
        mp_corpus.runtime,
        "load_active",
        lambda: (_ for _ in ()).throw(AssertionError("Native Registry must not be read")),
    )
    monkeypatch.setattr(mp_corpus.runtime, "list_feedback", lambda *args, **kwargs: [])
    calls = []

    def execute(raws):
        calls.append(tuple(raws))
        if len(calls) == 1:
            return [
                {"ok": False, "status": "unknown", "dispatch_status": "unknown", "parser_id": None}
                for _raw in raws
            ]
        return [{
            "ok": True,
            "status": "covered",
            "dispatch_status": "covered",
            "parser_id": "example.raw",
            "family": "example",
            "case_id": "case-mp",
            "observation": {"msgid": "106100", "time": "2023-01-01T00:00:00Z"},
            "formula_sha256": "a" * 64,
        } for _raw in raws]

    monkeypatch.setattr(mp_corpus.mp_runtime, "execute_observations", execute)
    response = MpParserResponse(
        decision="new_formula",
        parser_id="example.raw",
        family="example",
        log_description="Example",
        reason="Official replay passed",
        formula_sha256="a" * 64,
    )
    monkeypatch.setattr(mp_corpus, "run_observation", lambda *args, **kwargs: (response, "case-mp"))
    monkeypatch.setattr(mp_corpus.mp_cases, "validated_candidates", lambda: [{
        "case_id": "case-mp",
        "parser_id": "example.raw",
        "family": "example",
        "formula": "TEXT = 'raw'",
        "formula_sha256": "a" * 64,
        "profile": "mp_siem_28.0",
    }])
    monkeypatch.setattr(
        mp_corpus.argparse.ArgumentParser,
        "parse_args",
        lambda self: SimpleNamespace(
            file=source,
            run_name="test-mp-corpus",
            start_line=None,
            end_line=None,
            reset_progress=False,
        ),
    )

    mp_corpus.main()

    summary = json.loads((tmp_path / "tmp" / "test-mp-corpus.initial.summary.json").read_text(encoding="utf-8"))
    assert summary["ok"] is True
    assert summary["target_mode"] == "mp"
    assert summary["runtime"] == "official_rcc_normalizer_cli"
    assert summary["replay_batch_size"] == 100
    assert summary["total_lines"] == 2
    assert summary["researched_this_run"] == 1
    assert summary["covered_without_model"] == 1
    assert summary["validated_formulas"] == 1
    assert summary["uncovered_lines"] == []
    assert calls == [("raw-one", "raw-two"), ("raw-two",), ("raw-one", "raw-two")]
