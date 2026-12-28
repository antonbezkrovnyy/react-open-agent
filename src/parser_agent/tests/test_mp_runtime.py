from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from parser_agent.services.mp import runtime as mp_runtime


pytestmark = pytest.mark.mp

RAW = "<14>Dec 25 12:34:56 host sshd: exact raw"
FORMULA = "  TEXT = 'exact raw'\n"


def candidate(number: int, formula: str | None = None) -> dict:
    return {
        "case_id": f"case-{number}",
        "parser_id": f"parser.{number}",
        "family": f"family-{number}",
        "profile": "mp_siem_28.0",
        "formula": FORMULA if formula is None else formula,
        "formula_sha256": f"sha-{number}",
    }


def bind(
    monkeypatch: pytest.MonkeyPatch,
    candidates: list[dict],
    sdk: Mock,
) -> tuple[object, Mock]:
    config = SimpleNamespace(max_cases=100)
    validated_candidates = Mock(return_value=candidates)
    monkeypatch.setattr(mp_runtime.mp_cases, "validated_candidates", validated_candidates, raising=False)
    monkeypatch.setattr("mp_siem_sdk.config_from_env", lambda: config)
    monkeypatch.setattr("mp_siem_sdk.get_mp_siem_sdk", lambda: sdk)
    return config, validated_candidates


def compiled(artifact: object) -> SimpleNamespace:
    return SimpleNamespace(ok=True, artifact=artifact)


def replayed(status: str, event: dict | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        ok=True,
        cases=[SimpleNamespace(
            case_id="current",
            status=status,
            actual_event={"msgid": "106100", "time": "2023-01-01T00:00:00Z"} if event is None else event,
        )],
    )


def assert_exact_replays(sdk: Mock, config: object) -> None:
    assert sdk.replay.call_count > 0
    for replay_call in sdk.replay.call_args_list:
        assert replay_call.args[2] is config
        evidence = replay_call.args[1]
        assert len(evidence) == 1
        assert evidence[0].case_id == "current"
        assert evidence[0].raw == RAW


