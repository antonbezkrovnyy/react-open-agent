"""Workflow composition with fake LLM stages and real deterministic rule backends."""

import pytest

from coordinated_workflow.config import Settings
from coordinated_workflow.errors import WorkflowStageError
from coordinated_workflow.models import CoordinatedRequest
from coordinated_workflow.runner import run_coordinated
from parser_agent.domain import ParserResponse
from rule_orchestration import NativeBackend, load_mp_siem_28_taxonomy, synthetic_rubackup_603_spec


def fixture():
    spec = synthetic_rubackup_603_spec()
    candidate = NativeBackend.lower(spec, load_mp_siem_28_taxonomy())
    parser_snapshot = candidate.parser.model_copy(update={"version": 1})
    normalization_snapshot = candidate.normalization.model_copy(update={"version": 1})
    selected = next(case for case in spec.evidence.cases if case.case_id == "ipv4_full_aware_timestamp")
    request = CoordinatedRequest(
        rule_id=spec.rule_id,
        case_id=selected.case_id,
        raw=selected.raw,
        context={"reference_time": "2026-12-21T00:00:00+00:00"},
        evidence=spec.evidence.model_dump(mode="json"),
    )
    return spec, parser_snapshot, normalization_snapshot, request


def test_sequential_workflow_uses_case_callbacks_and_real_assembly(monkeypatch, tmp_path):
    spec, parser_snapshot, normalization_snapshot, request = fixture()
    request = request.model_copy(update={"mp_formula": "existing formula"})
    calls = []
    parser_case = {
        "case_id": "parser-case",
        "status": "submitted",
        "form": {"coordinated_extraction": spec.extraction.model_dump(mode="json")},
    }
    normalization_case = {
        "case_id": "normalization-case",
        "status": "submitted",
        "form": {
            "coordinated_payload": [item.model_dump(mode="json") for item in spec.transformations],
        },
    }
    taxonomy_case = {
        "case_id": "taxonomy-case",
        "status": "submitted",
        "form": {"coordinated_event": spec.event.model_dump(mode="json")},
    }

    monkeypatch.setattr("coordinated_workflow.runner.parser_runtime.load_active", lambda: parser_snapshot)
    monkeypatch.setattr("coordinated_workflow.runner.parser_runtime.get_case", lambda _: parser_case)
    monkeypatch.setattr("coordinated_workflow.runner.parser_runtime.list_feedback", lambda *args, **kwargs: [])
    monkeypatch.setattr("coordinated_workflow.runner.list_normalization_feedback", lambda: [])
    monkeypatch.setattr("coordinated_workflow.runner.normalization_work", lambda *args: {})

    class FakeNormalizationService:
        def __init__(self, parser, normalization):
            assert parser is parser_snapshot
            assert normalization is normalization_snapshot

        def start_case(self, parser_id, raw, context):
            assert raw == request.raw
            assert context["reference_time"] == "2026-12-21T00:00:00+00:00"
            return {"case_id": "normalization-case"}

        def get_case(self, case_id):
            assert case_id == "normalization-case"
            return normalization_case

    class FakeTaxonomyService:
        def get_case(self, case_id):
            assert case_id == "taxonomy-case"
            return taxonomy_case

        def feedback(self, status):
            assert status == "open"
            return {"items": []}

    monkeypatch.setattr("coordinated_workflow.runner.NormalizationService", FakeNormalizationService)

    def parser_stage(agent, raw, **kwargs):
        calls.append("parser")
        assert raw == request.raw
        trace_path = kwargs["trace_path"]
        assert trace_path.name == "parser.jsonl"
        assert trace_path.parent.name == "traces"
        assert trace_path.parent.parent.parent == tmp_path / "run-test"
        assert kwargs["mp_formula"] == "existing formula"
        kwargs["case_started"]({"case_id": "parser-case"})
        return ParserResponse(
            decision="reuse",
            parser_id=request.rule_id,
            log_description="RuBackup 603",
            reason="Active parser reuse",
        ), 7

    def normalization_stage(*args, **kwargs):
        calls.append("normalization")
        assert kwargs["case_id"] == "normalization-case"
        assert kwargs["target_mode"] == "coordinated"
        assert kwargs["mp_formula"] == "existing formula"
        assert kwargs["allow_save"] is False and kwargs["allow_publish"] is False
        return {"ok": True}

    def taxonomy_stage(service, parser_id, raw, **kwargs):
        calls.append("taxonomy")
        assert raw == request.raw
        assert kwargs["target_mode"] == "coordinated"
        assert kwargs["mp_formula"] == "existing formula"
        assert kwargs["allow_save"] is False and kwargs["allow_publish"] is False
        return {"ok": True, "case": {"case_id": "taxonomy-case"}}

    result = run_coordinated(
        request,
        settings=Settings(output_dir=str(tmp_path / "run-test")),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
        taxonomy_service=FakeTaxonomyService(),
        parser_agent=object(),
        parser_runner=parser_stage,
        normalization_runner=normalization_stage,
        taxonomy_runner=taxonomy_stage,
    )

    assert calls == ["parser", "normalization", "taxonomy"]
    assert result.ok is True
    report = result.report()
    assert report["acceptance"]["native_replay"] == "passed"
    assert report["acceptance"]["native_replay_cases"] == 6
    assert report["acceptance"]["mp_validation"] == "passed"
    assert report["acceptance"]["mp_external"] == "unavailable"
    assert report["stages"]["parser"]["case_id"] == "parser-case"
    assert report["stages"]["normalization"]["case_id"] == "normalization-case"
    assert report["stages"]["taxonomy"]["case_id"] == "taxonomy-case"
    assert result.formula


