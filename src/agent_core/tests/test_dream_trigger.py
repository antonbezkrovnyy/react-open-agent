"""Триггер сна: зрелость по времени, по объёму входа и отказ «не созрел»."""
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from agent_core.dream_trigger import DreamTrigger

NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)


def make_trigger(**overrides) -> DreamTrigger:
    return DreamTrigger.model_validate({"max_age_seconds": 3600, "min_new_inputs": 50, **overrides})


def test_never_run_is_due():
    verdict = make_trigger().due(last_run_at=None, inputs_since_last_run=0, now=NOW)
    assert verdict == {"due": True, "reason": "never_run", "age_seconds": None, "inputs_since_last_run": 0}


def test_age_trigger():
    verdict = make_trigger().due(last_run_at=NOW - timedelta(hours=1, minutes=1), inputs_since_last_run=0, now=NOW)
    assert verdict["due"] is True and verdict["reason"] == "age"


def test_volume_trigger_beats_unripe_age():
    verdict = make_trigger().due(last_run_at=NOW - timedelta(minutes=5), inputs_since_last_run=49 + 1, now=NOW)
    assert verdict["due"] is True and verdict["reason"] == "volume"


def test_not_due_reports_state():
    verdict = make_trigger().due(last_run_at=NOW - timedelta(minutes=5), inputs_since_last_run=10, now=NOW)
    assert verdict == {"due": False, "reason": "", "age_seconds": 300, "inputs_since_last_run": 10}


def test_naive_clock_rejected():
    with pytest.raises(ValueError, match="dream_trigger_clock_must_be_aware"):
        make_trigger().due(last_run_at=None, inputs_since_last_run=0, now=datetime(2026, 12, 12, 12, 0, 0))


def test_zero_threshold_rejected():
    with pytest.raises(ValidationError, match="dream_trigger_config_positive"):
        make_trigger(min_new_inputs=0)