def test_unique_normalized_candidate_is_covered(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    artifact = object()
    event = {"msgid": "106100", "time": "2023-01-01T00:00:00Z"}
    sdk.compile_formula.return_value = compiled(artifact)
    sdk.replay.return_value = replayed("normalized", event)
    config, validated_candidates = bind(monkeypatch, [candidate(1)], sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result == {
        "ok": True,
        "status": "covered",
        "dispatch_status": "covered",
        "parser_id": "parser.1",
        "family": "family-1",
        "case_id": "case-1",
        "observation": event,
        "formula_sha256": "sha-1",
    }
    validated_candidates.assert_called_once_with()
    sdk.compile_formula.assert_called_once_with(FORMULA, config)
    assert sdk.replay.call_args.args[0] is artifact
    assert_exact_replays(sdk, config)


def test_zero_normalized_candidates_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    formulas = ["TEXT = 'one'", "TEXT = 'two'\n"]
    candidates = [candidate(1, formulas[0]), candidate(2, formulas[1])]
    artifacts = [object(), object()]
    sdk.compile_formula.side_effect = [compiled(artifact) for artifact in artifacts]
    sdk.replay.side_effect = [replayed("rejected"), replayed("rejected")]
    config, _ = bind(monkeypatch, candidates, sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result == {
        "ok": False,
        "status": "unknown",
        "dispatch_status": "unknown",
        "error": "no_parser_matched",
        "parser_id": None,
        "candidates": 2,
    }
    assert sdk.compile_formula.call_args_list == [call(formulas[0], config), call(formulas[1], config)]
    assert [item.args[0] for item in sdk.replay.call_args_list] == artifacts
    assert_exact_replays(sdk, config)


def test_batch_replays_candidates_per_chunk_and_derives_each_raw_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    older = candidate(1)
    newer = candidate(2, "TEXT = 'two'")
    older.update({"parser_id": "parser.one", "created_at": "2026-01-01T00:00:00Z"})
    newer.update({"parser_id": "parser.two", "created_at": "2026-01-02T00:00:00Z"})
    config, _ = bind(monkeypatch, [older, newer], sdk)
    config.max_cases = 2
    artifacts = {FORMULA: object(), "TEXT = 'two'": object()}
    formulas = {artifact: formula for formula, artifact in artifacts.items()}
    sdk.compile_formula.side_effect = lambda formula, _config: compiled(artifacts[formula])
    statuses = {
        FORMULA: {"covered": "normalized", "unknown": "rejected", "ambiguous": "normalized"},
        "TEXT = 'two'": {"covered": "rejected", "unknown": "rejected", "ambiguous": "normalized"},
    }

    def replay(artifact, evidence, _config):
        formula = formulas[artifact]
        return SimpleNamespace(
            ok=True,
            cases=[
                SimpleNamespace(
                    case_id=item.case_id,
                    status=statuses[formula][item.raw],
                    actual_event={"msgid": "106100", "time": "2023-01-01T00:00:00Z"},
                )
                for item in evidence
            ],
        )

    sdk.replay.side_effect = replay
    result = mp_runtime.execute_observations(["covered", "unknown", "ambiguous"])

    assert result[0]["ok"] is True and result[0]["parser_id"] == "parser.one"
    assert result[1]["status"] == "unknown"
    assert result[2]["status"] == "ambiguous"
    assert {item["parser_id"] for item in result[2]["matches"]} == {"parser.one", "parser.two"}
    assert sdk.compile_formula.call_count == 2
    assert sdk.replay.call_count == 4
    assert [len(item.args[1]) for item in sdk.replay.call_args_list] == [2, 1, 2, 1]


def test_multiple_normalized_candidates_are_ambiguous(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    candidates = [candidate(1), candidate(2, "TEXT = 'other'")]
    events = [{"msgid": "106023", "time": "2023-01-01T00:00:00Z"}, {"msgid": "106023", "time": "2023-01-01T00:00:00Z"}]
    sdk.compile_formula.side_effect = [compiled(object()), compiled(object())]
    sdk.replay.side_effect = [replayed("normalized", events[0]), replayed("normalized", events[1])]
    config, _ = bind(monkeypatch, candidates, sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result == {
        "ok": False,
        "status": "ambiguous",
        "dispatch_status": "ambiguous",
        "matches": [
            {
                "parser_id": "parser.1",
                "family": "family-1",
                "case_id": "case-1",
                "observation": events[0],
                "formula_sha256": "sha-1",
            },
            {
                "parser_id": "parser.2",
                "family": "family-2",
                "case_id": "case-2",
                "observation": events[1],
                "formula_sha256": "sha-2",
            },
        ],
    }
    assert sdk.compile_formula.call_count == 2
    assert_exact_replays(sdk, config)


def test_only_latest_revision_of_same_parser_is_replayed(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    older = candidate(1)
    newer = candidate(2, "TEXT = 'newer'")
    older.update({"parser_id": "same.parser", "created_at": "2026-01-01T00:00:00Z"})
    newer.update({"parser_id": "same.parser", "created_at": "2026-01-02T00:00:00Z"})
    sdk.compile_formula.return_value = compiled(object())
    sdk.replay.return_value = replayed("normalized", {"msgid": "106100", "time": "2023-01-01T00:00:00Z"})
    config, _ = bind(monkeypatch, [older, newer], sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result["case_id"] == "case-2"
    assert sdk.compile_formula.call_count == 2
    assert sdk.compile_formula.call_args_list[0].args[0] == "TEXT = 'newer'"
    assert sdk.replay.call_count == 2


def test_rejected_new_revision_falls_back_to_older_normalized_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    older = candidate(1)
    newer = candidate(2, "TEXT = 'newer'")
    older.update({"parser_id": "same.parser", "created_at": "2026-01-01T00:00:00Z"})
    newer.update({"parser_id": "same.parser", "created_at": "2026-01-02T00:00:00Z"})
    sdk.compile_formula.side_effect = [compiled(object()), compiled(object())]
    sdk.replay.side_effect = [replayed("rejected"), replayed("normalized", {"msgid": "106100", "time": "2023-01-01T00:00:00Z"})]
    config, _ = bind(monkeypatch, [older, newer], sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result["case_id"] == "case-1"
    assert result["observation"] == {"msgid": "106100", "time": "2023-01-01T00:00:00Z"}
    assert sdk.compile_formula.call_count == 2
    assert_exact_replays(sdk, config)


def test_exact_formula_revision_skips_other_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    older = candidate(1)
    newer = candidate(2, "TEXT = 'newer'")
    older.update({"created_at": "2026-01-01T00:00:00Z"})
    newer.update({"created_at": "2026-01-02T00:00:00Z"})
    sdk.compile_formula.return_value = compiled(object())
    sdk.replay.return_value = replayed("normalized")
    config, _ = bind(monkeypatch, [older, newer], sdk)

    result = mp_runtime.execute_observation(RAW, formula_sha256="sha-1")

    assert result["case_id"] == "case-1"
    sdk.compile_formula.assert_called_once_with(FORMULA, config)
    sdk.replay.assert_called_once()


def test_explicit_candidate_is_replayed_without_submitted_case(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    sdk.compile_formula.return_value = compiled(object())
    sdk.replay.return_value = replayed("normalized", {"msgid": "106100", "time": "2023-01-01T00:00:00Z"})
    current = candidate(9)
    bind(monkeypatch, [], sdk)

    result = mp_runtime.execute_observation(RAW, candidate=current)

    assert result["case_id"] == "case-9"
    sdk.compile_formula.assert_called_once_with(FORMULA, sdk.compile_formula.call_args.args[1])
    assert_exact_replays(sdk, sdk.compile_formula.call_args.args[1])


def test_batch_case_error_does_not_hide_other_normalized_results(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    sdk.compile_formula.return_value = compiled(object())
    sdk.replay.return_value = SimpleNamespace(
        ok=False,
        cases=[
            SimpleNamespace(case_id="case-0", status="normalized", actual_event={
                "msgid": "106100", "time": "2023-01-01T00:00:00Z",
            }),
            SimpleNamespace(case_id="case-1", status="error", actual_event=None),
        ],
    )
    bind(monkeypatch, [candidate(1)], sdk)

    result = mp_runtime.execute_observations(["good", "bad"])

    assert result[0]["status"] == "covered"
    assert result[1] == {
        "ok": False,
        "status": "error",
        "dispatch_status": "error",
        "error": "mp_sdk_process_failed",
        "case_id": "case-1",
    }


def test_normalized_event_with_taxonomy_fields_is_scope_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    sdk.compile_formula.return_value = compiled(object())
    sdk.replay.return_value = replayed("normalized", {"action": "deny"})
    bind(monkeypatch, [candidate(1)], sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result == {
        "ok": False,
        "status": "error",
        "dispatch_status": "error",
        "error": "mp_parser_scope_violation",
        "case_id": "case-1",
        "fields": ["action"],
    }


def test_compile_failure_returns_rcc_error(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    sdk.compile_formula.return_value = SimpleNamespace(ok=False, artifact=None)
    config, _ = bind(monkeypatch, [candidate(1)], sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result == {
        "ok": False,
        "status": "error",
        "dispatch_status": "error",
        "error": "mp_sdk_rcc_failed",
        "case_id": "case-1",
    }
    sdk.compile_formula.assert_called_once_with(FORMULA, config)
    sdk.replay.assert_not_called()


def test_replay_failure_returns_process_error(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    sdk.compile_formula.return_value = compiled(object())
    sdk.replay.return_value = SimpleNamespace(
        ok=False,
        cases=[SimpleNamespace(case_id="current", status="error", actual_event=None)],
    )
    config, _ = bind(monkeypatch, [candidate(1)], sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result == {
        "ok": False,
        "status": "error",
        "dispatch_status": "error",
        "error": "mp_sdk_process_failed",
        "case_id": "case-1",
    }
    sdk.compile_formula.assert_called_once_with(FORMULA, config)
    assert_exact_replays(sdk, config)


def test_replay_without_case_results_returns_process_error(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = Mock()
    sdk.compile_formula.return_value = compiled(object())
    sdk.replay.return_value = SimpleNamespace(ok=True, cases=[])
    bind(monkeypatch, [candidate(1)], sdk)

    result = mp_runtime.execute_observation(RAW)

    assert result == {
        "ok": False,
        "status": "error",
        "dispatch_status": "error",
        "error": "mp_sdk_process_failed",
        "case_id": "case-1",
    }

