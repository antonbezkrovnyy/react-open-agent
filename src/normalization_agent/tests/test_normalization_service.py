import json

import pytest
from sqlalchemy import inspect

from normalization_agent.storage.db import engine, ensure_schema
from normalization_agent.storage.research import get_research
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.services.authoring import AuthoringNormalization
from normalization_agent.services.runtime import RuntimeNormalization
from normalization_agent.services.workbench import normalization_work, publish_work, save_work
from tests.test_normalization import RAW, runtime_snapshot


def test_base_runtime_case_service_is_not_bound():
    from normalization_agent.services.runtime_base import NormalizationRuntimeBase

    runtime = NormalizationRuntimeBase()
    with pytest.raises(NotImplementedError, match="normalization_case_service_not_bound"):
        runtime.get_case("case-1")


@pytest.mark.native
def test_removed_profiles_drop_profile_before_publish(postgres_registry):
    from normalization_agent.services.runtime import RuntimeNormalization

    parser_snapshot, normalized = runtime_snapshot()
    service = RuntimeNormalization(parser_snapshot, NormalizationSnapshot())
    assert service.snapshot.normalization_profiles == []
    work = normalization_work(normalized, normalized.normalization_profiles[0].parser_id)
    work["removed_profiles"] = [normalized.normalization_profiles[0].parser_id]
    saved = save_work(parser_snapshot, normalized, work)
    assert saved["ok"] is True
    published = publish_work(parser_snapshot, saved["draft_id"])
    assert published["ok"] is True
    reloaded = RuntimeNormalization(parser_snapshot)
    assert reloaded.snapshot.normalization_profiles == []


