"""Интеграционные тесты сквозной конвертации на реальных фикстурах.

Берём входные JSON из FIXTURES_DIR, прогоняем полный цикл
(парсинг -> convert_* -> dump_*), сохраняем результат в tmp/_test_results
и проверяем структуру получившегося YAML.
"""

import json
from pathlib import Path
from typing import Any
#import pytest

import yaml

from paths import FIXTURES_DIR
from mpsiem_xp_converter import (
    CorrRulesInput,
    NormRulesInput,
    convert_corr_rules,
    convert_norm_rules,
    dump_corr_rules,
    dump_norm_rules,
)


DATA_DIR = FIXTURES_DIR / "_inputs"
RESULT_DIR = Path("tmp/_test_results")


def _load_json(path: Path) -> Any:
    """Читает JSON-файл и возвращает разобранные данные."""
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


#@pytest.mark.slow
def test_convert_normalization_fixture_to_yml() -> None:
    """Нормализация: фикстура -> convert_norm_rules -> YAML (appendix/rules).

    Проверяем, что число результатов совпадает с числом входных правил,
    файл не пустой, а структура YAML — ровно {"appendix", "rules"}.
    """
    # 1. Читаем входную фикстуру и парсим её в модель входа
    input_data = NormRulesInput.parse_obj(_load_json(DATA_DIR / "input_normalization.json"))

    # 2. Конвертируем правила нормализации
    converted_data = convert_norm_rules(input_data)

    # 3. Сохраняем результат в YAML (создаём каталог при необходимости)
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    result_path = RESULT_DIR / "normalization_rules.yml"
    dump_norm_rules(converted_data, result_path)

    # 4. Проверки: 1 результат на каждое входное правило, файл не пустой
    assert len(converted_data.results) == len(input_data.rules)
    assert result_path.stat().st_size > 0

    # 5. Проверяем структуру итогового YAML
    with result_path.open(encoding="utf-8") as stream:
        document = yaml.safe_load(stream)
    assert set(document) == {"appendix", "rules"}
    assert isinstance(document["rules"], list)


#@pytest.mark.slow
def test_convert_correlation_fixtures_to_yml() -> None:
    """Корреляция: фикстура -> convert_corr_rules -> YAML (tables/body).

    В отличие от нормализации допускаем, что результатов может быть
    больше, чем входных правил (корреляция порождает доп. сущности),
    а число таблиц должно совпадать с входным.
    """
    # 1. Читаем входную фикстуру и парсим её в модель входа
    input_data = CorrRulesInput.parse_obj(_load_json(DATA_DIR / "input_correlation.json"))

    # 2. Конвертируем правила корреляции
    converted_data = convert_corr_rules(input_data)

    # 3. Сохраняем результат в YAML
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    result_path = RESULT_DIR / "correlation_rules.yml"
    dump_corr_rules(converted_data, result_path)

    # 4. Проверки: результатов >= числа правил, таблиц — ровно столько же
    assert len(converted_data.results) >= len(input_data.rules)
    assert len(converted_data.tables) == len(input_data.tables)
    assert result_path.stat().st_size > 0

    # 5. Проверяем структуру итогового YAML
    with result_path.open(encoding="utf-8") as stream:
        document = yaml.safe_load(stream)
    assert set(document) == {"tables", "body"}
    assert isinstance(document["tables"], dict)
    assert isinstance(document["body"], str)
