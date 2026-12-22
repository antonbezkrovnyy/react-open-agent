import os
import pytest

from mpsiem_xp_converter.converter import (
    _RE_EVENT_FILTER,
    _RE_EVENT_NAME,
    _get_correlation_formula_blocks,
)
from paths import FIXTURES_DIR


FIXTURE_DIR = FIXTURES_DIR / "correlation_rules"


@pytest.fixture(params=[name for name in os.listdir(FIXTURE_DIR) if name.endswith(".txt")])
def mpsiem_corr_rule(request):
    yield FIXTURE_DIR / request.param


def test_parse_correlation_rule(mpsiem_corr_rule):
    with open(mpsiem_corr_rule, 'r') as f:
        corr_rule_txt = f.read()

        mpsiem_conditions = [
            block[0]
            for block in _get_correlation_formula_blocks(corr_rule_txt, _RE_EVENT_FILTER)
        ]
        assert len(mpsiem_conditions) > 0

        mpsiem_events = _RE_EVENT_NAME.findall(corr_rule_txt)
        assert len(mpsiem_events) > 0
