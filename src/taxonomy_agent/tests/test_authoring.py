from types import SimpleNamespace

import pytest

from taxonomy_agent.services import authoring
from test_factory import make_record, origin_fields


@pytest.mark.native
def test_mp_authoring_binds_runtime_and_preserves_default_budget(monkeypatch):
    captured = {}

    def run(runtime, parser_id, raw, task, **kwargs):
        captured.update({
            "runtime": runtime,
            "parser_id": parser_id,
            "raw": raw,
            "task": task,
            **kwargs,
        })
        return {"ok": True}

    monkeypatch.setattr(authoring, "run_suggest", run)
    runtime = object()
    agent_factory = object()
    model_factory = object()
    result = authoring.AuthoringMpTaxonomy(runtime).research(
        "custom.event",
        "raw",
        agent_factory=agent_factory,
        model_factory=model_factory,
    )

    assert result == {"ok": True}
    assert captured["runtime"] is runtime
    assert captured["parser_id"] == "custom.event"
    assert captured["raw"] == "raw"
    assert captured["recursion_limit"] == authoring.TAXONOMY_AGENT_RECURSION_LIMIT
    assert captured["agent_factory"] is agent_factory
    assert captured["model_factory"] is model_factory
    assert captured["target_mode"] == "native"


@pytest.mark.native
def test_native_authoring_separates_internal_run_and_external_runtime_ids(monkeypatch):
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    factory = SimpleNamespace(
        build_input=lambda *args, **kwargs: record,
        load_active=lambda: None,
    )
    controller = authoring.AuthoringNativeTaxonomy(factory)
    captured = {}

    class Cases:
        def start_case(self, record, base):
            return {"case_id": "case-native"}

        def attach_research(self, case_id, research_id):
            captured["attachment"] = (case_id, research_id)

    controller._cases = Cases()
    def start_research(**kwargs):
        captured["research_input"] = kwargs
        return {"research_id": 17}

    monkeypatch.setattr(authoring, "start_research", start_research)

    def run_loop(factory, cases, session, **kwargs):
        captured["session_run_id"] = session.run_id
        captured["runtime_run_id"] = kwargs["runtime_run_id"]
        return {"ok": False, "error": "research_blocked"}

    monkeypatch.setattr(authoring, "run_factory_loop", run_loop)
    monkeypatch.setattr(authoring, "finish_research", lambda research_id, result: {"status": "failed"})
    runtime_run_id = "a" * 32

    result = controller.research_normalized(
        {},
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        received_timestamp=record.received_timestamp,
        raw_reference=record.raw_reference,
        parser_release=record.observation.parser.parser_release,
        normalization_release=record.observation.parser.normalization_release,
        runtime_run_id=runtime_run_id,
    )

    internal_run_id = captured["session_run_id"]
    assert internal_run_id != runtime_run_id
    assert len(internal_run_id) == 32
    assert captured["research_input"]["run_id"] == internal_run_id
    assert captured["runtime_run_id"] == runtime_run_id
    assert result["run_id"] == internal_run_id
    assert captured["attachment"] == ("case-native", 17)