# storage/ — персистенция нормализатора

Таблицы нормализатора живут в той же PostgreSQL, что и парсер, но в **собственной
схеме и со своим `alembic_version`** — независимые миграции двух пакетов.
Слой знает только domain и config: никаких LLM, движка, оркестрации. Публичные
операции возвращают словари с `ok`; форма данных — доменные модели, ORM-обёртки
не выпускаются наружу.

## Файлы

| Файл | Содержание |
|---|---|
| `db.py` | Единственный создатель движка (`engine_for`/`engine`), `Session`, `session_scope`, идемпотентная `ensure_schema`, `JSON_VALUE` (JSONB у Postgres) |
| `migrations.py` | Прогон alembic-ревизий нормализатора (каталог `migrations/` пакета) |
| `models.py` | ORM-таблицы: releases/metadata, drafts, research+evidence, cases, feedback, requirements, dream-runs, semantic embeddings |
| `releases.py` | `load_active` (snapshot текущей версии), история релизов, `content_hash` снапшота |
| `drafts.py` | Черновики: хэш-id, статусы (`draft`/`stale`/`published`/`rejected`), репорты отказов публикации |
| `cases.py` | Формы наблюдений: заведение, заполнение слотов, attach draft/research, `close_stale` (GC забытых open-кейсов → статус `stale`) |
| `feedback.py` | Ящик фидбека: `report/list/resolve`, `runner_problem`/`resolve_recovered` (замыкание runner-гейтов), `capability_problem` |
| `requirements.py` | Extraction-требования: дедуп, проверка revision, неизменяемость payload, history-only append переходов |
| `research.py` | Evidence и research-прогоны: start/finish идемпотентный финал с захваченным статусом |
| `semantic_index.py` | CRUD эмбеддингов и состояния индекса (encode/fallback — в services.semantic) |
| `localization.py` | Журнал research и аккуратная запись `response_ru` с привязкой к source_text |

## Статусы

Статусы — обычные `String`-колонки (не enum): добавление статуса не требует
миграции, но контракт статуса решают services (например `case_stale` ставит
только GC-контур `cleanup_stale_cases`).
