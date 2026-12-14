# AGENTS.md — services/

Инструкции для тех, кто правит оркестрацию. README.md рядом — что где;
этот файл — как менять.

## Жёсткие правила

| Правило | Чем форсируется |
|---|---|
| Services импортируют domain, engine, storage, config + осознанные parser-швы из allowlist pyproject (`parser_registry`, `workbench`; эмбеддинги — уже `agent_core.embedding`, не шов); ничего про agent/entrypoints | import-linter («Services do not depend on adapters above them», «Only seams…») |
| `publish_draft` — единственный путь снапшота в релиз; прямых записей release-таблиц нет ни у кого | ревью; тесты публикации |
| Публикация и переиндексация атомарны: падение индекса — rollback, черновик остаётся unpublished | `test_normalization_service.py` |
| Вердикт наблюдений выводит код (`cases.build_result` по фактам прогона); в формах слота verdict нет, LLM его не заполняет | `case.py`; `test_normalization_cases.py` |
| Деградация семантики — не отказ: поиск отвечает всегда, честный `mode` в каждом ответе (`semantic`/`lexical`/`lexical_fallback:<диагноз>`) | `test_normalization_semantic.py` |
| `runtime` — фасад сверху (entrypoints, web): удаление/переименование его имён — breaking change, перед правкой grep по пакету и web | grep-ревью |
| Публичные операции возвращают `ok`-словарь; сетевые вызовы (embedding) только здесь; research не стартует без доказанного `execute_parser` | ревью; `test_normalization_service.py` |
| Dream-отчёты строго read-only (`read_only: true`, `can_apply: false`, `DREAM_NOTE`); применение — право LLM-цикла в agent-слое | `test_normalization_dream.py` |
| Перебор реестра (coverage, compact, maintenance) с бюджетом и честным флагом полноты; частичный результат лучше зависшего | ревью |
| Новый код ошибки — вместе с закрытием каталога (`ERROR_CATALOG` + bare-литерал в тестах) | `scripts/check_error_codes.py` |

## Следствия изменений

| Правка | Влечёт | Что проверить |
|---|---|---|
| Имя/сигнатура в `runtime` | entrypoints/cli, web-слой, фикстуры | grep по пакетам, pytest + web suite |
| Форма вердиктной деривации (`build_result`) | case-тулы, submit-гейт цикла, web | `test_normalization_cases.py`, `test_normalization_agent.py` |
| Формат publish-ответа / статусы draft | web, цикл агента, черновики в БД | тесты публикации, web suite |
| `documents()`/формат индекса | полная переиндексация (state-хэш меняется) | `test_normalization_semantic.py` |
| Mode-строки semantic | диагностика web и пины `lexical_fallback:<diag>` | `test_normalization_semantic.py` |

## Проверки

Из `src/normalization_agent` (нужен Postgres):

```powershell
uv run ruff check .
uv run lint-imports
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"; $env:PARSER_SEMANTIC_MODE="lexical"
uv run pytest -q
```
