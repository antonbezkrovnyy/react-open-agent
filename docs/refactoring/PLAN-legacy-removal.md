# План удаления legacy/совместимости

Первый вертикальный срез реализации по `REFACTORING.md` разделы 3, 9.9, 12.

## Важно

Почти каждый «легаси/совместимость»-механизм имеет активного потребителя.
Поэтому удаление — это миграция контракта, а не удаление мёртвого кода. Порядок:
сначала переключить потребителей на актуальный контракт, затем удалить shim и
его тесты одним коммитом, с обновлёнными tests.

## Классификация кандидатов

### A. Живые compatibility-мосты (миграция, без старых данных)

| Кандидат | Потребители | Что нужно до удаления |
|---|---|---|
| `parser_agent.services.exchange.normalization_to_parser` + `runtime.normalization_to_parser` | `normalization_agent/agent/session.py:331`; Parser Dream (Exchange payload); тесты parser exchange/dream/feedback | Переключить доставку на typed parser `/v1/requirements`; Parser Dream — на собственный typed storage; затем удалить bridge. Feedback остаётся developer-only. |
| Legacy single-field aliases `semantic_capability/expected_contract/evidence` | Taxonomy/Normalization API Create DTO + `domain.models.transformations/requirements` + `errors.py:357` | Оставить только `capabilities[]` bundle; обновить API и ошибки. |
| `NormalizationStorage.legacy` чтение старых ValueSet/MappingRule/NormalizationEvidence | `storage/releases.py:4`, `storage/drafts.py:6` | Это Tier B (данные), см. ниже. |
| `TaxonomyService.map(parser_id, raw, context)` compatibility library path | library consumer + tests | Заменить на `map_normalized`/typed path; удалить `runtime.py:663`. |
| `NormalizationStorage.ingestion.claim_due` compatibility batch API | только tests (`test_ingestion.py:50,172`) | Удалить после удаления соответствующих tests (production использует claim_next). |
| `ParserSettings.config_value` compatibility seam | `services/websearch.py:15`; `semantic.py` (tests); `services/websearch` | НЕ удалять как мёртвое: активный seam. Вынести в отдельное решение. |
| `dream_runs.update_run` compatibility facade | `entrypoints/dream_runner.py` (P/N) | Активно используется; не facade-мёртвый. Выделить отдельно. |

### B. Legacy-читатели старых данных и backfill (после архивации)

| Кандидат | Причина отложить |
|---|---|
| `normalization_agent/storage/legacy.py:convert_snapshot_payload` | Читает старые release/draft rows; удаление без архива теряет чтение старых данных. |
| Parser ingestion ID v1 (legacy native hash) | Чтение/миграция старых outbox rows. |
| Factory Core v1: `schema_version Literal[1,2]`, `core_schema_version`, `factory_core_matches`, `factory_result_matches` legacy branches | Чтение legacy archives; удаление меняет identity/replay contract. |
| Migration backfills 0006/0009 (Dream, findings, target_mode native) | Backfill старых rows; squash после архива. |
| Legacy JSONB case reads | Чтение старых cases. |

### C. Не «легаси», но выглядит как compatibility (не удалять слепо)

- `ToolResult(extra="allow")` — open envelope, требует отдельного typed result ADR.
- `rule_orchestration evidence schema_version Literal[1]` — текущий schema pin.
- `taxonomy_agent/reference/__init__.py` — публичный import.
- `mp_siem_sdk` artifact compatibility wording — описания внешнего SDK.

## Следующий срез

**Удаление Normalization→Parser Exchange bridge `normalization_to_parser`.**

Принцип: строго различать

- **Requirements** — typed/durable меж-агентский контракт (`requirement_id`,
  revision, CAS, read-back, replay); получатель исполняет через
  `/v1/requirements`.
- **Feedback** — сообщение модели разработчику («не хватает тула / неясно»),
  без исполнения; `target_agent` означает «о ком фидбек», а не «кому доставить».

Сейчас `request_extraction` смешивает их: создаёт typed requirement, но доставку
в Parser делает через Exchange bridge и фидбек с `target_agent="parser"`.

Шаги после удаления bridge:

1. Normalization `agent/session.py` — доставка requirement в Parser через typed
   parser `/v1/requirements`, без `normalization_to_parser` и без Exchange.
2. Parser Dream — читать requirement из собственного typed storage
   (`/v1/requirements`), а не из Exchange payload.
3. Parser `services/runtime.py:173` и `services/exchange.py:77` — удалить bridge.
4. `report_normalization_feedback` оставить как developer feedback (опционально),
   но вернуть его `id` отдельным полем `feedback_id`, не как execution-id.
5. Возврат tool-результата:

```python
return {**result,
        "requirement_id": artifact["requirement_id"],
        "revision": artifact["revision"],
        "feedback_id": feedback["id"],   # developer feedback, опционально
        "target_agent": "parser"}
```

`requirement_id` — единственная execution-корреляция; `feedback_id` — только
developer-notice. Это совпадает с подходом Taxonomy/Factory (возвращают
`requirement_id`).

Тесты:

- `test_agent_request_extraction_uses_typed_requirement_and_parser_feedback` —
  перестать проверять Exchange-сообщение, проверять typed requirement + (опц.)
  developer feedback.
- `test_workspace_requirement_is_linked_to_parser_inbox` — удалить (импортирует
  уже удалённый `web`).
- `test_exchange.py::test_normalization_to_parser_bridge`, `test_feedback_agents.py`
  и `test_dream.py` bridge-вызовы — удалить/перевести.

Проверка: ruff + import-linter Normalization/Parser; non-DB tests; затем DB tests
на изолированном `parser_test` (требует разрешения).

## Предусловия

- Tier B — только после проверенной архивации диагностики (REFACTORING 3.4).
- DB-backed тесты — требуют поднятого изолированного Postgres; без него можно
  выполнить только static + non-DB проверки.
- Каждый кандидат — отдельный коммит «legacy: remove …» с телом что/зачем/прогнано.

## Статус

- **Выполнено (2026-12-23):**
  - Web archived/removed;
  - Normalization `claim_due` удалён;
  - `normalization_to_parser` Exchange bridge удалён: доставка переведена на
    typed Parser requirement (`runtime.create_extraction_requirement`), Parser
    Dream читает typed storage и закрывает через `complete_requirement`.
  - Проверки: parser 75 DB / 225 non-DB; normalization 129 DB / 199 non-DB;
    taxonomy 6 DB. Подробности — `PROGRESS.md`.
- Следующие: единый mechanism requirements в `agent_core` (D5b); Tier B —
  после архивации диагностики; pyright vs mypy (D11b).
