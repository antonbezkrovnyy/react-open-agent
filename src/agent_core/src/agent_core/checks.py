"""Движки репозиторных проверок quality-гейта (общие для всех агентов).

Скрипты `scripts/check_*.py` агентов — тонкие конфиг-обёртки над этими
движками: каталог ошибок, модули домена и ALLOW_MISSING остаются в агенте,
механика сверки — здесь (реализация была дословно продублирована; здесь она
сведена к одной копии).
"""

from pathlib import Path
from typing import Iterable, Protocol

from pydantic import BaseModel
from pydantic.fields import FieldInfo


class ErrorSpec(Protocol):
    """Минимальный контракт записи ERROR_CATALOG (реальные — доменные модели агентов)."""

    code: str
    llm: bool
    recovery: str
    dynamic: bool


def _string_literals(text: str) -> set[str]:
    """Строковые литералы текста (упрощённо: всё в "..." или '...', длиннее 3 символов)."""
    codes: set[str] = set()
    for line in text.split("\n"):
        if "#" in line:
            line = line.split("#")[0]
        for quote in ['"', "'"]:
            start = 0
            while True:
                idx = line.find(quote, start)
                if idx == -1:
                    break
                end = line.find(quote, idx + 1)
                if end == -1:
                    break
                string_content = line[idx + 1:end]
                if len(string_content) > 3:
                    codes.add(string_content)
                start = end + 1
    return codes


def find_codes_in_tests(tests_dir: Path) -> set[str]:
    """Буквы контракта: строковые литералы тестов и golden-фикстур (.py и .json)."""
    codes: set[str] = set()
    for test_file in [*tests_dir.rglob("*.py"), *tests_dir.rglob("*.json")]:
        if "__pycache__" in str(test_file):
            continue
        codes |= _string_literals(test_file.read_text(encoding="utf-8"))
    return codes


def check_recovery(catalog: dict[str, ErrorSpec]) -> list[str]:
    """llm-коды обязаны иметь recovery — это блокирующая проверка."""
    return [
        spec.code for spec in catalog.values()
        if spec.llm and not spec.recovery.strip()
    ]


def main_error_codes(catalog: dict[str, ErrorSpec], tests_dir: Path, verbose: bool = False) -> int:
    """Контракт кодов ошибок: блокировка за llm-код без recovery, warning за непокрытые тестами."""
    broken_recovery = check_recovery(catalog)
    if broken_recovery:
        print(f"❌ {len(broken_recovery)} llm-кодов без recovery (публичный контракт нарушен):")
        for code in sorted(broken_recovery):
            print(f"  - {code}")
        return 1

    test_codes = find_codes_in_tests(tests_dir)
    missing = {
        code
        for code, spec in catalog.items()
        if code not in test_codes
        and not (
            spec.dynamic
            and any(value.startswith(f"{code}:") for value in test_codes)
        )
    }

    if verbose:
        print(f"Известных кодов ошибок: {len(catalog)}")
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


def collect_models(module) -> list[type[BaseModel]]:
    return [
        obj for obj in vars(module).values()
        if isinstance(obj, type) and issubclass(obj, BaseModel) and obj is not BaseModel
    ]


def check_model(model: type[BaseModel], allow_missing: set[str]) -> list[str]:
    problems = []
    if not (model.__doc__ or "").strip():
        problems.append(f"{model.__name__}: нет докстринга")
    for name, field in model.model_fields.items():
        key = f"{model.__name__}.{name}"
        if not isinstance(field, FieldInfo):
            continue
        if not (field.description or "").strip() and key not in allow_missing:
            problems.append(f"{key}: нет description")
    return problems


def main_domain_docs(modules: Iterable, allow_missing: set[str]) -> int:
    """Документированность домена: докстринг у модели, description у каждого поля."""
    problems = []
    seen: set[type[BaseModel]] = set()
    for module in modules:
        for model in collect_models(module):
            if model in seen:
                continue
            seen.add(model)
            problems.extend(check_model(model, allow_missing))

    if problems:
        print(f"❌ Найдено {len(problems)} проблем с документированностью домена:")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    print("✅ Документация домена полная: все модели и поля описаны.")
    return 0
