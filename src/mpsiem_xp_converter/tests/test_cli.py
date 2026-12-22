"""Тесты CLI-интерфейса и функций сохранения результатов конвертации.

Файл проверяет два уровня:
1. dump_*_results — формат отчётов о результатах (только ключ "results",
   YAML/JSON в зависимости от суффикса файла);
2. cli.main — разбор аргументов команды `dump`, коды возврата и логирование.
"""

import json
import logging
from pathlib import Path

from mpsiem_xp_converter import (
    ConversionStatus,
    CorrRuleOutput,
    CorrRulesOutput,
    NormRuleOutput,
    NormRulesOutput,
    dump_corr_results,
    dump_norm_results,
)
from mpsiem_xp_converter.cli import _log_rule_counts, main


def test_dump_results_yaml_contains_only_results(tmp_path: Path) -> None:
    """В YAML-дампе результатов есть только ключ "results".

    Проверяем, что дамп отчёта не подмешивает данные самих правил
    (appendix для нормализации, rule_groups/tables для корреляции),
    а статус и текст ошибки попадают в вывод.
    """
    # --- Нормализация: успешное правило ---
    norm_path = tmp_path / "norm_results.yml"
    dump_norm_results(
        NormRulesOutput(
            results=[
                NormRuleOutput(
                    id="1",
                    name="rule",
                    status=ConversionStatus.SUCCESS,
                )
            ]
        ),
        norm_path,
    )
    text = norm_path.read_text(encoding="utf-8")
    assert "results:" in text
    assert "appendix" not in text  # отчёт не должен содержать данные правил
    assert "success" in text

    # --- Корреляция: правило с ошибкой конвертации ---
    corr_path = tmp_path / "corr_results.yml"
    dump_corr_results(
        CorrRulesOutput(
            results=[
                CorrRuleOutput(
                    id="1",
                    name="rule",
                    status=ConversionStatus.FAILURE,
                    error_message="no filter",
                )
            ]
        ),
        corr_path,
    )
    corr_text = corr_path.read_text(encoding="utf-8")
    assert "results:" in corr_text
    assert "rule_groups" not in corr_text  # нет данных групп правил
    assert "tables" not in corr_text  # нет списка таблиц


def test_dump_results_json_is_default_for_non_yaml_suffix(tmp_path: Path) -> None:
    """Для суффикса, отличного от YAML, результат пишется в JSON.

    Проверяем ".json" и произвольный ".txt": оба должны давать
    JSON-документ ровно с одним ключом "results".
    """
    # --- Явный суффикс .json ---
    json_path = tmp_path / "norm_results.json"
    dump_norm_results(
        NormRulesOutput(
            results=[
                NormRuleOutput(
                    id="1",
                    name="rule",
                    status=ConversionStatus.SUCCESS,
                )
            ]
        ),
        json_path,
    )
    document = json.loads(json_path.read_text(encoding="utf-8"))
    assert list(document) == ["results"]  # единственный ключ — results
    assert document["results"][0]["status"] == "success"  # enum как строка

    # --- Произвольный суффикс .txt (не YAML) — всё равно JSON ---
    other_path = tmp_path / "norm_results.txt"
    dump_norm_results(
        NormRulesOutput(
            results=[
                NormRuleOutput(
                    id="1",
                    name="rule",
                    status=ConversionStatus.SUCCESS,
                )
            ]
        ),
        other_path,
    )
    document = json.loads(other_path.read_text(encoding="utf-8"))
    assert list(document) == ["results"]


def test_cli_uses_type_flag_and_optional_results(tmp_path: Path) -> None:
    """CLI-команда `dump` принимает --type и опциональный --results.

    Входной JSON пустой (нет правил), поэтому выходной файл создаётся,
    код возврата — 0, а файл результатов содержит только ключ "results".
    """
    # Готовим входной файл с пустым списком правил
    input_path = tmp_path / "input.json"
    input_path.write_text('{"rules": []}', encoding="utf-8")
    output_path = tmp_path / "out.yml"
    results_path = tmp_path / "results.json"

    # Успешный запуск должен вернуть 0
    assert main(
        [
            "dump",
            "--type",
            "normalization",
            "--input",
            str(input_path),
            "--output",
            str(output_path),
            "--results",
            str(results_path),
        ]
    ) == 0
    assert output_path.exists()  # основной файл с правилами создан
    assert results_path.exists()  # отчёт о результатах создан
    document = json.loads(results_path.read_text(encoding="utf-8"))
    assert list(document) == ["results"]


def test_cli_logs_paths_and_rule_counts(tmp_path: Path, caplog) -> None:
    """CLI логирует тип конвертации, пути к файлам и статистику по правилам.

    Перехватываем логи на уровне INFO и проверяем наличие всех ключевых
    сообщений, включая строку со счётчиками конвертированных правил.
    """
    input_path = tmp_path / "input.json"
    input_path.write_text('{"rules": []}', encoding="utf-8")
    output_path = tmp_path / "out.yml"
    results_path = tmp_path / "results.json"

    # Перехватываем логи именно логгера CLI
    with caplog.at_level(logging.INFO, logger="mpsiem_xp_converter.cli"):
        assert main(
            [
                "dump",
                "--type",
                "normalization",
                "--input",
                str(input_path),
                "--output",
                str(output_path),
                "--results",
                str(results_path),
            ]
        ) == 0

    messages = caplog.messages
    assert "Conversion type: normalization" in messages
    assert f"Input file: {input_path}" in messages
    assert f"Output file: {output_path}" in messages
    assert f"Results file: {results_path}" in messages
    # Пустой вход => 0 правил всего/успешно/с ошибкой
    assert "Converted Rules: 0 provided, 0 converted successfully, 0 failed" in messages


def test_cli_omits_results_file_log_when_not_set(tmp_path: Path, caplog) -> None:
    """Без флага --results лог "Results file:" не выводится.

    Запускаем корреляционную конвертацию без файла результатов и
    убеждаемся, что соответствующее сообщение отсутствует в логах.
    """
    input_path = tmp_path / "input.json"
    input_path.write_text('{"rules": []}', encoding="utf-8")
    output_path = tmp_path / "out.yml"

    with caplog.at_level(logging.INFO, logger="mpsiem_xp_converter.cli"):
        assert main(
            [
                "dump",
                "--type",
                "correlation",
                "--input",
                str(input_path),
                "--output",
                str(output_path),
            ]
        ) == 0

    messages = caplog.messages
    assert "Conversion type: correlation" in messages
    assert not any(message.startswith("Results file:") for message in messages)


def test_log_rule_counts_success_and_failure(caplog) -> None:
    """Хелпер _log_rule_counts корректно считает успехи и провалы.

    Передаём два правила (одно успешное, одно с ошибкой) и проверяем
    итоговую строку статистики: 2 предоставлено, 1 успешно, 1 провал.
    """
    with caplog.at_level(logging.INFO, logger="mpsiem_xp_converter.cli"):
        _log_rule_counts(
            [
                NormRuleOutput(id="1", name="ok", status=ConversionStatus.SUCCESS),
                NormRuleOutput(
                    id="2",
                    name="bad",
                    status=ConversionStatus.FAILURE,
                    error_message="failed",
                ),
            ]
        )

    assert "Converted Rules: 2 provided, 1 converted successfully, 1 failed" in caplog.messages
