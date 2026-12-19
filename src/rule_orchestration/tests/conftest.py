import pytest

from rule_orchestration.domain.models.bundle import RuleBundle
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.services.rubackup import synthetic_rubackup_603_bundle, synthetic_rubackup_603_spec


@pytest.fixture
def spec() -> SemanticRuleSpec:
    return synthetic_rubackup_603_spec()


@pytest.fixture
def bundle() -> RuleBundle:
    return synthetic_rubackup_603_bundle()
