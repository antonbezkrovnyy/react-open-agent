import pytest

from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator import *
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.ast import *


def __rule_to_ast(rule, id="test-rule"):
    return parse_correlation_rule_to_ast(rule=rule, is_calculate_const_values=False, id=id)


@pytest.fixture
def nested_rule_groups():
    return RuleGroups.init_full(
        ast_id=AstId(name="A"),
        rule_group_list=[
            RuleGroup(
                value=None,
                rules=[__rule_to_ast("true", "test-rule-5")]  # type: ignore
            ),
            RuleGroup(
                value=AstConst(value="a_val_1"),
                rules=[__rule_to_ast("true", "test-rule-1")]  # type: ignore
            ),
            RuleGroup(
                value=AstConst(value="a_val_2"),
                rules=RuleGroups.init_full(
                    ast_id=AstId(name="B"),
                    rule_group_list=[
                        RuleGroup(
                            value=AstConst(value="b_val_1"),
                            rules=[__rule_to_ast("true", "test-rule-2")]  # type: ignore
                        ),
                        RuleGroup(
                            value=AstConst(value="b_val_2"),
                            rules=[__rule_to_ast("true", "test-rule-3")]  # type: ignore
                        ),
                        RuleGroup(
                            value=None,
                            rules=[__rule_to_ast("true", "test-rule-4")]  # type: ignore
                        )
                    ]
                )
            )
        ]
    )


@pytest.fixture
def expected_ruby_code():
    return """  case event.get('A').to_s.downcase
  when a_val_1
    # True
    if true
      event.tag("not_drop")
      event.set("correlation_rule", "test-rule-1")
      return [event]
    end
  when a_val_2
    case event.get('B').to_s.downcase
    when b_val_1
      # True
      if true
        event.tag("not_drop")
        event.set("correlation_rule", "test-rule-2")
        return [event]
      end
    when b_val_2
      # True
      if true
        event.tag("not_drop")
        event.set("correlation_rule", "test-rule-3")
        return [event]
      end
    end
    # True
    if true
      event.tag("not_drop")
      event.set("correlation_rule", "test-rule-4")
      return [event]
    end
  end
  # True
  if true
    event.tag("not_drop")
    event.set("correlation_rule", "test-rule-5")
    return [event]
  end
"""


def test_nested_rule_groups(nested_rule_groups, expected_ruby_code):
    ruby_code = translate_to_ruby(nested_rule_groups)
    if ruby_code != expected_ruby_code:
        print("PROVIDED:")
        print(ruby_code)
        print("EXPECTED:")
        print(expected_ruby_code)
        pytest.fail("rules different")
