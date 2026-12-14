"""Adoption of agent_core.dream_trigger in normalization dream scheduling."""
from datetime import datetime, timezone

from normalization_agent.services.runtime import NormalizationService, _dream_trigger
from normalization_agent.storage.db import Session, engine
from normalization_agent.storage.models import NormalizationDreamRunRecord
from tests.examples.solaris_normalization import build_solaris_normalization_snapshot, solaris_release


def fake_runner(parser_snapshot, snapshot, *, apply, force_discovery):
    return {
        "application": {
            "ok": True,
            "publication": {"version": snapshot.version},
        },
    }


def fake_runner_that_fails(*args, **kwargs):
    raise AssertionError("runner should not be called")


def test_dream_trigger_runs_when_no_previous_run(postgres_registry):
    parser_snapshot = solaris_release()
    snapshot = build_solaris_normalization_snapshot()
    service = NormalizationService(parser_snapshot=parser_snapshot, snapshot=snapshot)
    result = service.dream(apply=True, runner=fake_runner)
    assert result["application"]["ok"] is True


def test_dream_trigger_skips_when_not_due(postgres_registry, monkeypatch):
    monkeypatch.setenv("NORMALIZATION_DREAM_TRIGGER_MAX_AGE_SECONDS", "3600")
    monkeypatch.setenv("NORMALIZATION_DREAM_TRIGGER_MIN_NEW_INPUTS", "100")

    # Эмулируем недавний успешный сон
    with Session(engine()) as session:
        record = NormalizationDreamRunRecord(
            applied=True,
            base_release=1,
            parser_release=1,
            status="ok",
            report={},
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        session.add(record)
        session.commit()

    parser_snapshot = solaris_release()
    snapshot = build_solaris_normalization_snapshot()
    service = NormalizationService(parser_snapshot=parser_snapshot, snapshot=snapshot)
    result = service.dream(apply=True, runner=fake_runner_that_fails)
    assert result["ok"] is True
    assert result["due"] is False
    assert result["inputs_since_last_run"] == 0
    assert result["trigger"]["max_age_seconds"] == 3600
    assert result["trigger"]["min_new_inputs"] == 100


def test_dream_trigger_force_bypasses_guard(postgres_registry, monkeypatch):
    monkeypatch.setenv("NORMALIZATION_DREAM_TRIGGER_MAX_AGE_SECONDS", "3600")
    monkeypatch.setenv("NORMALIZATION_DREAM_TRIGGER_MIN_NEW_INPUTS", "100")

    with Session(engine()) as session:
        record = NormalizationDreamRunRecord(
            applied=True,
            base_release=1,
            parser_release=1,
            status="ok",
            report={},
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        session.add(record)
        session.commit()

    parser_snapshot = solaris_release()
    snapshot = build_solaris_normalization_snapshot()
    service = NormalizationService(parser_snapshot=parser_snapshot, snapshot=snapshot)
    result = service.dream(apply=True, runner=fake_runner, force=True)
    assert result["application"]["ok"] is True


def test_dream_trigger_config_from_env(postgres_registry, monkeypatch):
    monkeypatch.setenv("NORMALIZATION_DREAM_TRIGGER_MAX_AGE_SECONDS", "120")
    monkeypatch.setenv("NORMALIZATION_DREAM_TRIGGER_MIN_NEW_INPUTS", "5")
    trigger = _dream_trigger()
    assert trigger.max_age_seconds == 120
    assert trigger.min_new_inputs == 5
