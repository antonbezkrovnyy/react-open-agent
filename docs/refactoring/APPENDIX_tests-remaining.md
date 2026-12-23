# Приложение: per-file test census остальных пакетов

Read-only; ничего не запускалось. Числа — статический подсчёт `def test_*` /
`it(` / `#[test]`, не collection. `passed` — исторические записи docs/reports.

Корень путей `R = C:\Users\aa.bezkrovnyy\Downloads\test_agent`; `src/<pkg>/…`
ниже означает абсолютный путь от R.

## Сводная матрица

| Пакет | Test файлы | Функции | Доминирующие категории | Исторический статус |
|---|---|---|---|---|
| agent_core | 10 | 52 | unit (fake HTTP/LLM/embeddings, tmp_path) | docs 55 passed (AUDIT 8.4); не перепроверено |
| rule_orchestration | 10 + conftest | 101 | unit/integration, golden, fake SDK/process | docs 111 passed |
| coordinated_workflow | 1 | 3 | integration, fake LLM-стадии + реальные backend | live report ok:true (hist.) |
| runtime_gateway | 2 | 35 (api 31 + container 4) | unit MockTransport/TestClient/SQLite, static Docker | Docker reports ok:true (hist.) |
| mp_siem_sdk | 6 | 45 | unit fake runner/embeddings, tmp docs | docs 45 passed; official report hist. |
| mpsiem_xp_converter | 28 | 111 (+2 fixture, 1 пустой) | unit + characterization/golden | not run |
| logicore_export | 3 + conftest | 13 | unit StubSource/MockTransport + реальный converter | not run; smoke hist. |
| web | 6 frontend + 4 backend | 40 frontend + 29 backend | unit DOM/api, API routes (fakes) | frontend 40 / backend 29 (hist.) |
| rust_log_data_plane | 1 integration + inline | 16 | Cargo golden parity | docs 16 passed (hist.); cargo not run |

## 1. agent_core

| Файл | fns | Категория | Проверяет |
|---|---|---|---|
| test_websearch.py | 3 | unit, FakeHttp | guards до сети, компактинг, явная ошибка сети |
| test_trajectory.py | 3 | unit, tmp_path | flush, дубликаты tool-call, on_write |
| test_prompting.py | 5 | unit | sha256, экранирование `<log>`, JSON-fence |
| test_metrics.py | 3 | unit | пусто/None, только AIMessage, honest usage |
| test_llm.py | 4 | unit, monkeypatch | сборка модели, timeout>0 |
| test_exchange.py | 10 | unit, Pydantic | форма конверта, signature, отказы |
| test_embedding.py | 6 | unit, FakeEmbeddings | normalize, batch, lexical_score |
| test_dream_trigger.py | 6 | unit | age/volume/never-run, aware clock |
| test_compaction.py | 7 | unit | fold раундов, middleware, idempotence |
| test_checks.py | 5 | unit, tmp_path | main_error_codes, domain docs |

Fakes: FakeHttp, FakeChatDeepSeek, FakeEmbeddings. Не доказывает живое поведение
провайдеров и anonymization как абсолютную. Gaps: `fold_tool_call_arguments`
без отрицательного keep/preview; `exchange` без blank resolution;
`error_coverage.py` без прямых тестов.

## 2. rule_orchestration

| Файл | fns | Категория |
|---|---|---|
| test_rubackup.py | 8 | behavioral, синтетический RuBackup |
| test_rule_spec_identity.py | 8 | behavioral+golden, byte-stable bundle |
| test_contract_errors.py | 7 | behavioral, закрытые модели |
| test_bundle.py | 11 | behavioral, states/independence/load |
| test_native_lowering.py | 10 | integration, настоящий lower+validate |
| test_native_replay.py | 10 | integration, 6/6 synthetic |
| test_mp_siem_backend.py | 15 | behavioral+golden, MP lowering, golden rule |
| test_offline_run.py | 1 | integration, MP replay pending/external unavailable |
| test_agent_candidate.py | 14 | behavioral, synthetic официальный артефакт |
| test_mp_acceptance.py | 17 | unit, fake-process MpAcceptanceAdapter |

Fakes: synthetic spec/bundle, _FakeResult/_Call/_FakeRunner/_NoRunner,
_sdk_config/_official_artifact. Не доказывает vendor coverage, MP import/replay,
официальный SDK. Имя `test_real_environment_can_be_constructed…` — construction
only, не вызывает normalizer-cli. Smoke `tmp/smoke_rubackup_offline.py`
перезаписывает `tmp/rubackup_603/*`.

## 3. coordinated_workflow

`tests/test_workflow.py` (3 fns): fake LLM-стадии + реальные NativeBackend.lower/
replay. Проверяет порядок стадий, частичные stage IDs при позднем сбое,
raw==evidence preflight. Не доказывает реальные agent loops/feedback/публикации/
cross-registry транзакции. Нет тестов CLI, resume после реального сбоя, live в
fast gate. Smoke хардкодит 55432/parser_test и делает drop_all.

## 4. runtime_gateway

- `tests/test_api.py` (31): MockTransport+TestClient; ~10 tmp SQLite, остальные
  default SQLite. Fake handler `parser_body()/normalization_body()/mapping_body()/
  factory_mapping_body()`. Доказывает маршрутизацию, runtime_run_id,
  Factory/MP proxy-guards, semantic requirement flow, 503 без утечки URL.
  Не доказывает реальных агентов/LLM/PostgreSQL/ClickHouse/SeaweedFS/Polaris.
- `tests/test_container.py` (4): static Compose/Dockerfile, только `in`-поиск
  подстрок.

