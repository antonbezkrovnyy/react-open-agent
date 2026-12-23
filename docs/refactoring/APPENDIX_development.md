# Приложение: разработка, проверки, документы, диагностика

Read-only; единственная выполненная команда — `git status --short`. Ничего не
запускалось. `not run`/`unverified` означает отсутствие текущего доказательства.

## 1. Документированные engineering rules

| Область | Правило |
|---|---|
| Навигация | корневой AGENTS — карта правил; package docs — приоритет внутри пакета. |
| Слои | agent/entrypoints → services → {engine, storage} → domain. |
| Пакетные границы | reverse imports запрещены; Gateway — HTTP-only. |
| Error contract | catalog + recovery + bare literal теста; синхронизация consumers. |
| Вердикты/статусы | выводит код, не модель. |
| Prompt contract | один системный контракт, запрет per-RAW/vendor подгонки. |
| agent_core | только обкатанные несколькими агентами механизмы. |
| Publication | контроллер validate/save/publish + replay/read-back. |
| Runtime | известные — без LLM; authoring только для gaps + replay. |
| Live smoke | после loop/prompt/core всех consumers + разбор feedback. |
| Коммиты | lowercase/prefix, тело с фактическими проверками. |

## 2. Роли документов

| Документ | Роль / состояние |
|---|---|
| корневой AGENTS.md | навигатор; требует синхронизации с REFACTORING. |
| README.md | обзор; устаревшие Exchange claims, исторические smoke без даты. |
| RUNTIME.md | runtime-runbook; неточность «Gateway не пишет БД», примеры без Factory metadata. |
| REFACTORING.md | текущая директива read-only + clean break (untracked). |
| TEST.md / NOTES.md | пользовательские черновики/решения, не runbook. |
| Factory/MP/Rust plans | целевые/исторические планы, не доказательство реализации. |
| docs/AUDIT_2026-12-19.md | исторический источник, не текущий gate. |
| Parser docs | явные роли; AUDIT/OPEN_QUESTIONS — архивы; LESSONS — журнал. |
| Normalization docs | основные + superseded IMPLEMENTATION_PROMPT/PORTING_TASKS. |
| Taxonomy AGENTS.md | актуальный; README устарел (MP 8.0-only, migrations до 0005, нет Factory). |
| agent_core/runtime/coordinated/rule/SDK/Logicore/converter | AGENTS/README разделяют границы. |
| Web | нет package AGENTS/README. |
| Rust | нет package AGENTS/README. |
| Deploy | только Compose/SearXNG. |

## 3. Документальные противоречия (детали)

- README:86-92, agent_core/README:49-54, taxonomy AUDIT:161-164 — Exchange «не
  реализован» vs AGENTS/RUNTIME durable requirements.
- AUTONOMOUS_FACTORY_PLAN:73-77 и FACTORY_LAKEHOUSE_DECISIONS:228-236 — Factory
  research/reverse «не реализованы» vs код и smoke_factory_research_docker.
- FACTORY_LAKEHOUSE_DECISIONS:24-35 Core v2 «стабилен» vs AUTONOMOUS_FACTORY_PLAN
  «реализован, но не принят».
- Gateway README/RUNTIME «не пишет БД» vs runtime_gateway_runs/stage_runs.
- .env.example RUNTIME_STATE_DATABASE_URL vs compose только RUNTIME_DATABASE_URL.
- ERROR_HANDLING общие правила оформлены как parser-only; N дублирует; T нет файла.
- Normalization error gate self-referential через fixtures/error_codes.json.
- AUDIT fast gate включает frontend/Rust vs текущий check-fast исключает.
- старые smoke trace truncation vs новая retention policy.
- coordinated AGENTS запрет latest-selection vs finalize_rubackup_agent_payloads.py.

## 4. Матрица проверок (все not run)

| Проверка | Охват | Ограничения |
|---|---|---|
| Ruff | 10 пакетов `ruff check src` | root fast не lintит tests; правила ограничены; converter только E9. |
| Pyright | 8 пакетов | basic, только src, tests excluded; agent_core/converter/Web/Rust нет; P/N just test не вызывают. |
| import-linter | P4/N5/T4/O3/C1/L3 | Gateway/core/SDK/converter/Web нет; слои неполностью форсируются. |
| Domain docs | P/N/T/O | module lists неполны. |
| Error codes | P/N/T/O | warning-only missing literals; self-referential N; scanner shapes неполны. |
| Root fast pytest | P `not db and not acceptance -n2`; N `not db -n2`; T `not db`; остальные `pytest -q` | P conftest при импорте может создать test DB. |
| Parser just | test с DB, test-fast, db, acceptance, characterization | just all без acceptance; just test без Pyright. |
| Normalization just | test/test-fast/db/characterization/types | live/acceptance вне routine. |
| Taxonomy just | test non-DB; db отдельно | DB guard слабее docstring. |
| Root DB | Alembic 3 пакетов в parser_test; P xdist2, N/T последовательно | destructive, без dump/archive; продолжает после failed. |
| Root acceptance | только Parser -m acceptance native+lexical | не N replay, не T/Factory/Logicore. |
| Pre-commit/pre-push | только P/N/Web: Ruff check/format + pytest -q | format меняет файлы; pre-push может запустить всё. |
| GitHub Actions | root fast Windows + standalone Parser Compose Ubuntu | нет DB/acceptance/SDK/smoke/Web/Rust. |

