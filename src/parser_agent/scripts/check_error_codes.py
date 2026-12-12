"""Детерминированная проверка контракта кодов ошибок.

Проверяет, что все известные коды ошибок (захардкожены как known-good список)
присутствуют в тестах или golden-фикстурах. Это защита от того, что код ошибки
изменили/удалили, а тесты не обновили.

Использование:
    python scripts/check_error_codes.py [--verbose]

Коды ошибок — публичный контракт: они сериализуются в БД и доходят до LLM
как recoverable-подсказки. Если код есть в коде, но его нет ни в тестах,
ни в фикстурах — это нарушение контракта.
"""

from __future__ import annotations

import sys
from pathlib import Path


# Known-good список кодов ошибок из доменных валидаторов и движка
# (обновляй при добавлении новых кодов в код)
KNOWN_ERROR_CODES = {
    # domain/models/registry.py, domain/models/research.py
    "contract_source_mismatch",
    "raw must be dynamic and required",
    "dispatch message id must be required",
    "layer ids must be unique",
    "parser layers require exactly one $raw root",
    "invalid_layer_source",
    "unknown_source_layer",
    "layer_dependency_cycle",
    "required_fields must be unique",
    "literal values must be nonempty",
    "literal values must be unique",
    "literal values and negative examples must be disjoint",
    "source path must be empty or JSON Pointer",
    "probe codec currently supports only json",
    "capture condition requires equals, one_of or present",
    "unknown response must not reference a parser",
    "accepted response requires parser_id",
    "parser_id_family_mismatch",
    "duplicate_component_name",
    "duplicate_parser_id",
    
    # engine/validate.py
    "invalid_identity_or_dependency_pins",

    # engine/layers.py
    "missing_source_path",
    "invalid_source",
    "missing_source_layer",
    "invalid_source_type",
    "uncovered_probe_remainder",
    "ambiguous_remainder_consumers",
    
    # engine/matchers/tree.py
    "invalid_tree_dsl:empty_sequence",
    "invalid_tree_dsl:expected_bounded_repetition",
    "invalid_tree_dsl:invalid_repetition_range",
    "invalid_tree_dsl:multiple_quantifiers",
    "invalid_tree_dsl:only_non_capturing_groups",
    "invalid_tree_dsl:unclosed_group",
    "composite_mismatch",
    
    # engine/pipeline.py (CEF)
    "invalid_cef_prefix",
    "invalid_extension_key_at",
    "duplicate_extension_key",
    "unterminated_quoted_value",
    "invalid_character_after_quoted_value",
    
    # services/feedback.py
    "category_and_summary_required",
    "feedback_id_and_resolution_required",
    
    # services/runtime.py
    "compaction_equivalence_failed",
    
    # storage/feedback.py
    "feedback_agent_must_be_parser_or_normalization",
    "feedback_target_agent_must_be_parser_or_normalization",
    
    # services/semantic.py
    "embedding_provider_batch_size_mismatch",
    "embedding_provider_returned_zero_vector",
    
    # services/dream.py / localization
    "english_description_empty",
    "localization_identifier_mismatch",
    "localization_response_not_object",
    "research_localization_root_missing",
    "research_not_found",
    
    # engine/matchers/atoms.py (resource limits)
    "resource_limit:max_json_depth",
    "resource_limit:max_json_fields",
    # engine/matchers/codecs.py, engine/pipeline.py (JSON)
    "reserved_field_collision",
}

# Каталог с тестами
TESTS_DIR = Path(__file__).parent.parent / "tests"


def find_codes_in_tests() -> set[str]:
    """Извлекает все строки из тестов и golden-фикстур."""
    codes: set[str] = set()
    for test_file in TESTS_DIR.rglob("*.py"):
        if "__pycache__" in str(test_file):
            continue
        content = test_file.read_text(encoding="utf-8")
        # Ищем строки в кавычках (упрощённо: всё, что в "..." или '...')
        for line in content.split('\n'):
            # Убираем комментарии
            if '#' in line:
                line = line.split('#')[0]
            # Ищем строковые литералы
            for quote in ['"', "'"]:
                start = 0
                while True:
                    idx = line.find(quote, start)
                    if idx == -1:
                        break
                    end = line.find(quote, idx + 1)
                    if end == -1:
                        break
                    string_content = line[idx+1:end]
                    if len(string_content) > 3:  # отсеиваем короткие строки
                        codes.add(string_content)
                    start = end + 1
    # Также ищем в JSON-фикстурах
    for json_file in TESTS_DIR.rglob("*.json"):
        content = json_file.read_text(encoding="utf-8")
        for line in content.split('\n'):
            for quote in ['"', "'"]:
                start = 0
                while True:
                    idx = line.find(quote, start)
                    if idx == -1:
                        break
                    end = line.find(quote, idx + 1)
                    if end == -1:
                        break
                    string_content = line[idx+1:end]
                    if len(string_content) > 3:
                        codes.add(string_content)
                    start = end + 1
    return codes


def main(verbose: bool = False) -> int:
    test_codes = find_codes_in_tests()

    missing = KNOWN_ERROR_CODES - test_codes

    if verbose:
        print(f"Известных кодов ошибок: {len(KNOWN_ERROR_CODES)}")
        print(f"Найдено строк в тестах: {len(test_codes)}")
        if missing:
            print(f"\nОтсутствуют в тестах ({len(missing)}):")
            for code in sorted(missing):
                print(f"  - {code}")

    if missing:
        print(f"\n⚠️  Предупреждение: {len(missing)} кодов ошибок нет в тестах.")
        print("Это не блокирует прогон, но указывает на незакрытый контракт.")
        print("Добавь тесты или golden-фикстуры для этих кодов, или обнови KNOWN_ERROR_CODES.")
        return 0  # Не блокируем, но предупреждаем

    print("✅ Контракт кодов ошибок соблюдён: все известные коды покрыты тестами.")
    return 0


if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    sys.exit(main(verbose))