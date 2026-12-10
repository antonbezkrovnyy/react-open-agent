import json
from pathlib import Path

import pytest

from parser_registry.engine import apply_near_miss_evidence, compute_near_miss_evidence, ensure_near_miss_evidence
from parser_registry.tests.characterization_support import characterization_snapshot, runtime_cases, tool_cases


GOLDEN_ROOT = Path(__file__).resolve().parent / "fixtures" / "characterization"


def normalized(payload):
    return json.loads(json.dumps(payload, ensure_ascii=False, default=str))


@pytest.mark.parametrize("case", sorted(runtime_cases()))
def test_runtime_matches_characterization_golden(case):
    expected = json.loads((GOLDEN_ROOT / "runtime.json").read_text(encoding="utf-8"))
    assert normalized(runtime_cases()[case]) == expected[case]


@pytest.mark.parametrize("case", sorted(tool_cases()))
def test_tools_match_characterization_golden(case):
    expected = json.loads((GOLDEN_ROOT / "tools.json").read_text(encoding="utf-8"))
    assert normalized(tool_cases()[case]) == expected[case]


def test_near_miss_compute_is_pure_and_apply_matches_compatibility_wrapper():
    snapshot = characterization_snapshot()
    original = snapshot.model_dump(mode="json")
    evidence = compute_near_miss_evidence(snapshot)
    assert snapshot.model_dump(mode="json") == original
    assert apply_near_miss_evidence(snapshot, evidence) == ensure_near_miss_evidence(snapshot)
