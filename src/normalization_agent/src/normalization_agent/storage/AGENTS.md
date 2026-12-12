# AGENTS.md — storage/

Инструкции для тех, кто правит хранилище. README.md рядом — что где лежит;
этот файл — как менять.

## Жёсткие правила

| Правило | Чем форсируется |
|---|---|
| Storage импортирует только domain и config (+primitives ядра); не знает про engine/services/agent | import-linter («Storage does not depend on application layers») |
| Схема — только alembic собственного каталога `migrations/` со своим `alembic_version`; прямых `CREATE TABLE`/DDL в коде нет | `test_independent_schema_uses_its_own_alembic_version` |
| Репозиторий — чистая персистенция: решения (какой переход допустим, что значит статус) принимают services; здесь только атомарные операции с данными | ревью |
| Публичные функции возвращают словари/модели с `ok`-семантикой; наружу — исключение только сломанного инварианта (отсутствующий metadata active release), никогда на данных | ревью; тесты storage |
| Идемпотентность финалов: research `finish`, feedback `resolve` — повторный вызов не портит запись | `test_normalization_storage.py` |
| history/payload неизменяемость requirements: переходы — append c проверкой revision; правка payload существующего требования невозможна | `test_extraction_requirements.py` |
| Новый статус-литерал — plain String без enum/миграции, но закрывается деривацией в services и тестом (прецедент `case_stale`) | ревью; тесты кейсов |
| Исключение наружу записывается в строку честно (fail_research хранит тип+сообщение), прогон не «съедается» | ревью |

## Следствия изменений

| Правка | Влечёт | Что проверить |
|---|---|---|
| Колонка/таблица | alembic-ревизия + доменная модель + services-деривации | `just`-набор из корневого README (pytest с БД) |
| Форма release-record | существующие релизы в БД читаются текущей схемой | `test_normalization_storage.py`, roundtrip |
| Имя функции репозитория | services-вызывающие, агентские тулы | grep по пакету, pytest |

## Проверки

Из `src/normalization_agent` (нужен поднятый Postgres):

```powershell
uv run ruff check .
uv run lint-imports
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
uv run pytest tests\test_normalization_storage.py tests\test_extraction_requirements.py -q
```
