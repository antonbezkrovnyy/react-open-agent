# AGENTS.md — storage/

Инструкции для тех, кто правит слой персистентности. README.md рядом — что
storage такое и зачем; этот файл — как здесь менять.

## Жёсткие правила

| Правило | Чем форсируется |
|---|---|
| Storage импортирует только domain и config | import-linter («Storage does not depend on application layers») |
| Подключение к БД умеет создавать только `db.py` (`engine_for`/`SessionFactory`); никто выше не строит движки в обход него (свои `target_engine` — только тестам) | ревью |
| Форма данных — в доменных моделях, не в схеме: чтение обязано проходить `model_validate`; «лёгких» read-моделей в обход domain нет | ревью; кривой payload ловится на чтении в тестах |
| Идентичность и уникальность, которая нужна бизнес-инвариантом, живёт в схеме: `content_hash` UNIQUE (releases), partial unique `WHERE status='open'` (feedback), хэш-id (drafts), составные PK (индексы). Гонки проигрывают констрейнту, а не проверке-then-insert | `test_migrations.py`, ревью |
| Репозиторий принимает `Session` аргументом и делает только `flush`; `commit`/`rollback` — право вызывающего (у publication есть FOR UPDATE-транзакция, у сессий-обёрток — commit-или-rollback) | ревью |
| Изменение `models.py` — только со своей alembic-ревизией; дрейф моделей и `versions/` не переживёт round-trip. `downgrade` обязателен и исполняемый | `test_migrations.py` (вверх/вниз/вверх) |
| Время — `DateTime(timezone=True)` + `utc_datetime()`; наивных datetime и строковых дат в колонках нет | миграция 0002, ревью |
| Исключения — только сломанный инвариант, всегда кодом (`draft_version_must_be_zero`, `active_release_metadata_missing`, guard-коды feedback/localization/research), никогда прозой; данные проверяет домен, не raise | `just error-codes`, ревью |
| Guard-коды репозиториев — публичный контракт (уходят в отчёты/тесты): меняешь состав — синхронизируй KNOWN_ERROR_CODES и тесты обоих агентов | `just error-codes`, `test_error_codes.py` |
| Новые таблицы/функции появляются вместе с потребителем в services (выше — только через фасад `runtime`); «на всякий случай» запрещено, потребитель умер — имя уходит (см. аудит runtime) | grep-ревью |
| Дедуп feedback — по подписи канонического хэша `(agent, target_agent, category, summary)`: состав подписи меняет семантику слияния повторов во всех агентах | `test_feedback_agents.py`, web UI |

## Следствия изменений

| Правка | Влечёт | Что проверить |
|---|---|---|
| Колонка/таблица в `models.py` | alembic-ревизия с рабочим downgrade; seed при надобности | `test_migrations.py`, полный `just test` (БД) |
| Форма payload (поля domain-моделей) | старые строки не пройдут `model_validate` при чтении — нужен data-мigrate или миграция payload'ов | чтения releases/drafts/research, фикстуры, паки |
| Состав `dedup_key` | история открытых жалоб перестаёт схлопываться/слипается новая | `test_feedback_agents.py`, оба агента |
| Metadata-ключи (`active_release`, `registry_format`, `semantic_index:*`) | publication/runtime/semantic-индекс — все читают их строками | `test_registry.py`, `test_semantic.py` |
| `JSON_VALUE` → другой тип | JSON/JSONB-разница (сортировка ключей, операторы) между тестами и продом | ревью, тесты на Postgres |
| Миграция | round-trip и идемпотентность `ensure_schema` при каждом подключении | `test_migrations.py` |

## Проверки

Из `src/parser_agent` (слой без БД почти не проверяется — нужен поднятый Postgres):

```powershell
just lint          # ruff
just contract      # import-linter (слои)
just error-codes   # guard-коды закрыты тестами
just test          # полностью; тесты слоя перечислены в конце README.md
```