Риск: тесты без run_store пишут/migrate общий `runtime_gateway.db` в cwd;
ambient `RUNTIME_STATE_DATABASE_URL` влияет на тесты. Нет маркера db.
Smoke-скрипты: factory — изолированные Compose + `down -v`; authoring — live
LLM, `up` без `--build`; semantic_discovery/reverse_requirements — против
persistent runtime, создают durable requirements, перезаписывают report.

## 5. mp_siem_sdk

| Файл | fns | Категория |
|---|---|---|
| test_sdk.py | 5 | FakeRunner |
| test_sdk_improvements.py | 19 | timeout/cache/fingerprint/limits |
| test_reference.py | 2 | lexical search |
| test_reference_improvements.py | 9 | get_page/offset/snippet/кэш/traversal |
| test_semantic_reference.py | 8 | hybrid fallback, provider failures |
| test_factory.py | 2 | shared instances/reset |

Fakes: FakeRunner/Runner, fake embeddings. Реальные процессы — только в
`_default_runner` для обрезки stdout. Не доказывает реальный official SDK,
vendor coverage, MP import. Нет pytest реального rcc/normalizer-cli (только
`tmp/smoke_official_sdk.py`), process-kill при timeout, полного docs-corpus.

## 6. mpsiem_xp_converter

28 файлов, 113 `def test_*` = 111 тестов + 2 fixture, 1 файл закомментирован
(`test_norm_parser_smoke.py`). Доказывает 1 rule → 1 result, failure не
прерывает batch, точный VRL emitter. Не доказывает Saturn replay/Logicore
import/runtime helpers.

Ключевое:
- `test_xml_access_matrix.py` — golden замороженный native oracle (544 формулы);
- `test_index_access.py` — pinned `index_syntax.json` matrix;
- `test_field_assignments.py` — characterization точного VRL;
- `test_field_cast_runtime.py` skip без MPSIEM_RUST_ROOT;
- `test_eventlog_set_report.py` skip без EVENTLOG_SET_DIR;
- optimizer `separator` — 7 vacuous проходов без assert;
- correlation_rules — сохранённый upstream без mono-consumer;
- `test_fixture_conversion.py` перезаписывает `tmp/_test_results/*.yml`;
- tools `export_*_acceptance.py`/`run_xml_matrix_acceptance.py` вызывают
  rustc/checker и пишут файлы (не pytest).

## 7. logicore_export

- `test_source.py` (3): MockTransport latest-formulas/contract-reject/sanitize;
- `test_conversion.py` (6): реальный converter, batch/failure, appendix.xp,
  пустой/порядок/identity;
- `test_api.py` (4): StubSource+TestClient YAML/report, 401/503/500.

Доказывает sanitized errors, source-set header, failure-изоляцию. Не доказывает
Saturn replay/Logicore import, реального Taxonomy/PostgreSQL HTTP, Docker.
Gaps: нет all-failed набора, redaction/readiness, расходящегося source-set между
ответами, static-Dockerfile test, domain/error-code recipes.

## 8. web

Backend (pytest):
- `tests_pytest/test_invalidation.py` (3), `test_advisor.py` (5),
  `test_normalization_dream.py` (1), `tests/test_main.py` (20) — FakeService +
  TestClient. Доказывает HTTP-формы/400/404/draft/connection. Не доказывает
  реальный registry/БД/auth/CSRF/LLM.

Frontend (vitest): useFocusTrap (5), ui (3), api (10), DreamPage (2),
NormalizationPages (3), editor/helpers (17). Fetch/confirm замоканы. Не доказывает
реальный backend/E2E. Нет тестов большинства страниц.

Противоречие: `pyproject.toml:30-33` testpaths объединяет `tests_pytest + tests`,
но `check-fast.ps1:5-6` не запускает web; docs/AUDIT утверждает включение
frontend/Rust в общий gate — фактически нет.

## 9. rust_log_data_plane (Cargo)

- `tests/cisco_parity.rs` (3): golden parity, dispatch, hash modification.
- In-module `#[cfg(test)]`: parser.rs 7, normalization.rs 3, engine.rs 1,
  lib.rs 1, main.rs 1.

Доказывает deterministic parity для исторического Cisco R030/R032, UTF-8 CEF
без паники, hash-mismatch, zero-evidence fail-closed. `verify_golden` сравнивает
только ok/status/captures/normalized/event, не errors/lineage/revisions. Нет
property «произвольный UTF-8 без паники», отрицательных golden, ambiguous-family,
CLI run/output/route/verify-путей. Экспортер от актуальных Registry отсутствует.

## 10. Противоречия docs ↔ gates

1. `check-fast.ps1:5-6` исключает Web/Rust, docs/AUDIT заявляет их в fast gate.
2. CI — только root fast + standalone Parser Compose.
3. docs «682 passed» не включает runtime_gateway/converter/logicore отдельно.
4. runtime_gateway unit пишут SQLite без db-маркера и не в check-db.
5. `test_mp_acceptance` — fake-process; check-acceptance гоняет только Parser.
6. SDK/rule README описывают live smoke вне just/fast; hardcoded SDK-путь.
7. converter «полный upstream pytest» фактически skip 2 env + пустой + 7 vacuous.
8. agent_core 55 passed vs текущие 52 функции — дрейф дерева.
9. coordinated smoke хардкодит 55432/parser_test и делает drop_all.
10. rust «16 passed» vs «not run», fixtures только R030/R032.

## Unknown/unverified

- точное число expanded pytest/cargo cases;
- актуальные прохождения всех пакетов на сегодняшнем дереве;
- все live/official-SDK/Factory smoke reports (исторические ok:true);
- rustfmt/clippy (не выполнялись);
- числовые результаты runtime_gateway/converter/logicore/coordinated unit suites.