def test_later_failure_reports_partial_parser_and_normalization_ids(monkeypatch, tmp_path):
    spec, parser_snapshot, normalization_snapshot, request = fixture()
    parser_case = {
        "case_id": "parser-case",
        "status": "submitted",
        "form": {"coordinated_extraction": spec.extraction.model_dump(mode="json")},
    }
    monkeypatch.setattr("coordinated_workflow.runner.parser_runtime.load_active", lambda: parser_snapshot)
    monkeypatch.setattr("coordinated_workflow.runner.parser_runtime.get_case", lambda _: parser_case)
    monkeypatch.setattr("coordinated_workflow.runner.normalization_work", lambda *args: {})

    class FakeNormalizationService:
        def __init__(self, *args):
            pass

        def start_case(self, *args):
            return {"case_id": "normalization-case"}

    monkeypatch.setattr("coordinated_workflow.runner.NormalizationService", FakeNormalizationService)

    def parser_stage(agent, raw, **kwargs):
        kwargs["case_started"]({"case_id": "parser-case"})
        return ParserResponse(
            decision="reuse",
            parser_id=request.rule_id,
            log_description="RuBackup 603",
            reason="Active parser reuse",
        ), 7

    def fail_normalization(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    with pytest.raises(WorkflowStageError) as captured:
        run_coordinated(
            request,
            settings=Settings(output_dir=str(tmp_path)),
            parser_snapshot=parser_snapshot,
            normalization_snapshot=normalization_snapshot,
            parser_agent=object(),
            parser_runner=parser_stage,
            normalization_runner=fail_normalization,
        )
    error = captured.value
    assert error.code == "workflow_agent_failed"
    assert error.stage == "normalization"
    assert error.details["case_id"] == "normalization-case"
    assert error.details["stages"]["parser"]["case_id"] == "parser-case"
    assert error.report()["cross_registry_transaction"] is False


def test_raw_must_match_explicit_evidence_case(tmp_path):
    spec, parser_snapshot, normalization_snapshot, request = fixture()
    invalid = request.model_copy(update={"raw": "different raw"})
    with pytest.raises(WorkflowStageError) as captured:
        run_coordinated(
            invalid,
            settings=Settings(output_dir=str(tmp_path)),
            parser_snapshot=parser_snapshot,
            normalization_snapshot=normalization_snapshot,
        )
    assert captured.value.code == "workflow_evidence_raw_mismatch"
    assert captured.value.details["stages"] == {}
