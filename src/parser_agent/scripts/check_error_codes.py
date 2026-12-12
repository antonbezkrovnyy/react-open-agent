"""Детерминированная проверка контракта кодов ошибок.

Каталог живёт в домене (`domain/models/errors.py`, ERROR_CATALOG) — скрипт
генерирует KNOWN_ERROR_CODES оттуда, поэтому рассинхрон «код в коде vs код в
каталоге» закрыт по построению. Проверки:

1. каждый llm-код (доходит до модели) обязан иметь recovery — блокирует прогон;
2. каждый код каталога обязан буквально встречаться в тестах/golden-фикстурах —
   предупреждение (не блокирует, но указывает на незакрытый контракт).

Запуск: python scripts/check_error_codes.py [-v]  (или: just error-codes)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from parser_agent.domain import ERROR_CATALOG  # noqa: E402

# Каталог генерируется из домена: новый код ошибки = новая запись ERROR_CATALOG.
KNOWN_ERROR_CODES = set(ERROR_CATALOG)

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


def check_recovery() -> list[str]:
    """llm-коды обязаны иметь recovery — это блокирующая проверка."""
    return [
        spec.code for spec in ERROR_CATALOG.values()
        if spec.llm and not spec.recovery.strip()
    ]


def main(verbose: bool = False) -> int:
    broken_recovery = check_recovery()
    if broken_recovery:
        print(f"❌ {len(broken_recovery)} llm-кодов без recovery (публичный контракт нарушен):")
        for code in sorted(broken_recovery):
            print(f"  - {code}")
        return 1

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
        print("Добавь тесты или golden-фикстуры для этих кодов, или обнови ERROR_CATALOG.")
        return 0  # Не блокируем, но предупреждаем

    print("✅ Контракт кодов ошибок соблюдён: все известные коды покрыты тестами.")
    return 0


if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    sys.exit(main(verbose))