@pytest.mark.native
@pytest.mark.cross_agent
@pytest.mark.baseline
def test_capture_research_publish_and_reload_through_service(tmp_path, monkeypatch, postgres_registry):
    # `research` заводит observation-case и читает active release парсера
    # (services.cases -> parser_registry), поэтому тесту нужна тестовая БД парсера;
    # Parser and Normalization use the same isolated PostgreSQL fixture in this cross-registry path.
    parser_snapshot, normalized = runtime_snapshot()
    service = RuntimeNormalization(parser_snapshot, NormalizationSnapshot())
    ingested = service.ingest("test.auth", RAW, expected=normalized.normalization_profiles[0].evidence[0].expected)
    assert ingested["ok"] is True
    evidence = ingested["evidence"]
    assert evidence["captures"] == {"event": "Accepted", "port": "22", "host": "host1"}
    assert service.ingest("test.auth", RAW, expected=evidence["expected"])["deduplicated"] is True

    def researcher(task, raw, parser_id, work, parser_snapshot, normalization_snapshot, context, allow_save, allow_publish, case_id=None):
        candidate = normalization_work(normalized, parser_id)
        saved = save_work(parser_snapshot, normalization_snapshot, candidate)
        published = publish_work(parser_snapshot, saved["draft_id"])
        return {
            "ok": published["ok"],
            "text": "Verified deterministic research fixture",
            "work": candidate,
            "draft": saved,
            "publish": published,
            "validation": {"ok": True, "issues": []},
            "model_metrics": {"model_calls": 1, "input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        }

    researched = AuthoringNormalization(service).research(
        evidence["evidence_id"],
        "Build a typed normalization profile",
        save=True,
        publish=True,
        researcher=researcher,
    )
    assert researched["ok"] is True
    assert researched["publish"]["version"] == 1
    stored = get_research(researched["research_id"])
    assert stored["status"] == "completed"
    assert stored["evidence_id"] == evidence["evidence_id"]
    assert stored["draft_id"] == researched["draft"]["draft_id"]
    assert stored["release"] == 1
    assert stored["response"]["model_metrics"]["total_tokens"] == 15

    reloaded = RuntimeNormalization(parser_snapshot)
    result = reloaded.normalize_evidence(evidence["evidence_id"])
    assert result["ok"] is True
    assert result["normalized"] == evidence["expected"]
    assert reloaded.research_detail(researched["research_id"])["response"]["text"] == "Verified deterministic research fixture"
    assert reloaded.status()["evidence"] == 1
    assert reloaded.status()["research"] == 1


def test_failed_research_is_persistent_and_does_not_publish(postgres_registry):
    parser_snapshot, _ = runtime_snapshot()
    service = RuntimeNormalization(parser_snapshot, NormalizationSnapshot())
    evidence = service.ingest("test.auth", RAW)["evidence"]

    def researcher(*args, **kwargs):
        raise RuntimeError("research stopped")

    result = AuthoringNormalization(service).research(evidence["evidence_id"], "Fail safely", researcher=researcher)
    assert result["ok"] is False
    stored = get_research(result["research_id"])
    assert stored["status"] == "failed"
    assert stored["error"] == "RuntimeError: research stopped"
    assert service.status()["release"] == 0


def test_research_wires_observation_case(postgres_registry):
    from normalization_agent.services import cases as case_service

    parser_snapshot, _ = runtime_snapshot()
    service = RuntimeNormalization(parser_snapshot, NormalizationSnapshot())
    evidence = service.ingest("test.auth", RAW)["evidence"]

    def researcher(*args, case_id, **kwargs):
        # имитируем живой цикл: модель вела форму, submit собрал итог кодом
        filled = case_service.fill_form(case_id, reason="blocked: profile missing")
        done = case_service.mark_submitted(case_id, case_service.build_result(filled["case"]))
        return {"ok": True, "text": "case wired", "case": done["case"],
                "validation": {"ok": True, "issues": []}}

    researched = AuthoringNormalization(service).research(evidence["evidence_id"], "Observe the row", researcher=researcher)
    assert researched["ok"] is True
    assert researched["case_id"]
    case = service.get_case(researched["case_id"])
    assert case["status"] == "submitted"
    assert case["research_id"] == researched["research_id"]
    assert case["form"]["submitted_result"]["verdict"] == "blocked"
    assert service.research_detail(researched["research_id"])["status"] == "completed"


def test_independent_schema_uses_its_own_alembic_version():
    ensure_schema()
    tables = set(inspect(engine()).get_table_names())
    assert "normalization_alembic_version" in tables
    assert "alembic_version" not in tables
    assert "normalization_research" in tables
    assert "parser_releases" not in tables


def test_cli_evidence_normalize_and_json_contract(postgres_registry, capsys, monkeypatch):
    from normalization_agent.entrypoints.cli import main

    parser_snapshot, normalized = runtime_snapshot()
    monkeypatch.setattr(postgres_registry, "load_active", lambda: parser_snapshot)
    from normalization_agent.storage.drafts import save_draft
    from normalization_agent.services.publication import publish_draft
    saved = save_draft(normalized, parser_release=parser_snapshot.version)
    assert publish_draft(saved["draft_id"], parser_snapshot)["ok"] is True

    assert main(["ingest", "--parser-id", "test.auth", "--raw", RAW]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert main(["normalize", "--evidence-id", payload["evidence"]["evidence_id"]]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["normalized"]["outcome"] == "success"


def test_requested_save_without_draft_marks_research_failed(postgres_registry):
    parser_snapshot, _ = runtime_snapshot()
    service = RuntimeNormalization(parser_snapshot, NormalizationSnapshot())
    evidence = service.ingest("test.auth", RAW)["evidence"]

    def researcher(*args, **kwargs):
        return {"ok": True, "validation": {"ok": True}, "model_metrics": {}}

    result = AuthoringNormalization(service).research(evidence["evidence_id"], "Save the result", save=True, researcher=researcher)
    assert result["ok"] is False
    assert result["error"] == "normalization_draft_not_created"
    assert get_research(result["research_id"])["status"] == "failed"


def test_authoring_save_and_publish_gate_errors(postgres_registry):
    parser_snapshot, _ = runtime_snapshot()
    service = RuntimeNormalization(parser_snapshot, NormalizationSnapshot())
    evidence = service.ingest("test.auth", RAW)["evidence"]

    missing_save = AuthoringNormalization(service).research(
        evidence["evidence_id"],
        "Publish without save",
        save=False,
        publish=True,
        researcher=lambda *args, **kwargs: pytest.fail("publish_requires_save must stop before research"),
    )
    assert missing_save["error"] == "publish_requires_save"

    def no_publication(*args, **kwargs):
        return {
            "ok": True,
            "draft": {"ok": True, "draft_id": "draft-1"},
            "validation": {"ok": True},
        }

    missing_release = AuthoringNormalization(service).research(
        evidence["evidence_id"],
        "Save without publication",
        save=True,
        publish=True,
        researcher=no_publication,
    )
    assert missing_release["error"] == "normalization_release_not_published"


def test_cli_guard_error_emitters(postgres_registry, monkeypatch, capsys):
    import argparse
    from normalization_agent.entrypoints import cli

    with pytest.raises(argparse.ArgumentTypeError) as invalid_json:
        cli._json_object("[]")
    assert str(invalid_json.value) == "expected a JSON object"

    parser_snapshot, snapshot = runtime_snapshot()
    service = RuntimeNormalization(parser_snapshot, snapshot)
    monkeypatch.setattr(cli, "runtime_class_for_mode", lambda *a, **k: lambda: service)
    assert cli.main(["normalize"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "use_evidence_id_or_parser_id_with_raw"
    assert cli.main(["normalize", "--parser-id", "test.auth"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "parser_id_and_raw_required"
    assert cli.main(["dream-show", "missing-run"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "normalization_dream_run_not_found"
    assert cli.main(["dream-artifact", "missing-run", "analysis"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "normalization_dream_artifact_not_found"

    monkeypatch.setattr(
        "normalization_agent.agent.batch.run_normalization_batch",
        lambda *args, **kwargs: {"ok": True, "draft": None},
    )
    unpublished = cli.run_batch(service, family="", save=True, publish=True, limit=None)
    assert unpublished["ok"] is False
    assert unpublished["error"] == "batch_release_not_published"


def test_coverage_reports_every_profile_fields_and_unused_captures(postgres_registry):
    parser_snapshot, snapshot = runtime_snapshot()
    service = RuntimeNormalization(parser_snapshot, snapshot)
    report = service.coverage()
    assert report["ok"] is True
    assert report["profiles"] == 1
    assert report["covered_profiles"] == 1
    assert report["required_profiles"] == 1
    assert report["queue"] == []
    item = report["items"][0]
    assert item["normalized_count"] == 5
    assert item["mapped_count"] == 5
    assert item["unevidenced_fields"] == []
    assert item["normalized_fields"] == ["auth_method", "event", "outcome", "parser_id", "source_port"]
    assert item["unused_captures"] == ["host"]
