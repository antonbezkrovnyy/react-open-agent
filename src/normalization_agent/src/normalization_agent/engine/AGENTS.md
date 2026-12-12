# AGENTS.md — engine/

Инструкции для тех, кто правит движок. README.md рядом — что он делает;
этот файл — как менять.

## Жёсткие правила

| Правило | Чем форсируется |
|---|---|
| Движок импортирует domain (+parser-domain/primitives и `execute_parser` общего ядра); I/O нет: ни БД, ни LLM, ни сети | import-linter («Engine does not depend on outer layers»); grep-ревью |
| На данных — никаких исключений: отказ строки это код в `errors` результата. Движок вызывают на чужих логах пакетно | ревью; тесты движка |
| Детерминизм полный: тот же вход → тот же `normalized`+`lineage`+`unused_captures`+`errors`; порядка-зависимости нет (конфликты решаются `priority`/`conflict_policy`, а не порядком вставки) | `test_normalization.py` (двойные прогоны равны); characterization golden `tests/fixtures/engine/normalize_result.json` |
| Только код-владелец добавляет реализацию в `TRANSFORM_IMPLEMENTATIONS`; модель код не выдумывает — нехватка операции это `unsupported_transform`/Capability Feedback путь | `tools.py`; `test_normalization_agent.py` |
| Lineage обязателен каждому normalized-полю: поле без `Provenance` в результате — баг слоя | `test_normalization.py` пины lineage |
| Гейты (`gates.py`) возвращают списки ошибок и не решают переходы: решение о переходе — `services.extraction` | ревью; `test_extraction_requirements.py` |
| Каждый новый код ошибки — запись в `ERROR_CATALOG` + bare-литерал в тестах | `scripts/check_error_codes.py` |
| Публичная поверхность живёт, пока есть потребитель в src+tests (включая web); «на всякий случай» запрещено | grep-ревью |

## Следствия изменений

| Правка | Влечёт | Что проверить |
|---|---|---|
| Поведение `normalize` (коды, lineage, unused) | валидация релизов (`validate.py`), dream-компакты, batch, web-превью | полный `pytest` |
| Новый transform | доменные golden-примеры в `TransformDefinition`, реестр, промпт-инструкция | `test_normalization.py`, `check_error_codes` |
| Гейт-код extraction | state-machine, web, каталог | `test_extraction_requirements.py` |

## Проверки

Из `src/normalization_agent`:

```powershell
uv run ruff check .
uv run lint-imports
uv run python scripts\check_error_codes.py
uv run pytest tests\test_normalization.py -q   # движок; полный pytest — из корневого README
```
