# Рефакторинг: текущий статус и следующий шаг

Единая точка входа. Здесь только актуальное состояние; `PROGRESS.md` — хронология и evidence,
`DECISIONS.md` — решения владельца, `DATA_CONTRACTS.md` — действующие контракты,
`PLAN-slices.md` — временная подробная спецификация незавершённых срезов.

## Активная программа

Постановка текущей программы — `GOAL.md` в корне репо: унификация конфигурации в
`agent_core`, явное кодовое разделение native и MP, параллельная native-верификация
всех 10 корпусов `test_data/`, рабочий параллельный конвейер (включая параллелизм
внутри одного файла), Temporal ADR.

План и декомпозиция — `PLAN-config-native-parallel.md` (по четырём read-only аудитам
2026-12-27). Автономные решения по умолчанию — `DECISIONS.md` (D-P1…D-P7).

**Статус программы (2026-12-28):** цели 1, 2, 4, 5 закрыты; **T3.3 закрыт** — полный
детерминированный replay cisco: 1763/1763 строк, 0 расхождений (final6; цепочка: фикс
coverer-маршрутизации runner → финальные проходы, см. PROGRESS); T3.4 — edr_av blocked
(стены CEF), остальные файлы не завершены (wave-2 остановлена владельцем, журналы для
resume); T3.5 — done. Числа и evidence — `PROGRESS.md` (записи 2026-12-27/28), дизайн
параллельного конвейера с числами живых прогонов — `PARALLEL_PIPELINE_DESIGN.md`,
Temporal ADR — `ADR-temporal.md`.

## Сделано

| Срез | Результат и доказательство |
|---|---|
| P0 — архивация диагностики | Restore/read-back проверен; manifest `p0-20261223T225937Z` в `Temp/opencode`. Ограничение образов явно зафиксировано. |
| S2 — behavioral baseline | Девять baseline-тестов для Parser/Normalization/Taxonomy. Запуск из каждого пакета: `uv run pytest -m baseline -q`. |
| S3 — Coordinated/Rule Orchestration | Пакеты удалены из активного дерева; исходники сохранены в `archives/coordinated_workflow-2026-12-23.tar.gz` и `archives/rule_orchestration-2026-12-23.tar.gz`. Текущие копии побайтово совпадали с архивами перед удалением. |
| S4 — Rust crate | Архивирован в `archives/rust_log_data_plane-2026-12-23.tar.gz`; отдельный Rust-трек не входит в текущий рефакторинг. |
| S5/S6/S7/S8/S9 | Mode-scoped PostgreSQL/config, Runtime/Authoring, общее ядро, Dream/Outbox/Factory analysis и Logicore readiness/versioning реализованы. Saturn replay/Logicore import и полный MP acceptance отдельно не заявляются. |
| S10 — ERROR_CATALOG/error handling | Каталоги и behavioral emitters покрыты во всех агентах без self-referential fixtures; shared recovery/ErrorSpec, dynamic literals, requirement guards, trace filtering и operational middleware regressions реализованы. Коммиты `1fa8132`…`71ddcb5`. |
| S11 — классификация тестов | Независимые common/Native/MP/reference/cross-agent suites с маркерами, отдельными процессами/env/resources и командами `check-native.ps1`, `check-mp.ps1`, `check-reference.ps1`, `check-cross-agent.ps1`. |
| Native Cisco acceptance | **11 parser IDs / 1752 строки**, Parser release 1, Normalization release 12, Factory release 55. Authoring и second pass — 1752/1752; fresh-process replay и archive/Core persistence — тоже 1752/1752. Open feedback — 0. |
| Предварительные проверки | Common fast **207 Parser + 153 Normalization + 17 Taxonomy**; Native **3 + 2 + 129**, MP **7 + 4 + 19**, reference **96 + 102**, cross-agent **1 + 1 + 44 + 2**. Common DB **82 + 191 + 26**. Полный отчёт — `PROGRESS.md`. |

Native evidence (не удалять эти run-specific artifacts, они игнорируются git):

- `src/taxonomy_agent/tmp/native-cisco-ipssi-scoped/manifest.json`
- `src/taxonomy_agent/tmp/native-cisco-restart-persistence/manifest.json`
- `src/taxonomy_agent/tmp/native-cisco-final-semantic-review.json` — **32658 captures**, **30867 normalized values**,
  **47718 lineage entries**, ошибок 0.

## В работе

| Срез | Фактическое состояние | Ближайший шаг |
|---|---|---|
| Программа GOAL.md | Read-only аудит (4 аудита) и план `PLAN-config-native-parallel.md` готовы; T1 (конфигурация) и T2 (режимы) в реализации. | T1.1–T1.7 конфигурация, T2.1–T2.6 границы режимов, затем runner и корпусы. |
| S1 — безопасность/retention | Run-specific resources, infra markers и running-trace preservation реализованы. Остались Iceberg snapshot lifecycle/GC и точечная doc-проверка. | Задокументировать и проверить Iceberg lifecycle/GC, не смешивая routine checks с destructive cleanup. |
| S12 — pyright strict | S11 завершён: common/Native/MP/reference/cross-agent suites разделены и зелёные. Сейчас `basic`, tests excluded. | Перевести все Python-пакеты на `strict` + tests, дочистить аннотации и включить в `just`/`check-fast`/CI. |
| Документация | Активные документы сокращены до этого index, `DECISIONS.md`, `DATA_CONTRACTS.md`, `PROGRESS.md` и временного `PLAN-slices.md`. | Поддерживать index как единственный current-status; завершить S14 и удалить `PLAN-slices.md` из активного дерева. |

