# Уроки parser_agent

Краткий журнал найденных ошибок и их исправлений.

## Основные проблемы и решения

| Было | Причина | Стало |
|---|---|---|
| 38 model calls, 42 tool calls, ~1,87M input tokens | Агент вручную боролся с draft API и большими traces | Целевой live-smoke: 14 calls, 16 tools, ~408K input, feedback пуст |
| Длинный смешанный prompt | Правила, workflow и RAW были в одном блоке | Стабильный system prompt + короткий observation с RAW/case_id |
| Не все типы были понятны модели | Не хватало каталога и примеров | `registry_examples.md`: components, parser, layers/codecs, SourceRef, fields, case workflow |
| Ручная цепочка `draft_id` | Case ссылался на старый, неопубликованный draft | `case_id` продолжает последний draft; хранятся working/published draft/release |
| Лишние компоненты нельзя было удалить | Модель создавала probe и misleading aliases ради validation | `remove_components` и `prune_unused` с защитой base release и dependency checks |
| Static fields и applicability без captures | Модель угадывала семантику по `actual=None` | Early authoring validation с точным recovery и примерами `%{NAME:field} → $raw.field` |
| `structure.path="pri"` против `source="$raw.pri"` | Это точное строковое равенство | Явный пример в prompt; значения не нормализуются молча |
| Validation trace до 130 КБ | Полный execution tree уходил модели | `detail=summary` по умолчанию, `detail=full` по запросу |
| Длинный `Error invoking tool ... kwargs` | ToolNode перехватывал ValidationError до middleware | `RegistryTool.invoke` возвращает компактный `invalid_tool_arguments` |
| `tool_execution_failed` без причины | Тип исключения терялся | Добавлен `exception_type` в tool error |
| `KeyError: 'script'` в Alembic | Параллельные migrations делили process-global proxy | `RLock` вокруг `ensure_schema` + concurrency regression |
| `UniqueViolation parser_drafts_pkey` | Гонка `get → INSERT` | Атомарный `INSERT … ON CONFLICT` |
| Потеря полей CaseForm | Read-modify-write без блокировки | `SELECT … FOR UPDATE`, чтение и merge в одной транзакции |
| Параллельные ветки затирали draft case | Привязка менялась без проверки базы | Optimistic guard `case_draft_changed` + `actual_draft_id` |
| Два успешных submit | Проверка и запись статуса были разнесены | Row lock: один победитель, второй — `case_already_submitted` |
| Гонки feedback/exchange/embeddings/metadata | Read-then-insert/update | Атомарные PostgreSQL upsert |
| `unknown_error_code` на ошибках движка | Каталог был неполным, dynamic suffixes не покрыты | ERROR_CATALOG дополнен кодами и recovery; `draft_not_found` стал dynamic |
| Лишний `case_status` после `set_case` | `set_case` возвращал весь большой отчёт | Возвращает `filled/outstanding/next_action/workspace` без echo |
| LLM вызывалась для covered RAW | Не было fast path | Детерминированный dispatch без case/LLM |
| Compaction только ToolMessage | Старые огромные AI args повторялись в запросах | Дополнительная свёртка args старых tool calls; история и трасса полные |
| Устаревший checkpoint | Путь заканчивался на publish, состояние восстанавливал модель | Новый путь до submit + детерминированный `case_status.workspace`; `_STATES` под `RLock` |
| Ошибки в документации verdict | Описывался diff привязанного draft | Задокументировано: active dispatch + сравнение parser с base_release |

## Процессные ошибки

- **Параллельный запуск DB-тестов** создавал ложные падения на `parser_test`. DB-голодные прогоны выполняем последовательно.
- **Detached ORM object** в тесте: атрибуты читаем внутри session.
- **Smoke-лог и трасса были от разных прогонов**: доверяем `trace_id` и JSONL-событиям, а не имени файла рядом.
- **Причины не выдумываем по коду ошибки**: сначала воспроизведение и traceback, затем исправление.
- **Нельзя чинить инварианты только prompt-ом**: гонки, атомарность и вердикты закрепляем кодом.

## Главные правила на будущее

1. Модель исследует формат; код владеет состоянием, валидацией и вердиктом.
2. Параллельные read-only вызовы допустимы, мутации должны быть атомарными или конфликтовать явно.
3. Не ослаблять release validation и не повышать лимиты вместо устранения причины.
4. Модели — короткая diagnostics, полная трасса — в хранилище.
5. Один инвариант — в одном месте: prompt, tool description, код и документация не должны противоречиться.
6. Новый публичный error — запись в ERROR_CATALOG, recovery и regression.
7. После изменения цикла/prompt — golden tests и live-smoke с проверкой feedback.

## Контрольный результат

Финальный live-smoke: parser собран и опубликован, case `submitted`, `decision=new_branch`, working/published draft совпадают, feedback пуст. Checkpoint содержит актуальный `case_status.workspace`, а не только предположения модели по истории.
