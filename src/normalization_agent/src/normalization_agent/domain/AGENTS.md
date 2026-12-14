# AGENTS.md — domain/

Инструкции для тех, кто правит домен. README.md рядом — что здесь лежит;
этот файл — как менять.

## Жёсткие правила

| Правило | Чем форсируется |
|---|---|
| Домен импортирует только pydantic (плюс primitives-алиасы `NAME`, `PARSER_ID`, `RegistryModel`, `canonical_hash` из parser-ядра — осознанная зависимость от публичной доменной поверхности парсера: форма и идентичность, не механика) | import-linter («Domain is independent») |
| Домен гарантирует форму и идентичность: структурные инварианты — в `@model_validator(mode="after")`, content-id — через `identified()`; смысл правил — движку, не сюда | ревью; тесты реестра |
| Вердикты доменные и закрыты: `reuse / extend / new_profile / blocked`; `verdict` не объявлен в `CaseForm` — его выводит код деривации. Модель вердикт не записывает | `case.py` (нет слота); `test_normalization_cases.py` |
| `$raw` недосягаем контрактом: capture JSON Pointer обязателен валидаторами `MappingRule`/`ComponentBinding`; parser metadata закрыт `PARSER_METADATA_SOURCES` | валидаторы; `test_registry_contracts.py` |
| Каждый код ошибки — публичный контракт (сериализуется, доходит до LLM): новая запись в `ERROR_CATALOG` + bare-литерал в тестах | `scripts/check_error_codes.py` |
| Документированность полная: докстринг модели + `Field(description=...)` у каждого поля (описания видит LLM в JSON-схеме) | `scripts/check_domain_docs.py` |
| Правка схемы меняет собранный system prompt (JSON-схема вклеена в промпт) — пересобрать goldens осознанно | `tests/test_prompt_golden.py` |

## Следствия изменений

| Правка | Влечёт | Что проверить |
|---|---|---|
| Поле/инвариант кирпича | `engine` (прогоны), `services` (сохранение/публикация), промпты и goldens | полный `pytest`, `test_prompt_golden.py` |
| Новый код ошибки | LLM-recovery, web, ящик фидбека | `ERROR_CATALOG`, bare-литерал, `check_error_codes` |
| Термин verdict/статус case | web, case-сервисы, tool-описания | grep по пакету, тесты кейсов |
| Переименование кирпича | release-данные в БД сериализованы по этим схемам | миграция/рейд-тесты storage |

## Проверки

Из `src/normalization_agent`:

```powershell
uv run ruff check .
uv run python scripts\check_domain_docs.py
uv run python scripts\check_error_codes.py
uv run pytest -q          # нужен поднятый Postgres (см. корневой README)
```
