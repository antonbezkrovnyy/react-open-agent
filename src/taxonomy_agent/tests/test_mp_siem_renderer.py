from pathlib import Path

import pytest

from taxonomy_agent.engine.mp_siem import render_mp_rule

from mp_siem_fixtures import rubackup_rule


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_28_0]


FIXTURE = Path(__file__).parent / "fixtures" / "rubackup_603_mp.rule"


def canonical_rubackup_text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def test_rubackup_whole_rule_golden_is_exact_and_deterministic():
    rule = rubackup_rule()
    expected = canonical_rubackup_text()
    assert render_mp_rule(rule) == expected
    assert render_mp_rule(rule) == render_mp_rule(rule)


def test_renderer_preserves_literal_pipes_spacing_order_and_empty_csv_escape():
    rendered = render_mp_rule(rubackup_rule())
    assert " RuBackup: CEF:{NUMBER}|RuBackup|RuBackup|" in rendered
    assert '{$version=UNTIL("|")}{msgid="603"}' in rendered
    assert '{$kv=KEYVALUE(" ", "=", "")}' in rendered
    assert 'src.ip = csv($kv["src"], "/", "")[0]' in rendered
    assert rendered.index('subject = "account"') < rendered.index('action = "remove"')
    assert rendered.index('time = $kv["eventTime"]') < rendered.index('importance = "info"')
    assert '\nmsgid = "603"' not in rendered
    assert rendered.endswith("\n") and not rendered.endswith("\n\n")
