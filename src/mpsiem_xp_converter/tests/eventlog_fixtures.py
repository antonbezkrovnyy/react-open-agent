"""Сборка входа нормализации из каталогов формул MP SIEM.

Каталог формулы содержит formula.xp и metainfo.yaml (как в базе знаний MP SIEM).
id правила — поле ObjectId из metainfo.yaml, name — путь каталога относительно корня
набора, например Microsoft/Windows/eventlog/Common/Security/4688_A_new_process_has_been_created.
"""

from pathlib import Path
from typing import List

import yaml

from mpsiem_xp_converter import NormRuleInput, NormRulesInput
from paths import FIXTURES_DIR

EVENTLOG_FIXTURES_DIR = FIXTURES_DIR / "eventlog"


def load_formula_dirs(root: Path) -> List[NormRuleInput]:
    rules = []
    for formula_path in sorted(root.rglob("formula.xp")):
        formula_dir = formula_path.parent
        metainfo = yaml.safe_load((formula_dir / "metainfo.yaml").read_text(encoding="utf-8-sig"))
        rules.append(NormRuleInput(
            id=metainfo["ObjectId"],
            name=formula_dir.relative_to(root).as_posix(),
            formula=formula_path.read_text(encoding="utf-8-sig"),
        ))
    return rules


def load_eventlog_fixtures(*names: str) -> NormRulesInput:
    """Вход из фикстур tests/fixtures/eventlog; names — последние сегменты путей каталогов (все, если пусто)."""
    rules = load_formula_dirs(EVENTLOG_FIXTURES_DIR)
    if names:
        by_dir = {rule.name.split("/")[-1]: rule for rule in rules}
        rules = [by_dir[name] for name in names]
    return NormRulesInput(rules=rules)