## Не сделано

| Срез | Что осталось |
|---|---|
| S13 — legacy/backfill removal | Кандидатный consumer-by-consumer cleanup: Normalization legacy readers, mirrored single-capability fields, Factory Core v1 и migration squash/read-back. P0 разблокирует destructive работу. |
| S14 — финальная документация и приёмка | Все 17 критериев, включая Docker/DB smoke, representative before/after, фактические agent results и ссылки на traces/findings. Native Cisco закрывает только часть матрицы. |
| MP acceptance | Требуются официальные Linux `rcc` и `normalizer-cli`. Не выдумывать без SDK; это внешний blocker, а не Native failure. |

## Остановлено или устарело — и почему

| Что остановлено | Причина и где искать теперь |
|---|---|
| `docs/refactoring/GOAL.md` (старый) | Native goal завершён; результат и ссылки перенесены в этот index и `PROGRESS.md`. Актуальная программа — `GOAL.md` в корне репо. |
| `NEXT.md` | Противоречивый дублирующий handoff; заменён этим index. |
| `BASELINE.md` | Команда и ограничения перенесены в разделы «Сделано» и «Проверки». |
| `PLAN-stabilization.md` | Его P0/P1 stabilization завершены последующим Native acceptance. |
| `PLAN-tool-schema-visibility.md` | Typed OpenAI schemas и live authoring/replay/zero-feedback доказаны. |
| `PLAN-live-preflight.md` | Authoring/replay/restart/persistence выполнены на полном Cisco corpus. |
| `PLAN-legacy-removal.md` | Завершённые bridge-части устарели; остаток относится к S13. |
| `INVENTORY.md` и `APPENDIX_*.md` | Исторические снимки, не текущая архитектура: Coordinated/Rust удалены, Dream/Factory analysis и Cisco acceptance появились. История сохранена в git. |
| `REFACTORING.md`, `FACTORY_LAKEHOUSE_DECISIONS.md`, `AUTONOMOUS_FACTORY_PLAN.md` | Старые roadmap/решения и статусы; действующие инварианты перенесены в `DECISIONS.md` и `DATA_CONTRACTS.md`, acceptance — в `PLAN-slices.md` и `PROGRESS.md`. |
| `MP_SIEM_GENERATION_PLAN.md` | План удалённых Rule Orchestration/Coordinated. Актуальный RuBackup AST contract — `docs/refactoring/RUBACKUP_MP_CAPABILITY.md` и Taxonomy docs. |
| `AUDIT_2026-12-19.md` | Датированный завершённый audit; сохранён в git history вместо активного reference. |
| Coordinated/Rule Orchestration | Активных consumers нет; исходники только в `archives/` и git history. |
| Полный MP live acceptance | Нет официального SDK. Native и Logicore readiness это не заменяют. |

## Проверки

```powershell
# Общий fast gate (common; Gateway выполняется только отдельно)
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-fast.ps1

# Common PostgreSQL gate
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-db.ps1

# Независимые режимы и references
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-native.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-mp.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-reference.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-cross-agent.ps1

# Полный Cisco Parser acceptance
powershell -NoProfile -ExecutionPolicy Bypass -File checks/check-acceptance.ps1

# Behavioral baseline — из каждого агента
uv run pytest -m baseline -q
```

Root fast и root DB на 2026-12-25 зелёные (common DB **82 Parser + 191 Normalization + 26 Taxonomy**; Gateway — только `check-cross-agent`); полный Cisco acceptance — **38 passed in 873.62s**.

## Активные документы

Канонические корневые документы — `AGENTS.md` и `README.md`. Runtime Guide и узкий MP AST reference —
`docs/refactoring/RUNTIME.md` и `docs/refactoring/RUBACKUP_MP_CAPABILITY.md`. Пользовательские untracked NOTES/Rust/Workbench drafts не изменялись;
`TEST.md` и `AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` перенесены сюда же без изменения содержимого.

В `docs/refactoring`:

1. **`index.md`** — единственный current-status/roadmap и handoff.
2. `DECISIONS.md` — ADR и решения владельца, без дублирования ежедневного статуса.
3. `DATA_CONTRACTS.md` — living canonical contract map.
4. `PROGRESS.md` — append-only хронология и run evidence, а не источник текущего статуса.
5. `PLAN-slices.md` — временная детальная спецификация незавершённых срезов; удалить после S14.

После S14 остаются четыре: index, DECISIONS, DATA_CONTRACTS, PROGRESS.
