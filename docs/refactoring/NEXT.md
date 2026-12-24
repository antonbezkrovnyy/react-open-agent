# Следующий шаг (handoff)

Короткая справка, чтобы новая сессия сразу поняла, где мы и что делать дальше.

## Где что лежит

- `REFACTORING.md` — постановка (clean break, критерии, порядок).
- `docs/refactoring/INVENTORY.md` — факты о текущем коде (+ приложения APPENDIX_*).
- `docs/refactoring/DECISIONS.md` — решения владельца; сверху простой текст, ниже D0–D20.
- `docs/refactoring/DATA_CONTRACTS.md` — **обязательная к review карта сквозных Pydantic models**, их reuse
  между tool/HTTP/runtime/storage и подтверждённый пробел semantic requirement intent.
- `docs/refactoring/PROGRESS.md` — журнал выполненных шагов.
- `docs/refactoring/PLAN-legacy-removal.md` — план удаления legacy и статус.
- `docs/refactoring/PLAN-tool-schema-visibility.md` — **P1 cross-agent audit** typed model-facing schemas;
  обязателен к завершению перед новым циклом live retries.
- `docs/refactoring/PLAN-stabilization.md` — **обязательный этап перед коммитом текущего diff**: системные
  error classes, P0/P1 gates и малые коммиты по владению. Выполняется до новых live runs и до S10.
- `docs/refactoring/PLAN-live-preflight.md` — сквозной preflight research/publication/replay/persistence;
  новый live только после всех deterministic checks.

## Что уже сделано на `main` (базовый `754c4a1` запушен; текущий срез ещё не коммичен)

1. Web, Coordinated Workflow, Rule Orchestration и Rust crate заархивированы и
   удалены из активного дерева; coordinated-швы убраны из всех трёх агентов.
2. S1/S2: безопасная retention-политика проверок и 9 behavioral baseline tests.
3. S6 (Taxonomy): `RuntimeMpTaxonomy` / `RuntimeNativeTaxonomy`.
4. S6 (Normalization): `RuntimeNormalization`.
5. S6 (Parser): `RuntimeParser` вместо модульного function-фасада и отдельный
   `AuthoringParser`; мигрированы Parser и Normalization consumers.
6. S7 code завершён; S8 добавил Factory analysis, durable Taxonomy Dream и typed ingestion outbox.
   Последние проверки: Taxonomy **341 fast + 7 db + 4 baseline**, полный root fast gate зелёный.
   Полный MP live acceptance не заявлен: official `rcc`/`normalizer-cli` отсутствуют; smoke теперь
   делает fail-fast preflight. Полные факты и предупреждения — `PROGRESS.md`.

## Решения, которые уже приняты владельцем

Полный реестр — `DECISIONS.md` (D0–D20). Ключевое:

- Главный режим — Native; MP — только по запросу, reference обе версии (8.0/28.0).
- LLM/агенты только для неизвестных форматов; известное — без LLM.
- Провайдер: Neuraldeep Qwen ∞ XL (138k/16k); наблюдаемые limits 30 RPM/3 inflight; embeddings Qwen3-Embedding-4B (2560-dim).
- Authoring сначала использует `noreason`; после model-side failure reasoning включается только у нужного агента
  через `*_AGENT_ENV_FILE`, без смены gates или ослабления validation.
- Все normalized values в Native — event data; отдельной metadata-секции нет. Identifiers сохраняются с lineage
  либо доказывается exact duplicate, а не списываются как выдуманная metadata. Partial transform не считается полным
  покрытием capture: полный источник сохраняется отдельным direct-capture правилом вместе со значимыми компонентами.
- Web и `rust_log_data_plane` удалены/архивируются (Rust — отдельный трек `AUTONOMOUS_RUST_DATA_PLANE_PLAN.md`).
- Coordinated — заархивировать/удалить; вместо него х2 по агентам и СУБД (отдельная СУБД на режим).
- Logicore Export — сохранить (вторая по важности фича).
- Общая механика (requirements/feedback/dream/LLM-контур/ошибки) → agent_core; домен остаётся независимым.
- Разделить явно runtime (выполнить) и authoring (исследовать); переименовать сервисы.
- pyright ужесточить (не mypy); целевая система тестов + явный infra/opt-in.

## Что делать дальше

1. **S6 закрыт:** runtime/authoring services, `map_normalized`/`map_raw`, все
   authoring controllers, dual-mode Taxonomy CLI и D1a/D1b/D1c реализованы и проверены.
2. **S7 code и S8 завершены:** общие requirements/loop/checkpoint/model/runtime ID, Taxonomy Dream/
   Outbox и Factory analysis внедрены. Live loops выполнены на Qwen, но полный MP success требует
   предоставленного official SDK; отсутствие `MP_SIEM_SDK_NORMALIZER_CLI` зафиксировано как limitation.
   Старые hardcoded drop-schema scripts не использовать; run-specific traces/reports сохраняются.
3. **P0 выполнен:** run `p0-20261223T225937Z` содержит restore-checked PostgreSQL/
   SQLite archives и manifest. S5/S13 разблокированы; destructive операции всё равно
   только отдельными срезами и после проверки manifest.
4. **S5 закрыт:** alias isolation, explicit MP reference, mode-scoped resources, обязательные DSN и
   PostgreSQL-only Gateway/Normalization/Taxonomy подтверждены полным root fast/DB. **S9 Logicore тоже
   завершён**. Следующий основной срез — S10 (единый ERROR_CATALOG/error handling), затем S11/S12.
   Сначала завершена `PLAN-stabilization.md`: runtime coverage, единый semantic proof, winning finalization,
   evidence context, typed DTO behavior, trace/log lifecycle и Gateway failure gates. Полные **Normalization 323**,
   **Taxonomy 198 fast + 165 DB**, **Gateway 44** и root fast зелёные. Изменения разбиваются на малые коммиты;
   затем один fresh Native live с полным semantic review. Native acceptance и MP acceptance не заявлены.
5. **P1.8 и D20 реализованы и проверены deterministic suites, но Native acceptance не пройден.** Fresh live
   `e6e1cff3` показал корректный typed domain payload и правильный rejection неполного candidate: Normalization создала
   `severity_label="info"`, но оставила `severity.allowed_values=null`. Первый bundle завершился
   `requirement_readback_required` до follow-up P1.8 и Factory publication. Следующий разбор обязан адресовать класс
   incomplete bundled authoring, а не менять data contracts снова; blind live retries запрещены. S10 начинается после
   доказанного Native acceptance.

## Правила работы (из корня)

- Сначала читать AGENTS.md корня и пакета, в котором правим.
- Один вертикальный срез за раз; коммиты lowercase+префикс, тело — что реально прогнано.
- Не запускать destructive DB/Docker без разрешения владельца.
- Каждое решение сразу в `DECISIONS.md`, выполненное — в `PROGRESS.md`.