## 5. Characterization/golden overwrite

- Parser: runtime characterization + prompt goldens; PARSER_WRITE_PROMPT_GOLDENS=1;
  characterization_support.py перезаписывает runtime/tools goldens.
- Normalization: engine/prompt goldens; NORMALIZATION_WRITE_ENGINE_GOLDENS=1,
  NORMALIZATION_WRITE_PROMPT_GOLDENS=1.
- Rule Orchestration: byte-stable bundle + MP formula golden.
- Все overwrite — not run, требуют отдельного разрешения.

## 6. Live/Docker/SDK evidence (историческое, не текущее)

| Контур | Исторический результат | Статические риски |
|---|---|---|
| smoke_docker | docker_smoke.report ok:true | up без --build; fixed report; down -v. |
| smoke_authoring_docker | 2f89ac... feedback 0 | live LLM; удаляет report/log на старте; down -v. |
| smoke_factory_docker | ok:true release 1 | up --build; fixed report; down -v. |
| smoke_factory_runtime_docker | archive/Core/Iceberg/Polaris ok | up --build; логи только на CalledProcessError; down -v. |
| smoke_factory_research_docker | ok:true (противоречит plan) | live LLM; partial удаляется; stale final ok может остаться. |
| Logicore smoke | synthetic ok:true | seed в Taxonomy; перезаписывает 3 report; down -v. |
| official SDK | report ok/graph/replay | unit FakeRunner; hardcoded путь; external_acceptance=not_run. |
| Coordinated live | d075... Native 6/6, MP pending | hardcoded SDK; drop_all; удаляет SQLite/report. |

## 7. Destructive/overwrite inventory

- Все smoke `down -v --remove-orphans` в dedicated project; exploratory
  second-family делит project с Factory research.
- Parser/Normalization smoke drop_all + удаляют alembic_version + traces; N
  перезаписывает reports.
- Taxonomy smoke удаляет SQLite/trace/report.
- MP SDK smoke удаляет SQLite, drop P+Normalization, traces, reports.
- converter fixture пишет fixed tmp/_test_results; tools вызывают rustc/checker.
- `docker image rm`/prune не найдено; image IDs/digests не сохраняются.
- Parser/Normalization just down без -v; db-setup только create parser_test.
- Root Compose использует mutable *:local images.

## 8. Diagnostic ownership и retention

- Gateway runs/stages: нет retention-функции.
- Parser traces: 5 succeeded + 5 failed; Dream artifacts 5+5+pinned; analysis
  runs/findings.
- N traces/analysis: 5 per status; Dream artifacts 5+5.
- T traces/analysis: 5 per status; Factory /v1/analysis/* → 409.
- MP XP: Taxonomy-owned; Gateway proxy/download.
- Factory archive/Core/projections: retention/hot/promoted отложены; TTL отсутствует.
- Reports/traces в tmp/ gitignored; fixed paths, нет run-specific retention.

Риск: `prune_traces` всех трёх удаляет running rows; финализация одного run может
удалить параллельный running trace другого. Теста конкурентного running нет.

## 9. «Read-only» не всегда означает без writes

- authoring=never сохраняет Gateway audit; persist=runtime/materialize=auto пишут
  data plane; analysis пишет собственные runs/findings; RunStore.get_run через
  session_scope может вызвать ensure_schema/миграцию даже на GET.

## 10. Чего не хватает для неразрушающего аудита

- фактического census живых Docker/БД ресурсов;
- проверенной архивации (logical dump + restore + manifest + read-back);
- уникальных run resources;
- failure-preserving cleanup;
- защиты DB gates (Taxonomy без имени БД; root продолжает после failed);
- execution manifests (commit/image/run/time) и честного статуса;
- progress/duration gates;
- разделения common/Native/MP/reference suites;
- отдельных CI jobs DB/Docker/live/SDK;
- полного документального/test-file census (теперь закрыт приложениями).
