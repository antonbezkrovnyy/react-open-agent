# Прогресс рефакторинга

Журнал выполненных шагов. Ведётся по мере реализации, чтобы не запутаться.

## 2026-12-23

### Архивация и удаление Web

- `src/web` заархивирован в `archives/web-2026-12-23.tar.gz` (исключены
  `node_modules`, `.venv`, кэши, `tmp`, `.env`).
- `src/web` удалён из дерева; история Git сохраняет исходный код.
- Решение владельца: Web вне scope; `DECISIONS.md` D8 — archived/removed.

### Удаление legacy: Normalization `claim_due`

- Удалён compatibility batch API `claim_due` из `storage/ingestion.py`
  (production использует `claim_next`).
- `tests/test_ingestion.py`: удалён `test_claim_due_is_atomic_across_sessions`;
  `test_stale_running_record_recovers_without_llm` переведён на `claim_next`;
  импорт `Session, engine` убран.
- Проверки: ruff + import-linter green; non-DB **198 passed, 132 deselected**.

### Удаление legacy: `normalization_to_parser` Exchange bridge

Требование доставлено в Parser через typed storage, а не через Exchange.

- Parser: добавлен public seam `runtime.create_extraction_requirement(payload)`
  → `services.requirements.create_requirement`; удалён `normalization_to_parser`
  из `services/runtime.py` и `services/exchange.py`.
- Parser Dream: `process_extraction_feedback` → `process_extraction_requirements`
  (читает `requirements.list(status="pending")`, закрывает через новый
  `services.requirements.complete_requirement` с replay/read-back).
- Normalization `agent/session.request_extraction`: вместо Exchange-моста —
  `create_extraction_requirement`; возвращает `requirement_id`/`revision` +
  developer `feedback_id` + `target_agent`.
- Тесты: удалены `test_normalization_to_parser_bridge`,
  `test_normalization_requirement_reaches_parser_inbox_without_parser_write`,
  `test_extraction_requirement_uses_exchange_payload_without_reverse_storage_import`,
  `test_workspace_requirement_is_linked_to_parser_inbox`,
  `test_requirements_expose_stale_active_parser_release_without_rewrite`;
  переписаны `test_apply_dream_*`, `test_missing_capture_review_proposes_typed_extraction_requirement`,
  `test_agent_request_extraction_uses_typed_requirement_and_parser_feedback`.
- Проверки (фактически прогнано):
  - ruff parser/normalization — green;
  - import-linter parser (4 kept) / normalization (5 kept) — green;
  - `checks/check-db.ps1`: normalization **129 passed**; taxonomy **6 passed, 1 skipped**;
  - parser DB **77 passed**; parser non-DB **225 passed**; normalization non-DB
    **199 passed (129 deselected)**.

Замечание по skips: два Dream-теста парсера сначала были `skipped` из-за
`pytest.importorskip("normalization_agent")` (в venv парсера Normalization не
установлен). Убрал зависимость от импорта Normalization — теперь они реально
исполняются. Единственный оставшийся skip — taxonomy ClickHouse
(`FACTORY_TEST_CLICKHOUSE_PORT` не задан), это ожидаемо.

### Не выполнено (next)

- Единый механизм requirements в `agent_core` (D5b) — отдельный срез.
- Tier B (legacy-читатели данных и backfill-миграции) — после архивации
  диагностики.
- Обновить ссылки на `src/web` в корневом `README.md`/`AGENTS.md`.
- Решение D11b: pyright vs mypy.
- **Разобрать классификацию тестов** (D12): ClickHouse/eventlog/rust и прочие
  env-gated tests вынести в отдельную явную категорию (не тихий `skip`), чтобы
  реальный Factory Core ClickHouse и official SDK не оставались непроверенными
  внутри routine gate.

## Правила ведения

- Каждый шаг — отдельный пункт с датой, файлами и фактически выполненными
  проверками (что реально прогнано, а не «должно бы»).
- Не объявлять «готово» по тексту: только реально выполненные проверки.
