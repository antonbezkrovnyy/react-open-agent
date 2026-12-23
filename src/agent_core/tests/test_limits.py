import time

import pytest

from agent_core.limits import check_agent_limits, limits_stop, positive_limit


LIMITS = {"max_model_calls": 2, "max_tool_calls": 3, "deadline_seconds": 10}


def test_shared_limit_codes():
    with pytest.raises(RuntimeError, match="agent_model_call_limit"):
        check_agent_limits({"model_calls": 3}, 0, time.monotonic(), LIMITS)
    with pytest.raises(RuntimeError, match="agent_tool_call_limit"):
        check_agent_limits({"model_calls": 0}, 4, time.monotonic(), LIMITS)
    with pytest.raises(RuntimeError, match="agent_deadline_exceeded"):
        check_agent_limits({"model_calls": 0}, 0, time.monotonic() - 11, LIMITS)


def test_limits_stop_returns_the_same_public_code():
    assert limits_stop({"model_calls": 0}, 0, time.monotonic(), LIMITS) is None
    assert limits_stop({"model_calls": 3}, 0, time.monotonic(), LIMITS) == "agent_model_call_limit"


def test_positive_limit_uses_injected_reader_and_rejects_invalid_values():
    assert positive_limit("LIMIT", 7, lambda _: None) == 7
    assert positive_limit("LIMIT", 7, lambda _: "9") == 9
    for raw in ("0", "-1", "bad"):
        with pytest.raises(ValueError, match="LIMIT must be a positive integer"):
            positive_limit("LIMIT", 7, lambda _: raw)
