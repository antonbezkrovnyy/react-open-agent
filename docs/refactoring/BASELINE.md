# Доверенный behavioral baseline (S2)

Минимальный набор поведенческих проверок сохраняемых и целевых контрактов, собранный
**до** удалений/переименований (REFACTORING §12.3). Это safety net для всех
последующих срезов: после каждого среза baseline должен оставаться зелёным.

Baseline курируется из существующих behavioral-тестов (не characterization/golden):
ожидаемые результаты обоснованы контрактом, а не выводом текущей реализации.

## Запуск

Маркер `baseline` зарегистрирован в трёх агентах:

```powershell
# из каждого пакета (parser_agent, normalization_agent, taxonomy_agent)
uv run pytest -m baseline -q
```

Для `taxonomy_agent` требуется чистый env режима и DB URL на изолированную тестовую БД
(для Native Factory genesis):

```powershell
Remove-Item Env:TAXONOMY_MODE -ErrorAction SilentlyContinue
Remove-Item Env:TAXONOMY_TARGET_MODE -ErrorAction SilentlyContinue
$env:TAXONOMY_DATABASE_URL = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test"
uv run pytest -m baseline -q
```

## Покрытие контрактов

| Контракт | Тест | Пакет |
|---|---|---|
| Parser → Normalization → Taxonomy (MP event) | `test_runtime.py::test_real_normalization_observation_and_active_mapping_produce_mp_event` | taxonomy |
| Native Factory event (genesis + execution) | `test_postgres.py::test_postgres_factory_jsonb_genesis_draft_execution_and_downgrade` | taxonomy |
| publish/replay/read-back (Parser) | `test_agent_authoring.py::test_case_owns_current_draft_and_publication` | parser |
| publish/replay/read-back (Normalization) | `test_normalization_service.py::test_capture_research_publish_and_reload_through_service` | normalization |
| release lifecycle | `test_normalization_storage.py::test_normalization_release_lifecycle_is_separate_from_parser` | normalization |
| requirement exchange (reverse chain close) | `test_requirements.py::test_full_reverse_chain_closes_after_exact_replay` | taxonomy |
| traces/feedback/findings (Parser) | `test_trace_analysis.py::test_analysis_runs_after_five_new_parsers_and_stores_findings` | parser |
| traces/feedback/findings (Taxonomy) | `test_analysis.py::test_forced_analysis_stores_typed_findings_and_advances_baseline` | taxonomy |
| отсутствие side effects при ошибках | `test_agent_authoring.py::test_preview_draft_has_no_side_effects` | parser |

Итого: **9 тестов**. Статус на момент сборки (2026-12-23): **все зелёные**
(parser 3, normalization 2, taxonomy 4).

## Чего baseline НЕ доказывает

- Живое LLM-качество исследования новых семей (live smoke — отдельно).
- Полный Cisco acceptance (отдельный `acceptance` marker).
- ClickHouse/official SDK/eventlog runtime (отдельный `infra`/`opt-in` marker).
- Режимная изоляция env: Taxonomy и Gateway имеют autouse fixtures против ambient
  root/shell mode; остальная классификация Native/MP/reference — отдельный S11.
