import json
from pathlib import Path

import pytest

from tests.characterization_support import runtime_cases, tool_cases


GOLDEN_ROOT = Path("fixtures/characterization")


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
