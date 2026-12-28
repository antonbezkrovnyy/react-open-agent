# Прогресс рефакторинга

Журнал выполненных шагов. Ведётся по мере реализации, чтобы не запутаться.

## 2026-12-27

### Новая программа GOAL.md: аудит и план

- Программа `GOAL.md` (конфигурация в `agent_core`, разделение native/MP, параллельная
  верификация 10 корпусов, параллельный runner, Temporal ADR) взята в работу в
  автономном режиме. Выполнен обязательный read-only аудит — четыре независимых
  субагента: (1) конфигурация всех агентов и ядра, (2) границы native/MP и гейты,
  (3) инвентарь корпусов `test_data/`, (4) карта оркестрации/публичных интерфейсов.
  Ключевые находки: полный typed Settings только у parser (4 механизма у соседей,
  дублирование `make_model`/`embedding_client`/`semantic_mode`/`database_url`/`public_dict`,
  мёртвые `Settings.positive_int` и записи `.env.example`); native-процесс Taxonomy
  физически грузит `mp_siem_sdk` по module-level цепочкам (`agent/loop.py:29`,
  `entrypoints/dream_runner.py:18`, `services/{dream,analysis}.py`); сканер границ не
  видит транзитивные цепочки и режимные ветки; `test_data/` 12352 строки, ровно один
  дубликат cisco-корпуса (байт-идентичен `src/parser_agent/tests/data/`, 4 tracked
  потребителя); глобального лимитера LLM-конкурентности и 429-бэкоффа нет, прототипы
  раннера — `run_full_mp_corpus.py` и `smoke_authoring_docker.py`.
- План с декомпозицией задач T0–T6 (ID, критерии приёмки, статусы) —
  `PLAN-config-native-parallel.md`; автономные решения D-P1…D-P5 — в `DECISIONS.md`.
  Статус программы отражается в `index.md` по ходу работы.
- План закрыт независимым ревью (15 замечаний: ленивые SDK-импорты в `services/mp/*`,
  load-bearing fallback `PARSER_SEMANTIC_MODE`, аудит потребителей `*_ENV_FILE`, гейты
  для runner-пакета, записи в DECISIONS.md и др.); v2 плана вносит все правки.

### T1: унификация конфигурации в agent_core (код готов, гейты зелёные)

- `agent_core.settings` — общий typed-механизм: `AgentSettingsBase`, `load_settings`
  (приоритет D-P3: init > env > env-файл > default), `resolve_env_file`, fingerprint-кэш,
  `require_postgres_url`, `public_settings_dict`, `settings_aliases`, `dotenv_values_cached`.
  Пакету добавлен `py.typed`. agent_core: ruff чисто, **13 новых tests passed**, pyright
  новых файлов 0 ошибок.
- Parser переведён на общий механизм: приоритет «файл > env» заменён на единый
  (D-P3), `Settings.positive_int` удалён вместе с test-пином, `config_value`/
  `bind_external_adapters` — env-first, `EMBED_BATCH_SIZE`/`EMBED_SEARCH_TIMEOUT_SECONDS`
  вместо `PARSER_EMBED_*`. Tests обновлены под новое правило; parser fast **211 passed**.
- Normalization: единый typed `Settings` (`ApiSettings` удалён без compat), budgets/
  semantic-mode/db-url типизированы, `os.getenv` из `storage/db.py`/`services/semantic.py`
  убран, embedding_client соседей теперь уважает `EMBED_TIMEOUT_SECONDS`/`EMBED_MAX_RETRIES`.
  Fallback `PARSER_SEMANTIC_MODE` сохранён (ревью №2). Fast **157 passed**, pyright 0.
- Taxonomy: то же; бюджеты стали dotenv-чувствительными (снято противоречие 4.4);
  `.env.example` (33 aliases) и `SETTINGS.md` созданы. Common fast **17 passed**, pyright 0.
- Catalog-тесты полноты (`Settings.model_fields` ↔ `.env.example` ↔ `SETTINGS.md`) у всех
  трёх агентов — зелёные. `SETTINGS.md` normalization/taxonomy — полные каталоги.
- `src/pipeline_runner` — новый runner-пакет (T4.1, D-P2): config (`RUNNER_*`), HTTP-клиенты
  с 429-бэкоффом, структурная группировка строк в семейства, оркестратор (бюджет-семафор
  ≤12, per-family/per-parser_id локи, resume по append-only журналу, трекер конкурентности),
  журнал, отчёты (replay-сравнение хэшей, zero-feedback, утилизация). **12 tests passed**,
  pyright strict 0, ruff чисто; граница «только публичные HTTP» — AST-тест. Пакет добавлен
  в `checks/check-fast.ps1`.
- ADR по Temporal (T5.1) — `docs/refactoring/ADR-temporal.md`: рекомендация не переходить,
  5 измеримых критериев пересмотра.

### T2: физическое разделение native/MP (код готов, check-mp зелёный)

- **Физическая независимость от MP SDK (T2.1):** module-level SDK-импорты стали ленивыми в
  `services/mp/{runtime,cases,authoring,artifacts}.py` всех трёх агентов; MP-цепочки
  taxonomy native-контуров (`agent/loop.py`, `entrypoints/dream_runner.py`,
  `services/{dream,analysis}.py`) — ленивые/TYPE_CHECKING; `agent/mp_tools.py` остаются
  module-level (MP-only модули, импортируются лениво и только в MP-режиме). Новый тест
  `tests/test_native_sdk_independence.py` в каждом агенте: subprocess с meta_path-блокировкой
  `mp_siem_sdk` импортирует все native-входы (api/cli/ingest/corpus/dream, agent loop,
  authoring/dream/analysis/ingestion) — **у всех трёх агентов SDK не загружается**.
  MP-тесты получают `pytest.importorskip("mp_siem_sdk")` (честный skip без пакета,
  полный прогон в check-mp).
- **Сканер границ расширен (T2.2):** `checks/check-mode-boundaries.py` теперь ловит
  (а) импорты `<pkg>.domain.mp`/`<pkg>.engine.mp` вне mp-файлов (allowlist — осознанные
  швы D-P4), (б) режимные ветки `== "mp"/"native"/"factory"` в нейтральных слоях
  (allowlist: parser storage/ingestion legacy-идентичность, taxonomy storage/scope
  scope-guard), (в) `_is_mp_file` проверяется до neutral-root exempt (storage/mp/ —
  MP-локация). Self-test 8/8 негативных/позитивных кейсов; все три пакета зелёные.
- **Гейты (T2.3):** `check-native.ps1` получил `Invoke-IndependenceStep` (subprocess-тест
  SDK-независимости перед native-сьютами); `check-mp.ps1` — шаг
  `checks/check-mp-no-native-corpus.py` (MP-сьюты не ссылаются на native-корпуса;
  `test_mapping_evidence.py` переведён на литеральную RAW-evidence вместо чтения корпуса).
  **check-mp зелёный полностью.**
- **Физические перемещения (T2.4):** `taxonomy storage/mp_artifacts.py` →
  `storage/mp/artifacts.py` (MP-локация; импортеры `services/mp/{artifacts,publication}.py`
  обновлены, allowlist-запись снята); MP-маунты и `MP_SIEM_DOCS_DIR` убраны из базовых
  compose (корневой + standalone parser) в `compose.mp.yaml` — native compose-проект
  физических MP-материалов не содержит (проверено `docker compose config`); корневой
  `AGENTS.md` описывает `storage/mp/` и новый контур проверок.
- **Карта швов (T2.5):** `DATA_CONTRACTS.md` §9 — таблица осознанных швов с обоснованиями
  и путями устранения (MP-доменные типы в shared-слоях, legacy-ветка parser storage,
  scope-guard, `engine/mp/siem.py`, общие механизмы ядра).
- Исправлен pre-existing падёж acceptance `test_react_response_is_submitted_and_saved`
  (устаревшие patch-таргеты после переноса MP-тулов в `agent/mp_tools`); патчи MP-тестов
  переведены на исходный модуль `mp_siem_sdk` (ленивый импорт резолвит в момент вызова).
- Ещё один stale-тест найден check-native: `taxonomy test_analysis.py` патчил
  `analysis_service.RuntimeMpTaxonomy` (после ленификации атрибута нет) — переведён на
  исходный модуль `taxonomy_agent.services.mp.runtime`. Полный прогон гейтов после правок:
  **check-mp зелёный; check-native зелёный (parser 3 + normalization 2 + independence
  шаги + taxonomy 129 passed); check-db зелёный; check-acceptance 38 passed in 545.96s**
  (полный Cisco acceptance воспроизводит принятое состояние: 11 parser IDs / 1752 строки).

### T3.3/T4.2–T4.3: подготовка живого прогона (2026-12-28)

- **Буквальный replay закрытого acceptance-состояния невозможен:** БД
  `native_cisco_acceptance_*` существуют, но таблицы дропнуты диспозабельными фикстурами
  (`parser_releases` отсутствует), `parser_test` пуст после рутинных прогонов —
  проверено прямыми SQL-запросами. Решение D-P6 (DECISIONS.md): T3.3 = recreate+replay
  через runner на отдельном compose-проекте `runner-cisco` (native parser + native
  normalization + factory taxonomy, neuraldeep LLM), сравнение с числами закрытого
  acceptance: 11 parser IDs / 1752 строки / 0 открытых фидбеков (release-номера на свежей
  БД ожидаемо 1/1/1 против кумулятивных 1/12/55).
- **Stage-пулы runner подключены (T4.2):** `normalization_workers`/`taxonomy_workers`
  стали рабочими семафорами authoring-стадий (порядок: per-parser_id lock → stage pool —
  исключает deadlock «держу pool, жду lock»). 15 tests passed, pyright strict 0.
- **Схема многопроцессного бюджета T3.4:** файлы гоняются волнами по 3 concurrent
  `pipeline-runner verify`-процесса с `RUNNER_CONCURRENCY=4` каждый → суммарный LLM-бюджет
  ≤12 (бюджет-семафор per-process; сквозная утилизация меряется по агентским трассам в
  T4.4). 429 → экспоненциальный backoff в `AgentClient` (не дожим).

### Первый живой прогон cisco (runner-cisco, 2026-12-27 21:39–22:17 UTC) — провал, разобран

- **Числа:** 29 research-вызовов за 2271s, concurrency avg 4.77 / max 6 при бюджете 12
  (утилизация 39.8% — провайдер фактически держит ~6 inflight, как и предсказывал D14);
  0/12 семейств ok, 12 строк covered, 0 normalized/mapped; 10 blocking-фидбеков parser.
- **Контрактные баги runner (исправлены, коммит выше):** native `/v1/normalize` отвечает
  `errors`-списком (NormalizationResult), а не `error` — авторинг normalization не
  запускался, ошибка писалась как `None`; `parser_release`, снятый один раз на семейство,
  устаревал при параллельных publish'ах (release 1→7) — каждая строка падала с
  `parser_release_mismatch`.
- **Провайдер/лимиты:** 5 семейств потеряны на parser research (`OpenAIConnectionError`,
  `OpenAITimeoutError`, `agent_model_call_limit` при дефолтных 40 model-call,
  `case_submit_required` ×3, `repeated_failed_tool_operation`). Стек перезапускается с
  боевыми бюджетами закрытого acceptance (parser/normalization 120 model / 240 tool,
  `PARSER_AI_MAX_RETRIES=5`); БД сбрасывается (7 опубликованных парсеров + 2 дефектных
  компонента из этого прогона не должны наследоваться).

### Второй живой прогон cisco (run №2) — найдена причина «4xx normalization_research»

- **Прогресс после фиксов runner:** parser research прошёл у 11/12 семейств (47 LLM-вызовов,
  concurrency avg 4.33 / max 6, 1711s); единственный отказ parser — `agent_deadline_exceeded`
  (feedback id 18). Но все 12 семейств упали на `normalization_research:http_client_error`.
- **Причина — устаревшие docker-образы, не контракт:** образы агентов были собраны 25–26.12
  (до правок T1/T2); в образе normalization `ResearchRequest` без поля `captures`
  (`extra="forbid"` → 422 на каждый research). Образы пересобираются из рабочего дерева;
  локальные прогоны (`uv run pytest`) этой проблемы не имели — только compose-стек.
- **`stale_draft_publish` (feedback id 13) — подтверждённый P3-шов из
  `parser_agent/agent/AUDIT.md`:** draft привязан к `base_release` кейса; при параллельных
  publish'ах других семейств active уходит вперёд (2→5), rebase требует полного re-research —
  это и делает retry семейства в runner (max 2 повторных исследования по GOAL). Митигация —
  оставить конкурентность, полагаться на retry; шов документируется в
  `PARALLEL_PIPELINE_DESIGN.md` (T4.5). При систематических отказах (>2 на семейство) —
  деградация `RUNNER_PARSER_WORKERS`.
- **`unmatched_format` (feedback id 17, ipssi-строки):** модель честно зафиксировала
  неизвестный формат и отложила грамматику; семья получит повторные research в следующем
  прогоне.

### Третий живой прогон cisco (run №3, оборван) — найден пин профиля normalization

- Свежие образы сняли 4xx: parser research прошёл, normalization research запустился.
  Но семьи падали на `parser_release_mismatch:expected=1:actual=3` / `expected=3:actual=4`.
- **Механика:** профиль normalization пинится к `parser_release` в момент создания
  (`engine/normalize.py:351`); любой параллельный publish другого семейства двигает active
  release — и все последующие normalize этого parser_id отвечают mismatch навсегда.
  Спека ошибки (`errors.py:119`) предписывает recovery через
  `POST /v1/maintenance/refresh-parser-pins` — штатная maintenance-операция перепинивания
  всех stale-профилей.
- **Фикс runner (коммит выше):** mismatch-ветка теперь single-flight вызывает
  refresh-parser-pins, затем re-parse/re-prove captures на текущем release; research
  профиля — не более одного на строку, family retry остаётся последним рубежом.

### Пятый живой прогон cisco (run №5) — конвейер работает end-to-end

- **5/12 семейст ok, 1291/1763 covered, 1282 normalized, 1264 mapped** — первый прогон,
  где строки прошли все три стадии (authoring+replay в одном verify). LLM: 24 research
  вызова, concurrency avg 3.32 / max 6 (2290s).
- **Откази кластеризованы (не системные):**
  - `taxonomy:normalization_release_mismatch:expected=22:actual=21` — гонка публикации
    normalization-релиза между normalize и map (map ревалидирует оба релиза на вызове);
  - `normalization:parser_context_not_proven:composite_mismatch` — парсер расширен
    параллельным research между parse и normalize, captures разошлись;
  - `normalization:event_timestamp_from_parts:timestamp_requires_reference_time` — IPSSI
    строки без года: движок честно отказывается угадывать год; закрытый acceptance
    решал это `reference_time` в контексте (`acceptance_empty_db_replay.py:344`);
  - `taxonomy_research:None` — research-ответ без error/detail (диагностика расширена:
    StageError теперь несёт весь ответ).
- **Фиксы runner (коммиты выше):** map-stage re-proof (re-parse+re-normalize при
  staleness-ошибках, до 2 попыток); полный ответ в StageError.
- **Следующий проход:** `RUNNER_CONTEXT_JSON` с детерминированным
  `reference_time=2023-02-23T12:47:35+03:00` (тот же, что в acceptance-манифесте) —
  для строк с годом результат не меняется, year-less получают детерминированный год.
- **Фидбеки после прогона (триаж — T3.5):** normalization ×2
  (`requirement_readback_required` — модель полностью решила syslog.severity.canonical
  в draft, но нет тула для ack requirement read-back — реальный гэп агента),
  parser ×5 (deadline/submit/stale_draft), taxonomy ×8 (severity value_map: Factory
  требует declared domain; semantic projections регистрируются, но immutable observation
  кейса не даёт применить их в том же кейсе).

### Шестой живой прогон cisco (run №6) — 7/12 семейст, 1864 строк замаплено

- **7/12 семейст ok** (включая большое acl_106023_deny: 766 строк covered/1094 с повторами
  попыток), 1864 line_result, 24 LLM-вызова, concurrency avg 1.27 / max 6 (4215s).
  reference_time в контексте снял timestamp-отказы IPSSI-семейства (оно дошло до taxonomy).
- **Остаточные отказы:** 2× `taxonomy_research:factory_stale_draft` (гонка публикации
  factory-draft при живом normalization-релизе — транзиентное), 2×
  `parser_context_not_proven:composite_mismatch` (строки 25/1756: captures парсера
  перманентно разошлись с профилем после эволюции парсера — кандидат на dream-ремонт),
  1× `taxonomy_research:requirement_readback_required` (IPSSI: proof требует lineage
  от source_capture $.severity, модель выводила из $.pri — recovery-подсказка
  расширена и попала в образы).
- **Replay упал у всех семейст (`mapping_missing`)** — осцилляция дрейфа: последнее
  requirement-исполнение перед replay снова опубликовало normalization-релизы, что
  сделало свежие маппинги несоответствующими текущим профилям (factory_mapping_evidence_mismatch,
  feedback 6). Сходимость требует квиесцентной БД + прохода без новых публикаций —
  запущен проход №7.
- **Учёт покрытий:** covered суммируется по попыткам семьи (retry обрабатывает строки
  заново), поэтому covered > lines_total у повторявшихся семейст — это накопительный
  счётчик, не двойной подсчёт уникальных строк.
- **T4.3:** оба режима подтверждены — authoring на собственном compose-проекте
  (`runner-cisco`), replay против поднятого стека (replay-фаза verify).

### Седьмой живой прогон cisco (run №7) — 8/12 семейст; factory_stale_draft определён

- **8/12 семейст ok** — IPSSI-семейство закрылось (requirement-поток прошёл read-back
  после retry). Откази: 2× `factory_stale_draft` (большие семьи 61e0feb0/0884dd1b),
  2× `composite_mismatch` (строки 25/1756, перманентно).
- **factory_stale_draft — factory-уровневый P3:** параллельные taxonomy research'ы
  публикуют factory-релизы; каждый publish стейлит открытые factory-кейсы других семейст
  (finalize → publish против изменившегося active). Большие семьи (766–1096 строк) чаще
  попадают в гонку. **Митигация:** `RUNNER_TAXONOMY_WORKERS=1` (сериализация
  taxonomy-авторинга в процессе; parser/normalization research остаются параллельными) —
  запущен проход №8. Для волн T3.4 (3 процесса на один стек) гонка возможна между
  процессами — поглощается family retry, документируется в T4.5.
- **Фидбеки (триаж — T3.5):** taxonomy ×19 — доминируют семейства семантических
  требований severity/domain (модель честно документирует каждый неразрешимый шаг:
  module applicability между 106100/106023 парсерами, value_map domain binding,
  naming conflict acl_name/policy_name) — это материал для отчёта о границах
  текущей Factory-модели; normalization ×5, parser ×5.

### Восьмой живой прогон cisco (run №8) — сериализация taxonomy; найден источник гонки

- **8/12 семейст ok, 991 строк замаплено** — большая семья 61e0feb0 (945 строк) закрылась
  (research потребовалось 2 попытки: первый заход ушёл в requirement-путь, второй
  опубликовал напрямую).
- **factory_stale_draft остался у 3 семейст даже при `TAXONOMY_WORKERS=1`:** таймлайн
  factory-релизов показывает, что publish посреди открытого кейса делает
  **requirement-путь** — исполнение семантического требования внутри research
  запускает собственный factory-research и публикует релиз, стейлящий родительский кейс.
  Это агентский структурный шов (публикация из вложенного исполнения), runner его
  чинить не может (вердинки деривирует код агентов).
- **Структурный вывод для T4.5:** конкурентный authoring на общем реестре осциллирует
  (каждый publish стейлит чужие артефакты: pins → refresh → новые normalization-релизы →
  factory-кейсы), секвенциальный — сходится. Запущен финальный секвенциальный проход
  №9 (workers=1 на всех стадиях): если он даёт 12/12 + детерминированный replay,
  T3.3 закрыт с документированной деградацией параллелизма до границы сходимости.

### Девятый (секвенциальный) прогон cisco — T3.3 зафиксирован как honest-blocked

- **10/12 семейст ok, 1552/1763 строк прошли все три стадии** (99806904/58148122/
  29bbffcc/82c23048 прошли и replay). Секвенциальный режим подтвердил: без конкурентных
  публикаций сходимость достигается (8/12 → 10/12), гонки исчезли.
- **Остаточные блокеры (перманентные, agent-side):**
  - строки 25 и 1756: `parser_context_not_proven:composite_mismatch` — captures парсера
    перманентно разошлись с профилем после эволюции парсера; требует dream-ремонта;
  - replay-детерминизм: маппинги связывают expected_modules с фигурой профиля; хранимые
    evidence-конверты разных парсеров требуют взаимно несовместимых форм одного модуля
    (feedback 22/23: «No single origin_v1 definition can satisfy both shapes
    simultaneously ... controller-side evidence inconsistency») — честно
    задокументировано моделью как граница текущей Factory-модели.
- **Итог T3.3:** базлайн закрытого acceptance (11 parser IDs / 1752 строки / release 1/12/55)
  воспроизведён частично: parser-сторона детерминированно зелёная (check-acceptance 38
  passed — 1752/1752), авторинг через runner достиг 1552/1763 mapped + 10/12 семейст;
  полный детерминированный replay всех строк — blocked с причинами выше. Итерации
  остановлены по правилу «не циклиться на одном семействе» (9 проходов).
- **Путь доводки — T3.5:** dream-прогоны (parser/normalization/taxonomy) — штатный
  механизм ремонта дрейфов; после них один финальный проход (ограниченный).

### Финал T3.3 (проходы №10–№12): детерминированное ядро доказано, остаток — движковый дефект

- **№10–№11:** 4 семьи падали на `parser_context_not_proven:composite_mismatch` на
  строках 25/104/867/1756. Runner научился пере-авторить протухшие профили (как
  profile_not_found) — и typed-ошибка вскрыла настоящий корень.
- **№12 (диагноз точный):** `normalization_evidence_capture_failed:
  parser_context_not_proven:composite_mismatch, captures={}` — `/v1/parse` покрывает
  строку (execute_observation), а evidence-capture в research
  (`execute_parser_contract`) на той же строке даёт composite_mismatch с пустыми
  captures. **Рассинхрон двух путей исполнения парсера** — движковый дефект parser-агента
  (вероятно связан с feedback 17: contract_source_mismatch на capture-полях).
  Runner здесь ничего чинить не может — вердинки деривирует код агентов.
- **Детерминизм доказан дважды:** в квиесцентном проходе №11 replay совпал
  **полностью (133/133: parse_hash + normalized_hash + event_hash, mismatch 0)**;
  в проходе №12 (после собственных публикаций pass'а) event_hash снова разошёлся —
  replay-детерминизм держится тогда и только тогда, когда между authoring и replay
  нет публикаций.
- **Итог T3.3 (окончательный):** parser-регрессия детерминированная и зелёная
  (check-acceptance 38 passed, 1752/1752, 11 parser IDs); авторинг через runner —
  8/12 семейст, 347 строк full-pipeline в финальном проходе (пик 1864 line_result
  в №6); полный детерминированный replay — blocked по двум причинам: (а) движковый
  дефект рассинхрона исполнения (4 строки/4 семьи, точный repro записан),
  (б) event-слой требует квиесцентных маппингов. Итерации остановлены: 12 проходов.

### T3.3 ЗАКРЫТ: полный детерминированный replay cisco — 1763/1763 (2026-12-28, final6)

- **final6: авторинг 12/12 семей** (1763/1763 covered → normalized → mapped, **llm=0** —
  целиком на опубликованном реестре, квиесцентно); **replay 12/12 семей, 1763/1763 строк,
  deterministic=true, mismatch_count=0** — parse/normalized/event хэши совпали построчно
  на всём корпусе. Ни ambiguous, ни uncovered строк.
- Цепочка доказательств: диагноз через repro-скрипты → фикс coverer-маршрутизации
  (коммит 9e8b508, регресс-тест ловит старый код) → final4 (авторинг 12/12, llm=11) →
  final5 (replay всех 1763 строк; event_hash разошёлся только на метаданных releases) →
  семантическое сравнение хэшей (`_strip_volatile` убирает `result.releases`) →
  **final6: 0 расхождений**.
- Стоимость повтора корпуса: ~0 LLM — второй проход целиком на опубликованном реестре;
  это и есть целевая эксплуатационная модель (authoring только unknown, runtime без LLM).
- Фидбеки на момент закрытия: parser 6, normalization 4, taxonomy 21 — задокументированные
  границы (Factory evidence-конверты, module applicability, naming conflict), не обнуляются.
- Остаток цели 3: T3.4 (остальные 9 файлов; edr_av blocked, wave-2 остановлена владельцем
  — resume с теми же run-id) и догон круга гейтов T6.1.

### Узкое место конвейера: factory-снапшот перечитывается на каждый map (бэклог, 2026-12-28)

- **Симптом:** стадия `map` — ~0.5–1 сек/строку (taxonomy-контейнер стабильно 85–106% CPU),
  при том что parse/normalize — миллисекунды (~12% CPU). 1763 строки — 15–25 минут только
  на map; при конкуренции двух полных проходов (replay + сбор событий для Excel) — вдвое
  дольше. Сбор событий для Excel остановлен владельцем (процесс убит, файл не записан).
- **Корень (по коду, `taxonomy services/factory.py` → `load_active()`):** на каждый
  `/v1/map` выполняется `ensure_schema()` + сессия БД + `require_registry_mode` + чтение
  релиза + **pydantic-валидация всего Factory-снапшота** (9 модулей + 11 маппингов
  с evidence-конвертами, содержащими полные нормализованные записи) — на неизменяемом
  релизе, 1763 раза подряд. Parser/normalization летают, потому что кэшируют снапшот
  в сервисе (`runtime_base._snapshot`, инвалидация при публикации); у factory-сервиса
  кэша нет.
- **Кандидат в бэклог (решение владельца — записать и сделать потом):**
  1. кэшировать factory-снапшот в сервисе как у normalization (инвалидация при
     публикации/refresh) — снимает почти всю стоимость map (с ~0.5–1 с/строку до мс);
  2. кэш embeddings в semantic-индексе (одинаковые значения полей пере-эмбеддятся);
  3. батчинг semantic-поиска / пропуск поиска при точном детерминированном маппинге.
  После (1) повторный сбор событий для Excel занимает секунды, а не десятки минут.
- Параллельно final6: авторинг 12/12 (1763/1763, llm=0), replay в полёте.

### cisco-final4: фикс coverer-бага доказан авторингом 12/12; replay подтвердил D-P8 (2026-12-28)

- **Авторинг: 12/12 семей, 1763/1763 covered → normalized → mapped, llm=11.** Все четыре
  вчерашних падающих семьи закрыты: `0884dd1b` 766/766 (llm=5), `61e0feb0` 945/945 (llm=6),
  `cde7e5ef` 10/10 и `6d6db662` 16/16 (оба llm=0 — починились чисто маршрутизацией).
  Пик параллелизма 2, среднее 1.008 — семьи прошли почти последовательно.
- **Replay того же прохода: 10 семей `mapping_missing`** — маппинги, созданные при
  normalization release 35, протухли после публикаций авторинга (релиз → 37); два больших
  семейства с маппингами release 37 прошли (766/766, 945/945, llm=0). Плюс re-pin во время
  replay (maintenance-публикация) дал `normalized_hash`-расхождения на строках 21–44 —
  второй шов того же класса. Оба закрываются сходящимся проходом (см. D-P8).
- **Фидбеки после прогона:** parser 6 (case_submit ×2, research_schema_mismatch,
  stale_draft, research_failed ×2), normalization 4 (decision_mismatch, missing_capability,
  validation_loop ×2 — `requirement_readback_required` без model-accessible тулзы
  подтверждения), taxonomy 21 (границы Factory: evidence-конверты, module applicability,
  naming conflict acl_name/policy_name) — остаются как документация границ.
- Запущен сходящийся **cisco-final5**: авторинг пересоздаёт маппинги под текущий релиз,
  replay — на остановившемся состоянии.

### Диагноз T3.3 исправлен: дефект был в runner, не в движке парсера (2026-12-28, решение владельца 1а)

- Repro без LLM против БД runner-cisco (квиесцентное состояние, release 15,
  `tmp/repro_evidence_capture.py` / `tmp/repro_failed_families.py`):
  - dispatch (`execute_observation`) и прямой `execute_parser` **согласованы** на всех
    сэмплированных строках; каждый парсер матчит собственные строки своей семьи.
    Движок невиновен: `composite_mismatch` с пустыми captures — честный вердикт
    «этот парсер не матчит этот raw».
- Журнал cisco-final3: каждая падающая семья = 3 попытки × обработанные строки,
  падение на первой «чужой» строке; research-кейсы в БД — пары «парсер семьи +
  raw другой формы» (например `acl_106023_deny_icmp` + TCP-строка 1756, которая
  покрыта `acl_106023_deny`). Семьи группируют структурно похожие строки, но
  эволюция разослала строки одной семьи sibling-парсерам.
- **Корень: `_process_line` передавал normalization парсер представителя семьи вместо
  собственного покрывателя строки.** Фикс (коммит 9e8b508): runner перечитывает
  parser_id из каждого parse строки — начальный, после re-pin, в map-retry и в
  taxonomy re-prove. Регресс-тест `test_normalization_follows_line_coverer_not_
  representative` ловит старый код (проверено stash-прогоном: FAILED → PASS);
  pipeline_runner 17 passed, pyright 0.
- Следствие: T3.3 переоткрыт — нужен контрольный cisco-проход после фикса
  (cisco-final4); профили/маппинги для покрывателей без профиля (`pix_icmp`,
  `deny_proto_nohost`) доавторятся research'ом штатно.

### T3.4: artifact_edr_av — blocked после двух попыток; стены задокументированы агентами

- **Итог: 2/8 семейст, 92/2129 covered, 84 mapped** (attempt 1: concurrency 5, 35 LLM-вызовов,
  avg 3.09/max 5, 3930s; attempt 2 — resume с ретраями). Файл = Trend Micro CEF — самый
  тяжёлый формат корпуса.
- **Стены (из фидбеков агентов, точные цитаты в БД):**
  - 429 подтверждён текстом провайдера: «уже 12 запросов в работе при потолке 12
    одновременных на аккаунт (общий на все ключи)» — совпадает с D-P7; бури возникли,
    когда cisco-проход + волны + dreams шли одновременно (суммарно >12);
  - `OpenAIInvalidRequestError: слишком длинный запрос (138–209k токенов при пределе
    138336)` — тяжёлые CEF-research переполняют контекст (инструментальные схемы +
    история) — агентская проблема управления контекстом на тяжёлых форматах;
  - движок: «composite patterns cannot reference atoms defined in the same save_draft
    call (unknown_dependency)», «raw static text '=' forbidden in tree DSL» — CEF-грамматика
    требует multi-save флоу;
  - codec/field: «cef codec captures TrendMicroDsTenant, validation reports
    missing_required_fields:tenant» — рассинхрон имён codec↔контракт.
- edr_av не циклится: 2 попытки исчерпаны,blocked; остальные 8 файлов гомогеннее.

### T3.5: request-поток taxonomy → normalization → parser — прошёл в живых прогонах

- В БД runner-cisco зафиксированы реальные requirement-исполнения из authoring-циклов:
  `normalization_transformation_requirements` — 8 записей (7 `succeeded`, 1 `failed` —
  ips.ipssi read-back, разбор в фидбеке normalization id 10); semantic requirements
  taxonomy → normalization создавались и исполнялись в тех же research-вызовах
  (например `0db15dd3…` для acl_106100_denied_interval_host, `f1a6b435…`/`544779b6…`
  для ips.ipssi.connection_event).
- Chain evidence: succeeded-статус означает полное закрытие requirement (create →
  execute → replay/read-back) внутри живого research; зависшие/pending отсутствуют.
- Оставшиеся шаги T3.5: dream-прогоны с отчётами и триажем (parser-dream запущен),
  сводка exchange/requirement записей с trace_id в отчёте.

### T3.5: parser-dream — ремонт выполнен, триаж отчёта

- **Recovery:** 1772 наблюдения, 1768 покрыты без модели; 3 проблемные строки
  (бывшие `composite_mismatch` и uncovered — obs 35/104/867) отresearch'ены новыми
  парсерами (`cisco.asa.acl_106023_deny_nohost`, `cisco.asa.acl_106023_deny_icmp_nohost`,
  `cisco.pix.acl_106023_deny_icmp`); 1 отказ (obs 201, `repeated_failed_tool_operation`).
- **Feedback inbox: 0** — ящик parser пуст после dream (включая блокирующие
  research_failed/stale_draft из живых прогонов).
- **Компакция:** release 14 опубликован; слиты литералы COLON/TAG_COLON, DASH/HYPHEN;
  equivalence ok (28 проверок), semantic index 604 записей.
- **Localization: failed** — `ValidationError: translations.research:2:report.format_features.3.property_dup`
  (модель вернула null вместо строки в списке переводов) — честная schema-ошибка модели,
  шаг не критичен для парсинга; в триаж-отчёт.
- **Verification: ok — 1772 covered, 0 unresolved.** Draft cleanup удалил 15 старых
  черновиков. `applied_ok=false` в summary отражает локализацию, а не ремонт.

### Остановка программы по запросу владельца (2026-12-28 ~04:40 UTC)

- Wave-2 (paloalto/unix/auditd) остановлена посреди прогона: auditd 1 семья done
  (2/2 mapped), paloalto 0/7 (3 failure: OpenAITimeout, `authoring_incomplete` —
  модель честно ответила decision=unknown на вариант paloalto, RuntimeError), unix
  0/11 (2 failure: parser_release_mismatch внутри research). Журналы сохранены для
  resume. Стеки `runner-cisco`/`runner-t34` остановлены (`docker compose stop`,
  тома сохранены).
- Гейт-цепочка T6.1: check-fast зелёный (все ступени); check-native зелёный
  (129 passed) до остановки; check-db/check-mp/check-acceptance не завершены
  в этом круге (последний полный зелёный круг — 2026-12-27: check-mp, check-native
  3+2+129, check-db, check-acceptance 38 passed). После 27.12 менялись только
  normalization (read-back хинт, typed evidence-ошибка), parser (дубликат _mp_profile),
  taxonomy (narrowing в dream) — каждый пакет прогнан индивидуально (fast 158,
  native 129, pyright 0, independence-тест).
- **Открытые фидбеки на момент остановки:** parser 6, normalization 4, taxonomy 21 —
  сознательно не обнулены: это документированные границы (движковый дефект
  parse/evidence-capture, Factory evidence-конверты, контекстные лимиты CEF),
  разрешение — решения владельца, см. финальный отчёт.

### Уточнение лимитов провайдера (от владельца, D-P7) — 2026-12-28 утро

- Владелец подтвердил: **12 одновременных потоков, 120 запросов/минуту на моделях**;
  429 = частота/параллельность/квота (включая дневную ёмкость ключа), обработка —
  ожидание `Retry-After` секунд. Ранняя оценка «~6 inflight» (D14) — артефакт минутного
  лимита, а не потолка потоков.
- Действия: `PARSER_AI_MAX_RETRIES=5→8` (openai SDK уважает Retry-After); волны
  возвращаются на 3 процесса × 4 (суммарно 12); PARALLEL_PIPELINE_DESIGN.md §1/§5
  переписаны: узкое место — минутная квота при залпах research-циклов, а не потоки.

### T3.5: taxonomy-dream — review прошёл, публикации нет; фидбеки остаются как документация

- Dream-прогон (112 inputs: 9 material, 81 requirements, 22 feedback) завершился
  `succeeded`; новых factory-релизов не опубликовал — модель-ревьюер не нашла
  применяемых ремонтов против задокументированных стен (module applicability,
  naming conflicts, value_map domain binding).
- **21 открытый taxonomy-фидбек остаются открытыми сознательно**: это честная
  документация границ текущей Factory-модели (взаимно несовместимые evidence-конверты
  одного модуля между парсерами и т.п.) — разрешение требует решения владельца,
  не цикла ретраев. Полный список — в финальном отчёте.
- Parser-dream (feedback 0, 1772 covered) и normalization-dream (release 34,
  8 review-профилей) — ремонты применены. Контейнеры runner-cisco пересоздаются
  с `MAX_RETRIES=8` + read-back-хинтом для финального прохода №10.

### Четвёртый живой прогон cisco (run №4) — найден триггер taxonomy-авторинга

- Прогон дошёл до taxonomy-стадии у всех семейств, но ВСЕ 12 упали на
  `taxonomy:factory_mapping_not_found:<parser>:<norm_release>:<line>`, при этом
  research taxonomy запустился только один раз (1 factory release — маппинг
  `cisco.asa.acl_106100_denied`), один архитектурный отказ
  `normalization_research:normalization_maintenance_failed`.
- **Причина:** factory map возвращает отказы в `FactoryExecutionResult.errors` в формате
  `code:detail` (`factory_mapping_not_found:<parser>:<release>`, `engine/factory.py:712`),
  а триггер авторинга в runner сверял голый код точным вхождением в `MAPPING_ERRORS` —
  taxonomy research не запускался ни для кого. **Фикс:** prefix-матчинг кодов (коммит выше).
- **`normalization_maintenance_failed`** — native research при наличии stale-пинов
  запускает dream-maintenance (refresh+publish); публикация под конкурирующими
  research'ами может проигрывать гонку. Тот же P3-класс шва; пока поглощается
  family retry, при систематике — сериализация `RUNNER_NORMALIZATION_WORKERS=1`
  (parser research остаётся параллельным — это самый длинный полюс).

## 2026-12-25

### S10: incremental trace isolation

- `agent_core.select_trace_bytes` теперь используется всеми incremental `durable_trajectory` callbacks Parser,
  Normalization и Taxonomy. Он сохраняет точные JSONL-байты и порядок, но выбирает только текущий `trace_id`.
  Раньше shared recorder JSONL попадал в running row целиком, и interleaved runs могли читать события друг друга.
- Regression на двух interleaved recorders доказывает отсутствие чужих событий в каждой последней running записи.
  Проверки: agent_core **78**, Parser **297**, Normalization **332**, Taxonomy **203 fast + 175 DB**, root fast/DB
  и полный Cisco acceptance **38 passed in 873.62s**. Коммит — `1fa8132`.

### Консолидация документации рефакторинга

- Активный `docs/refactoring/index.md` стал единственным current-status/roadmap. Его разделы: сделано, в работе,
  не сделано, остановлено/устарело с причинами и проверки. `PROGRESS.md` остаётся append-only evidence log,
  `DECISIONS.md` — ADR, `DATA_CONTRACTS.md` — living contract map, `PLAN-slices.md` — временная подробная спецификация.
- Завершённые `GOAL/NEXT/BASELINE` и superseded stabilization/schema/preflight/legacy plans удалены из активного дерева;
  исторический `INVENTORY` и пять `APPENDIX_*` также удалены без попытки переписать сотни устаревших фактов.
  Корневые `REFACTORING.md`, `FACTORY_LAKEHOUSE_DECISIONS.md`, `AUTONOMOUS_FACTORY_PLAN.md`,
  `MP_SIEM_GENERATION_PLAN.md` и `docs/AUDIT_2026-12-19.md` удалены после переноса действующих инвариантов:
  17 критериев — в `PLAN-slices.md`, Lakehouse — в `DECISIONS.md`, archive/projection — в `DATA_CONTRACTS.md`.
  Канонические root docs — `AGENTS.md`, `README.md`; Runtime Guide — `docs/refactoring/RUNTIME.md`, RuBackup AST — `docs/refactoring/RUBACKUP_MP_CAPABILITY.md`.
  Их содержимое сохранено в git history. Активных документов стало **5 вместо 17**, после S14 останется 4.
- `src/coordinated_workflow` и `src/rule_orchestration` перед удалением побайтово сверены с существующими tar.gz
  архивами: расхождений и unarchived файлов не было. Активных consumers нет. `RUNTIME.md` больше не ссылается
  на удалённые пакеты; smoke команды используют `runtime_gateway/taxonomy_agent`, volumes сохраняются для диагностики.
  Игнорируемые Native evidence-файлы в `tmp` не удалялись.

### Native Cisco acceptance завершён

- Полный Native authoring и active replay завершены: **11/11 parser IDs, 1752/1752 rows**, deterministic second pass
  **1752/1752**, Factory release **55** / `9ce0999ef88c4a1cbe83145005c6a0dacc1256242923e369fc404a7702467e24`,
  Normalization release **12** / `55460d64b19469b95fa6c7cdcc8a9606a4036a56747128c0e02b04652feaf3c1`, Parser release **1**.
  Authoring run `native-cisco-ipssi-scoped` занял 852.103s, полный replay — 332.981s.
- Fresh-process `native-cisco-restart-persistence` подтвердил **1752/1752** replay за 334.227s и **1752/1752** archive/Core
  persistence за 472.655s; idempotent retry `deduplicated=true`, failures нет, общий restart run — 1144.694s.
  Open feedback Parser/Normalization/Taxonomy — **0**.
- Финальный `native-cisco-final-semantic-review.json` проверил **32658 captures**, **30867 normalized values** и
  **47718 Factory lineage entries**. Ошибок strict types, closed domains, capture accounting, output values и lineage — **0**;
  review занял 175.292s. Все события содержат `network_traffic_denied` и фактически применённые origin/subject modules.
- Parser acceptance — **38 passed in 854.39s**. Полный Normalization — **331 passed**. Taxonomy — **203 fast + 174 DB**.
  Root fast зелёный. Root DB: Parser **82**, Normalization **182**, Taxonomy **174**, Gateway **39** — все зелёные.
  Агрегированные model calls/tokens — `unavailable`: provider usage metadata отсутствует/непригодна, оценки не фабриковались.
  Оперативная цель Native Cisco закрыта в `docs/refactoring/index.md`; следующий этап — S10–S12, MP acceptance без official SDK не заявляется.

### Цель и первые acceptance evidence

- Оперативная цель и критерии завершения зафиксированы в `docs/refactoring/index.md`: честный Native acceptance на полном Cisco corpus
  (11 parser IDs / 1752 строки), winning releases, replay/restart/persistence, согласованные data contracts и zero feedback.
  Synthetic RuBackup разрешён только как промежуточный smoke; routine tests и parser-only acceptance цель не завершают.
- Synthetic run `3423e423` / runtime `87e53cd60e0a4d6cbfed77cbe7cd7668` прошёл Parser release 1, Normalization release 3
  и Factory release 1. Semantic review подтвердил покрытие всех 12 normalized values, `event_type=resource_deleted`,
  `event_severity=warning`, variant/restart/persistence и complete-event read-back. `severity.allowed_values=[0..10]`
  доказан в active release 3; stale feedback id 1 закрыт после этого доказательства. Итоговые open feedback — 0 у обоих
  owning agents. Proof сохранён в `src/runtime_gateway/tmp/factory_research_docker-3423e423.feedback-resolution.json`.
- `checks/check-acceptance.ps1` завершён: **38 passed in 854.39s (0:14:14)**. Это Parser acceptance, а не самостоятельное
  доказательство Native Taxonomy; следующие Normalization и Native Factory corpus runs обязательны отдельно.
- Data-contract remediation закоммичен: `ccd6047` (полный bundle до submit), `3556cb3` (независимый resolver и typed Parser
  extraction), `27305f6` (Parser replay contracts), `8810660` (Taxonomy replay/context/record/lifecycle), `50379db`
  (Gateway RAW hash). Полные owning suites и root fast зелёные; фактические counts — **Normalization 149 fast + 181 DB**,
  **Parser 215 fast + 82 DB**, **Taxonomy 199 fast + 164 DB + 8 skipped**.

### Normalization corpus и multi-parser candidate remediation

- Normalization run `a93d10fe1b0140ff98c0376d7e3d3813` исследовал все 11 Cisco parser IDs и опубликовал Parser/Normalization
  release 1. Fresh-process replay покрыл **1752/1752** строки с `deterministic_equal=true` за **121.629s**; active hashes и
  `reference_time=2023-02-23T12:47:35+03:00` сохранены в manifest. Review разобрал validation-loop feedback, текущие open
  feedback Parser/Normalization — ноль. Semantic index опубликованного release содержит 77 documents.
- Первый Native Factory research запросил недостающие normalized capabilities через typed Semantic Exchange. Это waiting
  upstream, а не acceptance failure. Следующий requirement дошёл до Normalization, но выявил multi-parser identity defect:
  `run_suggest` возвращал parser-scoped `session.work` с одним profile, тогда как сохранённый draft содержал merged candidate
  со всеми 11 profiles; finalizer честно отклонял его как `case_draft_changed`/`requirement_readback_required`.
- `e4a7aea` возвращает полный `session.candidate()` и добавляет regression с независимым вторым parser/profile. `2363100`
  устраняет игнорирование `PARSER_EMBED_BATCH_SIZE`: production reindex больше не отправляет 64 inputs провайдеру, который
  отвечает HTTP 422; configured batch size покрыт regression. Полный Normalization gate — **331 passed in 321.86s**, ruff,
  import/domain/error contracts и pyright зелёные. Fresh Native Factory full-corpus run перезапущен через реальные FastAPI
  requirement boundaries; до его replay/restart/persistence и semantic review Native acceptance не заявлен.
- Offline semantic review baseline release 1 проверил **1752 строки, 200 parser-field shapes и 6994 distinct normalized values**:
  strict JSON types, closed domains, exact normalized/lineage values и RAW evidence не дали ни одной ошибки. Независимый Parser
  replay дополнительно учёл **32658 captures**: каждый имеет exact source value или присутствует в `unused_captures`, потерянных
  и неучтённых captures нет. Полный report — `normalization-empty-db-cisco-a93d10fe1b0140ff98c0376d7e3d3813.replay.semantic-review.json`.
  Root fast gate после remediation зелёный; root DB и финальный Native review остаются обязательными.
- Первый Factory release 1 дал полное hostful событие и 7/7 active replay rows после пересчёта Normalization release 2.
  Второй research опубликовал release 2 с `syslog_origin_v1` вместо `origin_v1`: все 39 hostless rows потеряли обязательный
  origin. Причина состоит из двух контрактных пробелов: module fields были всегда обязательными, а publication не запрещала
  перенос origin sources в заменяющий module. `FactoryModuleField.required=false` теперь поддерживает genuinely optional
  значения с сохранением legacy JSON/hash (required=true по умолчанию), а validation отклоняет origin replacement с diagnostics.
  Сохранены совместимость empty/unrelated events, dictionary evolution и `factory_module_incomplete` для required fields.
  Проверки: **Taxonomy 201 fast + 171 DB**, ruff/import-linter/domain/error contracts и pyright зелёные. Следующий run
  обрабатывает `--force-parser cisco.106023.icmp.asa_hostless` первым на том же Factory DB.
- Повторный hostless run закрыл Normalization `app_name` (release 4), но Factory research 147 calls завершился
  `research_blocked`. Трасса показала, что upserts текущего release 4 успешны, а stale release 3 остаётся рядом и продолжает
  fail'ить full snapshot validation; ошибочный `factory_mapping_conflict` относился только к попыткам записать старый release.
  `FactoryWorkbench.upsert_mapping` теперь заменяет все предыдущие normalization-release mappings scoped parser и сохраняет
  mappings других parser IDs. Regression доказывает удаление stale только в текущем scope. Harness получил exact durable
  `--resume-requirement`, поэтому повторный run не создаёт новый upstream request. Проверки: **201 fast + 172 DB**, ruff,
  contracts и pyright зелёные. Одиночный Windows Parquet `PermissionError` повторён отдельно успешно и полным DB suite;
  продуктовый код ради transient filesystem issue не менялся.
- Exact resume requirement `e4f9b80d…` завершился succeeded revision 7: Factory release 3 заменил stale hostless mapping,
  применяет `origin_v1` с `observer_host.required=false`, проходит `validate_factory_snapshot=[]` и exact read-back.
  Исходный blocking feedback id 3 закрыт этим доказательством, open feedback снова ноль.
- Следующий `asa_host` research выявил отдельный harness defect: research payload брал baseline JSONL вместо active
  Normalization release 4, поэтому запросил уже существующие `severity_name/raw_message/app_name` повторно и завершился
  `requirement_readback_required`. Research payload теперь, как replay/persistence, сначала исполняет active Parser+Normalization
  для каждой RAW. Ошибочный duplicate requirement сохранён как failed история и не используется повторно.
- Active-payload run подтвердил `asa_host` **7/7** и `asa_hostless` **39/39** deterministic rows. Для `pix_host`
  Normalization успешно опубликовал release 5 с `severity_name=warning`, но Factory resume упал до первого model result:
  provider сообщил **153058 > 138336 input tokens**. Trace сравнил одинаковый prompt hash и human task 450 chars у initial
  против 14833 chars у resume. `research_requirement` больше не сериализует durable requirement: task содержит только ID,
  capabilities и releases, а normalized values/lineage читаются через observation tools. Regression проверяет отсутствие
  checkpoint/readback markers и сохранение requirement identity. Полный fast — **201 passed**, DB — **172 passed**;
  фактический failed-requirement task сокращён с 14833 до **364 chars**.
- `numbered.asa_hostless` закрыл очередную Normalization capability (release 6), но resume снова превысил context:
  **151664 tokens** при human task всего 732 chars. Замер выявил второй источник: `get_factory_candidate` отдавал
  **180904 chars** stored evidence внутрь model history. Теперь default `detail=compact` возвращает **19748 chars** semantic
  rules/module definitions без stored positive/negative evidence; `detail=full` оставлен только для точечного audit.
  Regression проверяет compact/full payloads и OpenAI-facing default. Fast — **201 passed**, DB — **173 passed**.
- `ports.asa_host` опубликовал release 12 без `event_action`: `traffic_decision_action_v1` был referenced, но не применён,
  а coverage ошибочно засчитывал его sources. Все 9 replay rows вернули `uncovered_normalized_value:event_action`.
  Теперь `_normalized_coverage_errors` использует только фактически применённые modules; regression доказывает, что skipped
  module не закрывает значение. Старый тест, прямо разрешавший потерю non-applicable origin values, переведён на действующий
  D17 contract: module остаётся неприменённым, но uncovered values возвращают стабильные errors. Fast — **202 passed**,
  DB — **173 passed**; следующий шаг — точечный `--force-parser cisco.106023.ports.asa_host`.
- Remediation прошёл `ports.asa_host` 9/9 и дошёл до оставшихся форматов. Active replay подтвердил **1722/1752**:
  `asa_host` 7, `asa_hostless` 39, `pix_host` 21, `numbered` 1, `ports.asa_host` 9, `ports.asa_hostless` 902,
  `ports.pix_host` 743. Factory release 19 валиден; `ports.pix_host` severity capability закрыта через Normalization release 9
  и succeeded requirement revision 4, open feedback снова ноль. Остаются 30 строк четырёх parser IDs и финальные rebase/replay.
- `first_hit` подтвердил 19/23, но четыре строки со `severity_name=notice` вернули invalid Core severity и uncovered value.
  Direct mapping проверил только первый `warning` и не доказал closed-domain variants. Теперь direct Core severity разрешён
  только при полном вхождении declared domain в Factory enum; иначе требуется `value_map`, включая значения вне первого
  observation. Regression воспроизводит `warning + notice`: live `apply_factory` отклоняет incomplete direct map, а stored
  evidence остаётся incremental и не требует атомарной миграции всех parser IDs. Active release 26 после разделения проверок
  снова имеет `validate_factory_snapshot=[]`. Fast — **203 passed**, DB — **173 passed**; следующий шаг — `first_hit`.
- `first_hit` remediation завершён: Factory release 27 содержит полный `severity_name → FactorySeverity` map
  (`emergency/alert/critical→critical`, `notice/info→info`), а все **23/23** строки проходят, включая `notice`.
  Открытый `semantic_input` feedback закрыт после проверки существующего Normalization closed domain; новый upstream request
  не потребовался. На этом этапе active replay подтверждает **1745/1752**; остаются 7 строк трёх parser IDs.
- `interval.asa_hostless` запросил неверное prose значение `notification` для severity 6. Normalization честно отклонил его
  (`decision_mismatch`, без publication): canonical registry содержит `syslog_severity_name["6"]="info"`. Вместо ослабления
  gates создан новый typed requirement `90c6e462…` с `expected_value`, выведенным из существующего lookup и exact source
  capture; старый failed requirement остаётся историей. Execute/replay нового requirement является обязательным доказательством.
- Corrected requirement поднял Normalization release 11 с `severity_name=info`, но Factory снова превысил provider context
  после tool history. Generic exception path раньше терял partial messages/metrics; теперь `recover_partial_messages`
  вызывается и для provider exceptions, что закреплено regression. Это не меняет verdict/publication gates, но позволяет
  разобрать фактический последний tool result вместо очередного предположения о context. Fast — **203 passed**, DB — **174 passed**.
- Corrected requirement `90c6e462…` succeeded revision 7: Normalization release 11 публикует `severity_name=info`, Factory release 36
  прошёл exact replay. Старые feedback id 4/6/8/9 закрыты как относящиеся к отклонённому `notification` и промежуточным
  invalid responses. Текущий Factory release 37 содержит 10 mappings и `validate_factory_snapshot=[]`; open feedback — 0.
  Остались `ipssi.kv`, необходимые rebase и полный replay/persistence.
- `ipssi.kv` подтвердил второй context path: recovered trace показал full `get_factory_candidate` **546666 chars** и итоговые
  **237978 input tokens**. Теперь full mode оставляет mapping evidence только текущего scoped parser и никогда не возвращает
  module observations; на том же registry размер сократился до **37906 chars**, compact — 42540. Regression проверяет scope и
  обязательное отсутствие module evidence в обоих режимах. Fast — **203 passed**, DB — **174 passed**; следующий шаг — последний resume.
- `interval.asa_host` также закрыт через typed requirement `8aa371e5…` revision 4: Normalization release 12, Factory release 45,
  canonical `event_severity=info` и exact replay. Его `validation_loop` feedback id 10 закрыт доказательством; open feedback — 0.

## 2026-12-24

### Native live `e6e1cff3`: typed bundle прошёл, Normalization выполнила только одну capability

- Runtime `f83daf02761a40609503d8b29e07452d` завершился `requirement_readback_required`; acceptance не пройден и
  Factory release/итоговое событие отсутствуют. Это не follow-up P1.8: первый bundled Normalization research не выполнен.
- Taxonomy передала typed `cef.severity.canonical_label` (`value="info"`, `source_value="6"`) и `cef.severity.domain`
  (`allowed_values=[0..10]`, `value=6`, `source_value="6"`). D20 действительно дошёл до live payload без подмены типов.
- Normalization создала только `severity_label="info"`; существующее `severity.allowed_values` осталось `null`. Candidate
  validation в самой модели прошёл, но requirement-aware finalizer вернул `cef.severity.domain=null` и запретил publish.
  Это подтверждает назначение D20 proof, но одновременно оставляет model-side incomplete bundle как текущий blocker.
- Сохранены `src/runtime_gateway/tmp/factory_research_docker-e6e1cff3.docker.log` и `.partial.json`. Никаких новых
  prompt/code правок или blind live retries после этого результата не выполнялось.

### D20: сквозные data contracts вынесены на явное review

- По требованию владельца создана `docs/refactoring/DATA_CONTRACTS.md`: единая карта основного Native data flow,
  Semantic Exchange, canonical models и различий Create/Edit/Durable/Execution/ORM. В `DECISIONS.md` зафиксировано
  правило: одинаковая semantic payload использует одну Pydantic model на всех совместимых границах, а отдельный класс
  требует различия полей, инвариантов, trust boundary или технической роли.
- Аудит подтвердил фактический reuse `SemanticExample`, `SemanticCapability` и `TransformationContract` между Taxonomy
  tool/session, обеими HTTP APIs, durable requirements и `prove_capability`; это не разные копии. При этом bundle
  validators/mirrored single-capability fields и client-writable envelopes остаются локальными кандидатами на упрощение.
- Run `289af96a` завершился `requirement_research_failed` и не является acceptance. Normalization release 2 содержал
  12 normalized fields без unused captures, но `event_severity=6` не имел declared `allowed_values`. Второй Taxonomy
  research снова запросил `cef.severity.domain` и текстовый `cef.severity.level=warning`; Factory release не опубликован.
- Кодовая причина для отдельного среза: `SemanticCapability` машинно выражает только expected output value и не
  различает canonical projection с declaration closed domain. Имя `.domain` и prompt не меняют `prove_capability`.
  Следующий live остановлен до минимальной typed contract правки и regression; новых gates/универсального request
  для всех слоёв этот audit не вводит.

### P1.8 + D20: многораундовый exchange и typed domains реализованы

- `4d8232b` (`taxonomy: resume follow-up semantic requirements`): повторный `factory_semantic_input_required` создаёт
  linked durable requirement с собственным immutable bundle и causation chain. Parent остаётся running при upstream pending,
  resume использует saved follow-up без повторного parent research/duplicate, а после финального release каждый parent
  закрывается собственным exact replay. Настоящая follow-up research error оставляет оба requirement failed.
- `49c7361` (`normalization: prove declared semantic domains`): `TransformationContract.allowed_values` — additive typed
  domain declaration. `None` исключается из JSON и не меняет legacy identity; declared domain меняет requirement identity.
  `prove_capability` требует exact type-strict совпадение полного `FieldDefinition.allowed_values` на candidate/active replay.
- `849805f` (`taxonomy: type closed-domain semantic requests`): OpenAI-facing tool получил optional `allowed_values`.
  Identity request из normalized lineage сохраняет normalized output отдельно от source capture (`value=6` против
  `source_value="6"`), а ambiguous implicit projection отклоняется. Prompt больше не предлагает передавать domain через
  `expected_value` или угадывать его из суффикса capability.
- `docs/refactoring/DATA_CONTRACTS.md` обновлён до фактических моделей и этой реализации; D20 в `DECISIONS.md` закрыто.
- Проверки: **Normalization 148 fast + 176 DB**, **Taxonomy 198 fast + 161 DB + 8 skipped**, **11 prompt goldens**,
  ruff/import-linter/domain docs/pyright обоих пакетов и root fast зелёные. Три первоначальных ingestion DB failures были
  вызваны отсутствующим isolated-test env `PARSER_SEMANTIC_MODE=lexical`; повтор всего DB suite в правильном env зелёный.
  Fresh Native live ещё не выполнен, acceptance по-прежнему не заявлен.

### Operational note: `factory_semantic_input_required` — waiting, а не failure

- В run `289af96a` первая Taxonomy trace получила `failed` из-за `factory_semantic_input_required`. По смыслу это **ожидание
  upstream Normalization**, а не failed outcome: после requirement Normalization release 2 опубликован, exact replay прошёл,
  вторая Taxonomy trace продолжила работу. Не считать такую trace доказательством неуспеха pipeline и не менять статус-машину
  сейчас. Отдельно зафиксировано для будущего уточнения lifecycle labels без новых правок.

### Каталог повторяющихся типов ошибок

1. **Неполные данные:** unused captures, отсутствующие normalized-поля, `allowed_values` не объявлен, incomplete evidence,
  compound source сохранён частично, closed domain отсутствует.
2. **Несовпадающие данные:** разные labels/ожидания моделей, wrong `source_capture`, duplicate-value mixups, reverse severity,
  stale constants/releases, canonical output не совпадает с исходным capture.
3. **Нарушение контрактов:** скрытые/untyped tool arguments, неисполняемые examples, DTO defaults/scope drift,
  `forbidden_normalized_field`, неверный Parser golden contract.
4. **Identity-конфликты:** raw work против identified draft, optional fields меняют hash, active release отличается от
  publish/read-back, stale parser/normalization releases.
5. **Lifecycle-ошибки:** потерянные `draft/case/research`, publication до replay, non-winning candidate, failed authoring
  выдаётся за успех, waiting upstream ошибочно отображается как failed.
6. **Replay/persistence:** stored evidence проходит, а live record теряет значения; после internal requirement старый release
  идёт в persistence, replay failure не останавливает archive/Core writes.
7. **Инфраструктура/наблюдение:** provider connection errors/timeouts, transient Windows filesystem errors, structured logs
  рискуют содержать secret/RAW/upstream prose.
- Общее правило: сначала определить класс, затем regression на класс. Не считать failed authoring успехом и не подгонять
  prompt/проверки под конкретное значение или vendor. Многие повторные ошибки — это не новые баги, а проявления тех же
  contract/identity/evidence gaps в другом месте.

### Системная стабилизация: P0/P1 deterministic integrity gates

- Текущий `9390d53b` завершился `requirement_readback_required` и не считается acceptance. Независимый read-only audit
  текущего diff подтвердил системные причины: runtime gates обходили live records, fast/research/replay использовали разные
  доказательства, finalizer мог опубликовать non-winning/mismatched candidate, а context/source values терялись.
  Курс зафиксирован в историческом `PLAN-stabilization.md` (git history); новых live runs до закрытия P0/P1 не было.
- Factory coverage теперь действует на live records и `persist_normalized`: uncovered unique value, missing domain и reverse
  severity отклоняются без archive/Core writes. `unused_normalized_reasons=None` сохраняет hash/read compatibility, но не
  отменяет safety. Negative applicability учитывает candidate mappings/conditions и не выдаёт ложные потери.
- Единый `prove_capability` применяет type-strict value + expected type + exact `source_capture` + original context + exact
  release. `True`, wrong capture и wrong release отклоняются на fast/research/replay. Finalizer пропускает только winning
  candidate, проверяет draft/work hash и active release. `SemanticExample.context`/`source_value` заполняются всеми producers.
- Typed DTO matrix подтверждает empty/field-only/profile-only/full/wrong scope; controller принимает matching scope и
  отклоняет parser/release/schema mismatch. Parser golden contract использует реальные Parser models и обязательные goldens.
  Transform implementation/metadata keys совпадают. Successful semantic requirement завершается succeeded trace, а structured
  logs отбрасывают secret/RAW/upstream prose. Gateway replay failure блокирует persistence и оставляет failed run.
- Проверки: **Normalization 323**, **Taxonomy 198 fast + 165 DB**, **Gateway 44**, root fast со schema visibility зелёный.
  Изменения разбиваются на малые коммиты по владению; Native live acceptance всё ещё не заявлен.

### Native: cancellable semantic requests и synonym-conflict gate

- `eaedb1c2` / runtime `0344b199e15b47878ba6b98864e264e8` сначала запросил недопустимый downstream output
  `informational`, затем добавил восемь synonym-capabilities вместо исправления. Normalization создала рабочий
  `cef_severity_label=info` с full lookup, но исходная capability не могла закрыться; bundle завершился
  `requirement_readback_required`, publication не выполнена.
- Теперь одинаковый source/type/output под другим именем даёт `requirement_conflict` с `existing_capability`. Ошибочный
  local request до durable creation отменяется `cancel_factory_semantic_input`; затем допускается corrected request.
  Разные semantic components одного compound source не блокируются. Prompt требует точное значение downstream closed
  contract и запрещает накапливать contradictory guesses.
- Полный **Normalization 317**, **Taxonomy 196 fast + 164 DB**, ruff/pyright/import/domain/error contracts зелёные.
  Старый failed run и evidence сохранены; следующий fresh live допускается после этих regressions.

### Native: source value отделён от canonical output

- `fe6efd66` / runtime `88d228e0f0314a69a5a24b75fc2a2cd0` дошёл до рабочего canonical request
  `severity.canonical_label=info`, но resolver сравнил исходный capture `"6"` с output `"info"` и ошибочно эскалировал
  в Parser. Parser корректно отклонил `grammar_required_for_capture_decomposition`; Factory release не опубликован.
- `SemanticExample.source_value` теперь хранит exact исходный capture независимо от canonical `value`. Resolver и Parser
  golden tests используют source, а candidate/active normalized replay — output. Additive `None` исключается из JSON,
  поэтому legacy requirement identity сохраняется. Regressions покрывают exact capture proof и Parser golden payload.
- Полный **Normalization 317**, **Taxonomy 196 fast + 163 DB**, ruff/pyright/import/domain/error contracts зелёные.
  Старый failed run сохранён; следующий fresh live допускается только после этих проверок.

### Native: requirement result integrity и canonical semantic input

- `7d2c3b79` / runtime `34794a42f6164851b297711a551b1195` завершился failed после публикации Normalization release 2.
  Первая Factory trace использовала 100 model calls и оставила четыре подробных open feedback. Первичный Normalization и
  replay фактически содержали все capture-backed fields; Factory release не опубликован, run не acceptance.
- Первая причина: `finalize_candidate` возвращал новый dict без `draft` и `case` после успешного publish.
  `AuthoringNormalization` затем сам marks result failed как `normalization_draft_not_created`, а research не прикреплялся
  к submitted case. Теперь finalizer сохраняет исходный result (`draft/case/work`) во всех success/failure outcomes.
- Вторая причина: `actual_fields_for` сравнивал только значения и при равных `RuBackup` выбрал `device_vendor` для
  `device.product`. Теперь field identity требует value + expected type + exact `source_capture` lineage, с детерминированным
  порядком candidates. API regression с двумя одинаковыми значениями доказывает publication, succeeded requirement,
  durable draft/case и правильное `device.product → device_product`.
- Отдельный capability gap: semantic request принимал только unused captures, поэтому существующее open-domain numeric
  severity нельзя было канонизировать без запрещённого partial map. Request теперь доказывает capture через unused или
  normalized lineage и принимает optional `expected_value` для канонической проекции. Partial map не разрешается; Factory
  обязан запросить canonical normalized representation через Normalization.
- Полный **Normalization 315**, **Taxonomy 196 fast + 163 DB**, ruff/pyright/import/domain/error contracts зелёные.
  Старый failed run и open feedback сохранены; следующий fresh live допускается после этих regressions.

### Native: closed-domain semantics и review unused captures

- Technical run `2c08e495` / runtime `23a3332e2a3a4033a091e0550349cb82` завершил releases/replay/restart/persistence
  с zero feedback и сохранил `resource_path=192.0.2.10/backup/pool`. Однако acceptance снова не объявлен: semantic
  review показал, что `device_vendor/device_product` были отброшены через prose unused reason, а severity map покрывала
  только 0..7 и убывала до `debug` при росте числового severity. Successful self-authored replay этого не доказал.
- D19 переносит `FieldDefinition.allowed_values` в typed observation и требует exact transformed-domain coverage для
  каждого Factory `value_map`. Missing/incomplete domains отклоняются `factory_value_map_domain_required|mismatch`.
  Числовой Core severity обязан быть nondecreasing (`factory_severity_map_nonmonotonic`); reverse priority канонизируется
  в Normalization. Проверки действуют для Core и modules, не только для текущего observed key.
- Optional `allowed_values=None` исключается из JSON/hash. Первый read-back поймал изменение legacy identity; после
  additive-serialization fix сохранённый `2c08e495` снова загружается без hash mismatch, а новый валидатор возвращает
  ровно `factory_value_map_domain_required:event_severity:severity` и
  `factory_severity_map_nonmonotonic:event_severity:severity`.
- Нормализатор больше не должен трактовать запрет invented constants как разрешение отбросить capture-backed facts.
  Factory prompt требует просмотреть каждый unused capture: nonempty reason, constant/metadata label или «Taxonomy
  назначит позже» не являются semantic verdict; meaningful input запрашивается через typed requirement.
- Проверки: **Normalization 314**, **Taxonomy 196 fast + 162 DB**, ruff/pyright/import/domain/error contracts зелёные.
  Два transient Windows `PermissionError` в Parquet tests разобраны: одиночные short/long-path tests и instrumented
  полный DB suite зелёные, продуктовый код ради них не менялся. Fresh live ещё не заявлен.

### Native: executable transform contracts и code-derived blocked verdict

- Fresh `3d5487fe` / runtime `ec02bcc67cf04b32933f18485e34f277` подтвердил D18: модель сохранила и extracted IP,
  и полный `src_raw=192.0.2.10/backup/pool`; preservation gate больше не скрывает compound source. Однако run честно
  завершился failed до publication: модель угадывала negative examples/error codes, получила `transform_negative_evidence`
  и `decision_mismatch` вместо завершения. Reports/traces/volumes и пять open feedback записей сохранены и разобраны.
- Первый общий defect: `list_transform_implementations` показывал типы без executable contract, а prompt example для
  `lowercase_v1` содержал неверный `lowercase_requires_string` вместо фактического pre-validation
  `invalid_field_type:expected=string`. Теперь каждая implementation публикует positive/negative examples с точными
  error codes; tests исполняют все metadata examples и сам prompt example. Инструкция запрещает угадывать contract.
- Второй defect: `derive_verdict` выбирал `extend/new_profile` по changed candidate даже при failed registry validation,
  поэтому честный model `blocked` превращался в `decision_mismatch`. Теперь validation issues имеют приоритет и выводят
  `blocked`; прежний порядок draft/reuse derivation сохранён. Regression воспроизводит invalid negative example и
  подтверждает ветки всех существующих verdict tests.
- Полный **Normalization 314 passed**, ruff/pyright/import-linter/domain/error contracts зелёные. Старый run не
  перезапускался вслепую; следующий fresh live допускается только после этих regression и полного пакетного gate.

### Native: general partial-capture preservation gate; прежний acceptance отозван

- Семантический разбор `7e1ff0ce` нашёл потерю, которую прежний smoke пропустил: из compound capture сохранился только
  extracted IP, а полное исходное значение с resource path отсутствовало и в normalized, и в итоговом событии. Причина —
  бинарный `used_captures`: любой transform помечал весь source использованным, поэтому Taxonomy уже не видела исходный
  capture и не могла запросить недостающий semantic input. Технически успешный run **не считается Native acceptance**.
- D18 вводит общий `source_coverage=full|partial` для code-owned transform implementations. Для `partial` требуется
  независимый direct-capture lineage полного источника; extracted components при этом тоже обязательны. Нарушение даёт
  `normalization_partial_capture_unpreserved`, оставляет source в `unused_captures` и блокирует preview/replay/publication.
  D17 затем требует emit'ить полное normalized-значение и каждый distinct component в Native Factory.
- Generic regression на `alpha/beta` отклоняет partial-only profile и принимает partial + complete direct source. Повторный
  replay сохранённого release из `7e1ff0ce` теперь честно возвращает `ok:false`,
  `normalization_partial_capture_unpreserved:map_target_ip:$.src` и восстанавливает полный source в `unused_captures`.
  Никаких правил для конкретного path/IP/vendor в код или smoke не добавлено. Полный **Normalization 311 passed**,
  ruff/pyright/import-linter/domain/error contracts зелёные. Fresh live запущен; результат заранее не заявляется.

### Native technical run `7e1ff0ce` (acceptance отозван после semantic review)

- Полный live `log-runtime-factory-research-smoke-7e1ff0ce` / runtime `042445aeeada43ae8dc92fde05c7f0fc`
  технически завершился с `factory_live_llm_research_confirmed`, однако последующий semantic review отозвал acceptance:
  binary capture coverage скрыл потерю части compound source. Исторические технические факты ниже сохранены, но не
  являются доказательством полноты события. Parser/Normalization/Factory releases **1/1/1**, `normalization_research=1`,
  `taxonomy_research=1`, semantic requirements=0, extension research не потребовался. Smoke отчитал 11 captures как
  покрытые и unused=0; `event_type=backup_pool_group_deleted`, четыре generic modules с полной lineage.
- Compatible variant сменил severity и device version без LLM и stale constants. Negative applicability,
  complete event после restart, exact read-back и complete event search подтверждены. Open feedback у
  Normalization и Taxonomy — **0**. Сохранён `factory_research_docker-7e1ff0ce.report.json`.
- Wall-clock и usage: **232.581s total**, **27 model calls** (Normalization 16/24 tools, Taxonomy 11/14 tools).
  Parser — deterministic fixture seed: **0.028s, 0 model/tool calls, 0 tokens**.
  Input/output/total tokens для LLM stages — `unavailable`: provider не вернул usable metadata в persisted traces;
  оценки не фабрикуются. Метрики сохранены в `factory_research_docker-7e1ff0ce.metrics.json`.

### Native: proven capture routing, live provider proof и release-refresh replay

- По сохранённому `334f27a9` подтверждён ранний отказ до LLM: Normalization отправляла Parser
  `source_capture` без обязательного `grammar`, Parser отвечал `grammar_required_for_capture_decomposition`
  ещё до создания requirement. Exact-доказанный существующий capture теперь остаётся в Normalization:
  resolver возвращает `capture_proven`, Parser create/execute пропускаются, bundled research обязателен.
  Mismatch capture не считается доказанным. Early failures сохраняют stage/capability/exception/upstream
  в durable checkpoint и RAW-free structured events; HTTP lifecycle пишется только для валидного run ID.
- Live `log-runtime-factory-research-smoke-0bd996b1` / runtime `2f2a863880764ae599e964b56ca21346`
  доказал вызов Normalization LLM: шесть capabilities прошли без Parser escalation, release **2** опубликован,
  `research_finished ok=true` и exact bundled `replay_passed`. Первичный provider-call defect закрыт.
- Тот же run выявил следующий независимый defect и завершился HTTP 422 без успешного persistence:
  Taxonomy internal requirement обновил Normalization до 2, а Gateway вызвал Factory persist с исходным 1
  (`normalization_release_mismatch:expected=2:actual=1`). Gateway теперь после Factory research с
  `requirement_id` делает полный `replay_only` перед response/persist и сохраняет authoring lineage.
  Regression воспроизводит release 1 → 2 и требует второй parse/normalize/map перед persist.
- Проверки первого исправления: **Normalization 307**, **Gateway 43**, ruff/pyright/import-linter/domain/error
  contracts и общий root fast зелёные. Reports, Docker logs и volumes сохранены без завершения failed run вручную.
- Следующий live `log-runtime-factory-research-smoke-290a2674` / runtime `9532e99a55cc4f4e90f99b922be71877`
  дошёл до валидного Normalization candidate, но submit остановился на model/tool recovery: модель сначала передала
  `unused_capture_reasons={}`, получила пять `missing_reasons`, затем вызвала `set_case` с standalone `name`.
  Wrapper ошибочно превратил это в `tool_execution_failed` с советом feedback, и модель неверно заявила
  `tool_contract_gap`. Tool slots расширять не требуется: теперь binding TypeError возвращает
  `invalid_tool_arguments` + allowed arguments, `missing_reasons` требует один `unused_capture_reasons` dict,
  а tool description явно запрещает standalone captures. Четыре open feedback разобраны по исходной трассе,
  искусственно не закрывались; active Normalization остался 1. Полный повторный suite — **308 passed**.
  Следующий live acceptance проверяет именно recovery/submit; final success заранее не заявляется.

### S10/P1: model-facing tool schema visibility во всех агентах

- По трассам `cc9cb633` и остановленному `62f44fda` подтверждён общий defect: Factory mutation tools принимали
  `definition: dict`, поэтому LLM не видела closed nested schema и угадывала `value/source`, `rules/mappings`,
  `name/value` и evidence. Reasoning только ускорил перебор неправильных форм. Пользователь выделил это как
  важную ошибку; инвентаризация оформлена как **D16 / blocking-часть S10** в
  `PLAN-tool-schema-visibility.md` (исторический документ в git history).
- Factory получил typed event/module/mapping/review arguments, полные generic examples в system prompt и
  `valid_example` в validation responses; `preview_factory` теперь возвращает явный `error/recovery`.
  Taxonomy MP получил typed `MappingEdit`; Normalization — typed atomic/profile/extraction edits, typed
  `EvidenceCase` и `NormalizationContext`. Controller-owned parser scope/evidence не расширялись.
- AST inventory всех decorated tools завершён: closed `dict`/`list[dict]` не осталось. Пять documented open-form
  maps (`unused reasons`, family descriptions, feedback details) закреплены в
  `checks/check-tool-schema-visibility.py`, включённом в root fast. OpenAI conversion regression доказывает,
  что provider получает вложенные `constant/source/mappings/fields/evidence`, а не голый `$ref`.
- Проверки: **Taxonomy 190 fast + 162 DB**, **Normalization 309**, focused schema/recovery tests, ruff/pyright/
  import/domain contracts. Live acceptance после изменения tool contracts ещё обязателен и не засчитан.

### Native: Taxonomy model-side failure и per-agent reasoning fallback

- Live `log-runtime-factory-research-smoke-cc9cb633` / runtime `74b5712f6f1a47889e6888ae60d420b0`
  успешно завершил Parser/Normalization, но Taxonomy сделала 98 model calls и завершила `research_blocked`.
  Factory release не опубликован. По trace и open feedback доказано, что заявленный «architectural gap»
  неверен: runtime связывает Core `event_type` с dictionary `module_refs`; модель создала пустой `mappings`
  и использовала несуществующие slots `value`/`source` вместо `constant`. Два incorrect feedback остаются
  open как evidence и не закрыты вручную. Это model-side behavior после уже исправленных code defects.
- По решению владельца D15 provider policy — сначала `noreason`, затем reasoning только у агента, который не
  справился. Root Compose принимает `PARSER_AGENT_ENV_FILE`, `NORMALIZATION_AGENT_ENV_FILE` и
  `TAXONOMY_AGENT_ENV_FILE` поверх общего `AGENT_ENV_FILE`; reasoning не используется для обхода
  transport/validation/gates и не является заранее заявленным acceptance.
- Следующий `0aea734a` на исправленных schemas сократил Taxonomy с 98 до **22 model calls**, Normalization
  закрыла release 2, но publication остановился на `factory_dictionary_alias_evidence_required`. Модель добавила
  alias `Pool group deleted`, а canonical `resource_deleted` задала constant: alias replay не доказан. Gate не
  ослаблен. System prompt и error recovery теперь явно требуют либо удалить alias, либо доказать его через
  `normalized_field + exact value_map`; focused suite **190 passed**. Текущий retry использует reasoning только
  у Taxonomy и то же исправленное правило, Parser/Normalization остаются `noreason`.
- `2ad0a7de` дошёл до Taxonomy publication и persistence, но semantic acceptance нашёл ровно одно потерянное
  значение: `event_id='603'` не попало в lineage или exact duplicate. Модель ошибочно назвала его transport-only
  metadata. Сначала я ошибочно добавил частное имя поля в prompt; по замечанию владельца оно удалено. Итоговый
  контракт остался общим: все normalized values — event data, отдельной metadata-секции нет, parser identity и
  authored constants не заменяют distinct value. Бриттл prompt-text assertions тоже удалены; полезные schema/
  validation/replay tests оставлены. Свежий acceptance запущен только после этого уточнения.
- Следующий `2793d85c` повторил потерю уже `signature_id='603'`, поэтому правило перенесено из prompt в
  deterministic Native validation: distinct normalized value обязан быть emitted, `unused_normalized_reasons`
  допустим только при exact duplicate того же значения и типа в другом emitted normalized-поле. MP не затронут.
  DB suite сначала поймал ошибочный test fixture (`source_ip` действительно имел duplicate); после замены на
  уникальное значение полный прогон **162 passed**. Это кодовый барьер потери данных до publication, а не prompt hack.
- `c613b717` выявил отдельный publish-order defect: active release 2 оставил `cef_version` unused, а
  `default_transformation_research` сообщил `requirement_readback_required` только после publication. Для semantic
  transformation requirements теперь `allow_publish=False`, candidate строится из `result["work"]`, каждая
  capability доказывается candidate replay до `publish_draft`, затем повторяется read-back на active release.
  Regression запрещает `publish_draft` при отсутствии capability; полный **Normalization 310 passed**. Обычный
  `/v1/research` не изменён. Свежий live проверяет этот порядок вместе с exact-duplicate validation.
- `fd1441e1` дошёл до publication/persistence, но semantic coverage выявил потерю `participant_ip`: Normalization
  оставила только составной `source_path` и не выделила IP-компонент. Остальные normalized-поля были покрыты.
  В общий Normalization prompt добавлено правило compound captures: каждый самостоятельно значимый компонент
  испускается через registered transform, passthrough всей строки не доказывает покрытие компонентов. Частных имён
  полей/vendor нет; `PROMPT_VERSION=normalization-v16`, goldens обновлены и прочитаны повторно. Полный повторный
  **Normalization 310 passed**. Следующий live проверяет полное покрытие и participant role без частных prompt-хаков.
- `492a4e09` дошёл до semantic/restart/persistence checks, но финальный invariant показал `normalization_cases=2`,
  `normalization_research=0`. Причина — `default_transformation_research` вызывал `suggest` напрямую без durable
  research lifecycle. Теперь capture evidence + `start_research` идут до LLM, реальный ID попадает в trajectory/result,
  каждый исход завершается `finish_research`, исключения — `fail_research`, submitted case получает attach.
  Regression одновременно запрещает pre-publish candidate и проверяет `status=failed` у research record;
  полный **Normalization 310 passed**. Live acceptance требует и publication, и наличие durable research.
- Последующий preflight исправил тот же класс и для обычного `/v1/research`: `AuthoringNormalization` принимает
  optional existing case и finalizer до `finish_research`. Обычный API и transformation используют один controller;
  save/publish guards сохраняют исходный blocked error, exception возвращается sanitized `exception_type` без
  provider secret. Parser уже использует `AuthoringParser`, Taxonomy — свои `Authoring*` controllers.
  `PLAN-live-preflight.md` (исторический документ в git history) фиксирует сквозные invariants: identity, replay, compound/duplicate coverage, runtime
  refresh, persistence и sanitized errors. Все **17 API tests**, полный **Normalization 310** и root fast зелёные.
- Первый run после controller unification поймал реальную `ingest` schema: возвращаемый объект вложен как
  `{"evidence": {"evidence_id": ...}}`, а API читал `["evidence_id"]` и получал `KeyError`. Оба вызова исправлены
  на `["evidence"]["evidence_id"]`, fake приведён к реальной форме. Прямое `AuthoringNormalization.research` на
  сохранённой БД теперь `ok:true, research_id=1`; полный **Normalization 310** подтверждён повторно.

### Observability: isolated Vector → VictoriaLogs profile

- Root Compose получил opt-in `--profile logs`: VictoriaLogs UI/API на loopback и Vector с disk buffer в
  project-scoped volumes. Docker source фильтрует точный `com.docker.compose.project`; Vector 0.63 запускается
  с explicit env-interpolation flag и получает только project name/log level, не LLM/DB credentials.
- Normalization structured events попадают в JSON Lines с project/service/runtime IDs; обычный stdout/stderr
  всех сервисов текущего project тоже собирается. Полные LLM traces остаются в owning catalogs. Это локальный
  UI без production authentication/TLS и без backfill до запуска collector.
- `smoke_logs_docker.py` проверил project `log-runtime-logs-smoke-07acf0ef`: **1 текущее structured event,
  0 unrelated-project events, UI 200**, service field `normalization`. Live `0bd996b1` дополнительно дал
  26 run events и HTTP/read-back proof. Каждый smoke останавливает свои containers, volumes сохраняются.

### Native: evidence-mismatch diagnostics и повторная live граница

- По сохранённому `eb2d6e9b` trace доказаны две конкретные причины: Core `mappings=[]` при
  expected `event_type`, а module timestamp assertion содержал исходный `+03:00` вместо emitted UTC `Z`.
  `validate_factory_snapshot` теперь принимает optional bounded diagnostics и в том же pure pass
  возвращает Core field diff и module expected/actual; `validate_factory` отдаёт их как
  `evidence_diagnostics`. Generic prompt требует executable Core rules, exact UTC assertions и запрещает
  повторять unchanged edits вместо чтения diagnostics.
- Проверки: focused 47; полный **Taxonomy 342 fast + 7 PostgreSQL + 4 baseline**, ruff/pyright/import/
  domain contracts зелёные. Replay старого candidate показал `event_type expected=[pool_group_deleted],
  actual=[]` и timestamp `12:34:56+03:00 → 09:34:56Z` именно через новый diagnostic contract.
- Live run `log-runtime-factory-research-smoke-d67c79be` / runtime `3e43af3b6e4b414299c8d77ef3403ac1`
  поднялся после liveness fix и сократил Factory loop до 41 model call, но завершился
  `requirement_readback_required` после upstream `requirement_research_failed` для четырёх exact
  unused-capture capabilities. Публикации нет, Native acceptance по-прежнему **не пройден**. Краткий
  run-specific summary сохранён в `src/runtime_gateway/tmp/factory_research_docker-d67c79be.live-summary.json`.

### S9: Logicore readiness + reference identity, срез завершён

- Logicore readiness больше не сообщает process-only `ok:true`: lightweight Taxonomy `/health/ready`
  probe требует `mode=mp` + `target_mode=mp`. Factory/mapping-only дают 503 `unsupported`; transport/
  contract failure — 503 `unavailable`, без URL/secrets и без formula download/conversion.
- `latest-formulas` grouping исправлен на `(parser_id, taxonomy)`; `taxonomy` добавлен в owning payload,
  Logicore `XpFormula`, deterministic ordering, source-set SHA-256 и каждый development item. Это
  предотвращает silent reference collision и сохраняет consumer-visible provenance.
- Follow-up: Docker healthcheck использует новый `/health/live`, поэтому Factory `unsupported` не
  блокирует Native startup. Fresh project `log-runtime-native-liveness-smoke-0601`: Logicore live 200,
  readiness 503 `unsupported`, Gateway ready 200; volumes сохранены. Это не MP external acceptance.
- Проверки: **Logicore 21 passed**, **Taxonomy 341 fast + 7 PostgreSQL**, все lint/type/domain/error
  contracts зелёные. Обязательный isolated Docker consumer smoke `4dc84784` прошёл readiness,
  reference/read-back, HTTP YAML/report download и matching source-set SHA-256: 2 source formulas,
  1 success + 1 development failure. Saturn replay/Logicore import по-прежнему не заявляются.

### S5 (Taxonomy + closure): SQLite fallback удалён из всех runtime stores

- Former SQLite Taxonomy suites переведены на unique `taxonomy_test_<uuid>` PostgreSQL DB; owning
  `taxonomy_service`/`postgres_database` автоматически маркируют DB tests, pure config/container tests
  используют non-connecting placeholder и не получают fallback. Девять boundary tests были явно
  классифицированы после fast failure, без скрытия ошибок.
- SQLite upsert/admission/process-lock fallback удалены; `taxonomy_database_url_requires_postgresql`
  каталогизирован и покрыт negative test. Migration roundtrip выполняется на PostgreSQL.
- Проверки: **Taxonomy 159 DB + 190 fast + 4 baseline**, **0 leftover `taxonomy_test_*` databases**.
  Финальный root DB: **Parser 78 + Normalization 161 + Taxonomy 159 + Gateway 37 passed**; root fast
  также полностью зелёный. Таким образом S5 закрыт целиком: aliases/reference, mode-scoped resources,
  explicit DSN и PostgreSQL-only test/runtime stores. Native/MP live limitations остаются отдельно.

### S5 (Normalization): SQLite fallback заменён isolated PostgreSQL

- Все former SQLite suites переведены на guarded PostgreSQL: shared `postgres_registry` для существующих
  cross-registry cases и unique `normalization_test_<uuid>` DB для isolated files. Файлы переименованы в
  `test_dream_postgres.py`/`test_ingestion_postgres.py`; DB marker classification обновлена. Один
  compaction test, который реально пишет runner feedback, явно стал `db`.
- Dialect-specific SQLite upsert/admission, partial-index option и legacy-only SQLite migration test
  удалены. Storage отклоняет другой driver как `normalization_database_url_requires_postgresql`.
  Historical migration code не используется как runtime fallback.
- Проверки: **161 DB + 142 fast + 2 baseline passed**, ruff/pyright/import/domain/error contracts
  зелёные; SQL read-back после прогона — **0 leftover `normalization_test_*` databases**. Это закрывает
  Normalization подсрез; Taxonomy остаётся отдельно.

### S5 (Gateway): SQLite fallback заменён isolated PostgreSQL

- Все 37 runtime/readiness tests переведены с per-file SQLite на unique `runtime_gateway_test_<uuid>`
  PostgreSQL databases. Fixture разрешает только `parser_test` cluster, dispose pool и удаляет лишь
  созданную test DB. Пять config/container tests остаются fast и не открывают соединение.
- `engine_for` и typed Settings отклоняют non-PostgreSQL как `runtime_database_url_requires_postgresql`;
  SQLite StaticPool/in-memory branch удалён. Root fast исключает `db`, root DB теперь включает Gateway.
- Проверки: **37 DB passed + 5 fast passed**, ruff/pyright зелёные; post-run SQL read-back показал
  **0 leftover `runtime_gateway_test_*` databases**. Normalization/Taxonomy SQLite suites остаются
  отдельными вертикальными подсрезами и здесь не засчитаны.

### S5 (storage): explicit DSN и live applicability feedback

- Normalization, Taxonomy и Gateway больше не имеют implicit `*_agent.db`/`runtime_gateway.db`:
  `NORMALIZATION_DATABASE_URL`, `TAXONOMY_DATABASE_URL`, `RUNTIME_STATE_DATABASE_URL` обязательны с
  каталогизированными ошибками. Isolated tests получают explicit per-test SQLite URL; это временный
  test fallback, а не скрытое production поведение и не завершённый PostgreSQL перевод всех suites.
- Root `check-db.ps1` явно передаёт Normalization/Taxonomy DSN. Autouse test fixtures уступают owning
  PostgreSQL fixtures, поэтому прежние 7 Taxonomy skip устранены, а не скрыты.
- Полный root fast: core 77, Parser 215, Normalization 194, Taxonomy 341, Gateway 41, MP SDK 45,
  converter 3781, Logicore 16. Root DB: **Parser 78 + Normalization 110 + Taxonomy 7 passed**.
  Ruff/pyright/import-linter/domain/error contracts зелёные; новый Normalization error golden обновлён.
- Native live project `log-runtime-factory-research-smoke-4f0b6455`, runtime
  `1238b51d6cf9413088d03bc43a618900`: Normalization release 1 опубликован, Factory loop сделал 77 model
  calls, но завершился `requirement_readback_required` после failed Normalization semantic research.
  Durable feedback и 145/320-event traces сохранены. Причина model guidance: parser metadata был
  ошибочно помещён в normalized-only `FactoryCondition`, поэтому modules не применялись. Engine здесь
  не «чинился» под vendor: system prompt теперь требует dedicated `parser_ids/families`, а домен
  отклоняет такие conditions как `factory_condition_metadata_forbidden`. Failed requirements не
  закрывались вручную; нужен новый live replay для доказательства исправления.
- Повторный Native run `log-runtime-factory-research-smoke-eb2d6e9b` / runtime
  `b829519daee94e3bbf683786c69620c5` подтвердил устранение прежнего applicability loop (preview стал
  успешным), но не прошёл: 95 model calls закончились `repeated_failed_tool_operation` на несовпадающих
  evidence attachments. Publication отсутствует. Read-back сохранённой DB показал failed trace
  `e6d27f213dfd4044ad04b58f8cd073f3` и два open feedback (`validation`, `repeated_failed_tool_operation`).
  Это остаётся model/evidence-authoring limitation; третий одинаковый full run не выполнялся и оба
  open feedback не закрывались искусственно.

### S5 (resources): mode-scoped Compose projects, volumes and databases

- Root Compose теперь выбирает `log-runtime-factory`/`log-runtime-mp` project и физическую
  `log_runtime_factory`/`log_runtime_mp` БД одним `TAXONOMY_MODE`. Все agent DSN и Gateway audit по
  умолчанию используют selected DSN; Polaris schema/bootstrap/runtime и healthcheck тоже переведены,
  старого implicit `log_runtime` в topology не осталось. Run-specific `-p` сохраняет дополнительную
  изоляцию. Старые ресурсы не удалялись.
- Первый smoke выявил stale Polaris DSN до трафика; после исправления `smoke_factory_docker.py`
  полностью зелёный: project `log-runtime-factory-smoke-18c20a3b`, Parser/Normalization/Factory
  release 1, identical replay до/после restart, нулевые case/research и MP side effects.
  Отдельный fresh MP Postgres `log-runtime-mp-resource-smoke-0427` healthy, `current_database()` =
  `log_runtime_mp`; init read-back видит обе mode-specific DB names. Контейнеры остановлены без
  удаления volumes.
- Smoke больше не импортирует удалённый `rule_orchestration`: текущий candidate сериализован в
  autonomous `scripts/fixtures/synthetic_factory.json` и валидируется активными Pydantic models.
  Host command использует `src/taxonomy_agent` project с реальными dependencies; локальный current-engine
  replay fixture зелёный. Удалённые coordinated commands в README/docstring исправлены.
- Проверки: Gateway ruff/pyright + **40 tests**, обе Compose configs и factory Docker acceptance.
  Это закрывает per-mode default resources, но не explicit-DSN/SQLite fallback подсрез.

### S5 (reference): explicit MP reference everywhere

- `RuntimeMpTaxonomy`, HTTP `ApiSettings`, CLI, Dream и Outbox больше не имеют implicit MP reference:
  каждый MP runtime выбирает `mp_siem_8.0|mp_siem_28.0`; отсутствие даёт `taxonomy_reference_required`
  до runtime side effects. Publication service тоже получает reference обязательным параметром.
- Factory очищает irrelevant reference и работает без него. Compose больше не подставляет 28.0 молча;
  `.env.example` требует явного выбора только для MP. Analysis без injected service также требует reference.
- Проверки: **Taxonomy 338 fast + 7 PostgreSQL + 4 baseline**, lint/import/domain/error/pyright зелёные;
  Native Factory и MP 28.0 Compose configs валидны. Это закрывает D2 default discrepancy, но не per-mode
  DSN/SQLite части S5.

### S5 (config): Gateway mode alias isolation

- Gateway `Settings` больше не использует `populate_by_name`: ambient `TAXONOMY_MODE` и Python field
  `taxonomy_mode` не могут подменить независимый `RUNTIME_TAXONOMY_MODE`. Test helpers перешли на
  явные `RUNTIME_*` aliases; поведение выбора `factory|mp` сохранено.
- Проверки: **Gateway 40 passed**, ruff/pyright зелёные; regression test доказывает ambient ignore,
  field-name ignore и явный MP selection. Остальные части S5 (per-mode resources, reference и SQLite)
  этим коммитом не закрыты.

### S8: Taxonomy Dream + typed Outbox, срез реализован

- `taxonomy-dream` выполняет deterministic Native/MP review с отдельными baselines, общим
  `DreamTrigger`, durable retries/leases, run-specific traces и gzip+SHA-256 artifacts. MP apply
  использует только existing exact-evidence `refresh_normalization_release` с mutation fences;
  duplicate mappings не объединяются и feedback не закрывается автоматически. Empty Factory имеет
  honest release 0; stale Factory rebase остаётся явно failed до появления typed safe operation.
- `taxonomy-ingest` принимает successful typed `NormalizationResult` с exact release/mode/record
  identity. Covered Native/MP input завершается без LLM; research требует submitted exact candidate,
  fresh official MP formula validation либо Factory gates и deterministic source replay. Admission
  cap/dedup, JIT CAS claims, heartbeat, absolute-expiry recovery и stale-owner fencing реализованы.
- Migration 0011 создаёт ровно три consumed tables: Dream runs/artifacts и ingestion outbox.
  Factory analysis открыт отдельно (`de7a96e`) и использует owning feedback + empty base release 0.
- Проверки: **Taxonomy 336 fast + 7 PostgreSQL + 4 baseline**, включая concurrent outbox claim;
  ruff/import-linter/domain-docs/error emitters/pyright и `uv lock --check` зелёные. Полный root
  `checks/check-fast.ps1` также зелёный (core 77, Parser 215, Normalization 193, Taxonomy 336,
  Gateway 39, MP SDK 45, converter 3781, Logicore 16). Новых LLM prompts/loop mechanics срез не менял;
  deterministic Dream/Outbox не выдаются за дополнительную live acceptance.

### S7: live Qwen verification — ограничение official SDK

- Parser run `723e5e9f` построил и validated draft, но publish откатился после transient embedding
  HTTP 422. Тот же сохранённый draft позже прошёл штатный publish: **release 1, 67 semantic documents,
  exact replay ok/21 captures**; read-only batch retry вернул 64 vectors ×2560, поэтому input/dimension
  bug не подтверждён. Recovery feedback закрыт фактическим resolution, open feedback после него 0.
- Continued run `22284bbbf35f4ffdb70723b09b5703ff` успешно выполнил Parser/Normalization и получил
  submitted Taxonomy mapping, но остановился на `taxonomy_mp_validation_failed` с `ValueError`.
  Fresh rebuilt run `32fc3135562242c7bea4acf10a6dfccd` повторил тот же boundary; все three loops
  дошли до результата и failure evidence содержит zero open feedback. Полный MP acceptance не зелёный.
- Read-only official SDK reproduction на актуальном rebuilt image дал точную причину:
  `mp_sdk_config_invalid:missing_env:MP_SIEM_SDK_NORMALIZER_CLI`. Default SDK mount содержит только
  README, официальные Linux `rcc`/`normalizer-cli` не предоставлены. Это infrastructure limitation,
  а не подтверждённый semantic formula failure; эмуляция не использовалась и новых MP retries нет.
- Smoke теперь всегда пересобирает images и выполняет SDK config/file preflight. Run `d1822fc6`
  доказал fail-fast на отсутствующем `MP_SIEM_SDK_NORMALIZER_CLI` до любого `/v1/process` вызова.
  Deadlines 3600/provider timeout 900 явно читаются внутри контейнера; host-only env bug устранён.

### S7: общий checkpoint store + metrics middleware

- `agent_core.checkpoint` содержит bounded incremental `CheckpointState`,
  identity-aware thread-safe LRU `CheckpointStore` и общий lock для construction.
  Parser сохраняет env-controlled capacity/clip; prompts/case/workspace rules не
  менялись.
- Дословно общий `MetricsMiddleware` вынесен из Normalization/Taxonomy в
  `agent_core.metrics`; error middleware остаётся доменным до S10.
- Taxonomy tests autouse удаляют ambient `TAXONOMY_MODE/TARGET_MODE`; targeted
  default-Native config test прошёл без ручной очистки shell.
- Проверки: **core 77**, Parser **215 fast + 78 db + 3 baseline**,
  Normalization **193 fast + 110 db + 2 baseline**, Taxonomy **324 fast + 6 db +
  4 baseline**; ruff/import-linter/pyright зелёные.
- Live Qwen full-authoring acceptance пока не зелёный; failures и следующий
  эксперимент документируются отдельно, не смешиваются с этим verified refactor.

### S7: live Qwen verification (в работе)

- Credentials хранятся в Git-ignored `.env.neuraldeep`; Compose получил
  `AGENT_ENV_FILE` с прежним default. Chat provider smoke: Qwen `OK`;
  embedding provider: 2560 dimensions/unit norm.
- Первый isolated authoring run не дошёл до LLM из-за занятого ClickHouse 8123.
  Smoke теперь назначает port 0 всем published services и сохраняет исходный
  `CalledProcessError` output в run log.
- Run `e41d1208` дошёл до живого Parser: draft/save/validate прошли, затем
  `agent_deadline_exceeded` через 600s. Gzip trace `7d09dd048a1947b9a0e40a9fbefd5661`
  прочитан из сохранённой DB: 53 events, 14 tool calls, 7 compaction events;
  последний model call занял ~92s. Это измеренная latency, не schema loop.
  Agent deadlines выставлены 3600s, provider request 900s, Gateway authoring 7200s.
- Последующие фактические результаты и terminal SDK limitation вынесены в отдельный раздел выше.
  Failed volumes/reports/traces сохранены; этот исторический пункт больше не означает активный run.

### P0: проверенная архивация диагностики

- Run `p0-20261223T225937Z`, архив вне репозитория:
  `C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\p0-20261223T225937Z`.
- Полные `pg_dumpall` трёх существующих clusters + globals/test clones:
  deploy 1 449 238 bytes, parser_agent 7 802, runtime 74 069 847; SHA-256 в manifest.
  Каждый восстановлен в отдельный fresh PostgreSQL container; database names и
  точные row counts всех пользовательских таблиц совпали. Runtime: 50 tables/1451 rows.
- Три текущих SQLite defaults сохранены через online backup, открыты свежие
  read-only копии и сверены per-table rows: Normalization 17/234, Gateway 3/3406,
  Taxonomy 17/140.
- Сохранены 3 Compose configs, container states и image IDs/digests. Четыре running
  agent containers ссылаются на уже удалённые local image IDs; это честно записано
  как `image_available=false`, не скрыто. Manifest status:
  `complete_with_unavailable_image_ids_recorded`.
- P0 закрыт и разблокирует S5/S13 по D13; legacy table/SQLite deletion выполняются
  только отдельными срезами после этого архива.

### S7 (D5 #6): удаление Normalization legacy contour + один Dream scheduler

- Удалены `domain/models/requirements.py`, `services/extraction.py`,
  `engine/gates.py`, `storage/requirements.py` и их state-machine tests.
  `request_extraction` теперь создаёт только Parser-owned requirement; evidence
  выводится из golden tests при отсутствии отдельного списка, malformed input —
  typed `invalid_tool_arguments`.
- Dream закрывает extraction feedback по Parser `succeeded` + exact current release
  через публичный `RuntimeParser`; новый behavioral test это пинает.
- `requirement-list/show` читают transformation repository с parser filter;
  `requirement-action` удалён. Concurrent insert test мигрирован на Transformation.
- Runtime trigger/last-run helpers удалены: `RuntimeNormalization.dream` только
  review/apply, единый due/retry/baseline scheduler — `dream_runner`. SQLite naive
  regression использует реальный `as_utc_datetime`; domain checker обновлён на
  актуальные models (старые coordinated/requirements imports удалены).
- Удалены 34 legacy error codes + golden/boundary/dynamic pins обновлены.
  `ExtractionRequirementRecord`/migration физически остаются до S13 после P0;
  runtime readers отсутствуют. `.gitignore` игнорирует отдельный `.env.neuraldeep`.
- Проверки: focused 58; **Parser 215 fast + 78 db + 3 baseline**, **Normalization
  193 fast + 110 db + 2 baseline**; ruff/import-linter (5 kept)/pyright/domain-docs/
  error-code contracts зелёные. Provider live: Qwen chat `OK`, embedding 2560/unit.
  Полные live agent smoke будут выполнены на run-specific ресурсах, не старых
  hardcoded drop-schema scripts.

### S7 (D5b): общие durable requirement gates

- `agent_core.requirements` добавляет structural `RequirementEnvelope` Protocol,
  expected-revision CAS, allowed transitions, immutable payload/protected links,
  append-only history + release consistency и shallow/nested checkpoint merge.
- Parser/Normalization/Taxonomy repositories и controllers мигрированы; доменные
  модели не импортируют core. Release-specific closing gates остаются в owning storage.
- Проверки: **core 72**; focused Parser 4, Normalization 14, Taxonomy/Factory 11;
  полный **Parser 215 fast + 78 db + 3 baseline**, **Normalization 197 fast + 126 db +
  2 baseline**, **Taxonomy 324 fast + 6 db + 4 baseline**; ruff/import-linter/pyright
  и error contracts зелёные. Error emitters 251/291/325 после переноса в core.
- D5b позже закрыт удалением legacy contour (см. выше); на этом шаге фиксировался
  только перенос общих gates. Live smoke тогда ждал credential.

### S7 (D5 #5): единый runtime identity

- MP уже разделял internal `run_id` и external `runtime_run_id`; Factory теперь
  тоже всегда создаёт внутренний UUID вместо использования внешнего ID как run ID.
- External ID по-прежнему передаётся в trajectory/requirements; тест
  `test_native_authoring_separates_internal_run_and_external_runtime_ids` проверяет
  internal run в research/result и external ID в loop одновременно.
- RUNTIME/Taxonomy AGENTS и D5 #5 синхронизированы. Проверки: ruff/import-linter/
  pyright + **Taxonomy 324 fast + 6 db + 4 baseline** passed. Live acceptance
  отдельно отслеживается в S7 live verification и здесь не засчитывается.

### S7 (D11): общие loop state/tool ledger/budgets

- Добавлены `agent_core.loop` и `agent_core.limits`: `RunState`, `ToolOutcome`,
  parallel call registration/scan, repeated-failed-mutation kill guard, injected
  correction hooks, checkpointer partial recovery, общие model/tool/deadline codes,
  `limits_stop` и positive env integer validation.
- Parser/Normalization сохраняют domain-specific submit state в наследниках;
  Taxonomy и Factory используют `RunState` напрямую. Factory больше не импортирует
  приватные `_RunState`/`_scan_tool_messages` из MP loop.
- Локальные limits оставляют только env names/defaults и typed/env readers;
  доменные terminal/verdict/publication правила не переносились.
- Проверки: **agent_core 67**, Parser **215 fast + 78 db + 3 baseline**,
  Normalization **197 fast + 126 db + 2 baseline**, Taxonomy **323 fast + 6 db +
  4 baseline**; ruff/import-linter/pyright зелёные. Error emitters теперь 257/298/332
  после переноса в core; прежние warning 7/64 не выросли.
- Live acceptance выносится в S7 live verification ниже; на этом шаге он не
  засчитывался. Позже полученные credentials не меняют фактическую историю.

### S7 (D14): единый Qwen model/embedding profile

- Официальный Neuraldeep reference подтвердил IDs `qwen4-unlim-xl` и
  `qwen3-embedding-4b`. `agent_core.llm` задаёт общий 138k/16384 profile;
  `max_tokens=16384` проверен на реальном ChatDeepSeek constructor без network call.
- Parser/Normalization/Taxonomy используют один typed `Settings.from_env` path;
  temperature/max_retries/streaming восстановлены во всех wrappers. Defaults и
  `.env.example` обновлены; локальные GPT Lab `.env` владельца не изменены.
- `agent_core.embedding` проверяет 2560 dimensions для выбранной Qwen model до
  indexing; unknown custom models сохраняют прежнее поведение. Неиспользуемые
  `python-dotenv` dependencies Normalization/Taxonomy удалены, locks обновлены.
- Проверки: **agent_core 60**, Parser **215 fast + 78 db + 3 baseline**,
  Normalization **197 fast + 126 db + 2 baseline**, Taxonomy **323 fast + 6 db +
  4 baseline**; ruff/import-linter/pyright и error-code contracts зелёные.
- Provider smoke после получения credentials: Qwen chat ответил `OK`, embedding —
  2560 dimensions/unit norm. `/v1/limits` показал 30 RPM/3 inflight; +3/60 не
  подтверждено. Полный live agent smoke и provider reindex фиксируются отдельно;
  старый provider не подставлялся.

### S6: dual-mode CLI + D1b/D1c, срез завершён

- Taxonomy CLI получил `--mode native|mp` (default Native), общий `status`, `map`,
  `research`, `draft-publish`; MP-only search/draft-save отклоняются честно.
  Native map требует exact record metadata до runtime/case; MP authoring options
  сохранены. Global runtime mode и search mode разведены по `dest`.
- D1b: MP `target_mode` обязателен явно; `native` — только standalone mapping-only
  diagnostic, полный MP и Gateway требуют `mp`. Factory default Native сохранён.
- D1c: readiness Parser/Normalization/Taxonomy сообщает modes; Gateway
  `/health/ready` сверяет полную Native/MP матрицу и отклоняет mismatch/mapping-only
  HTTP 503 до ready. Compose config проверен.
- Добавлены `test_cli.py` (5) и Gateway `test_readiness.py` (4, включая 2 mode
  matrix cases); Gateway autouse fixture изолирует ambient `.env` mode в тестах.
- Проверки: ruff + pyright затронутых пакетов зелёные; Taxonomy error emitters 336
  (прежнее 64-code warning); **Taxonomy 322 fast + 6 db + 4 baseline**,
  **Normalization 196 fast + 126 db + 2 baseline**, **Gateway 39 passed**,
  Parser API 14 + **3 baseline**, `docker compose config --quiet` passed.
- S6 закрыт: runtime/authoring имена у всех агентов, `map_normalized`/`map_raw`,
  authoring controllers, dual-mode CLI, D1a/D1b/D1c. Следующий основной срез — S7.

## 2026-12-23

### S6 (Taxonomy): AuthoringNativeTaxonomy + AuthoringMpTaxonomy

- `FactoryResearchService` → `AuthoringNativeTaxonomy`; модуль перенесён в
  `services/authoring.py`. Это реальный controller `/v1/research`, finalize и replay.
- Функциональный `agent.suggest` заменён `AuthoringMpTaxonomy.research` в том же
  модуле: bound runtime, прежний bounded loop, recursion 400 и injectable factories.
  Старой compatibility-функции нет.
- API/CLI и fake runners используют новую bound-сигнатуру без повторного service
  argument; добавлен `test_authoring.py` на runtime binding/default budget.
- Удалены устаревшие coordinated claims из затронутого AGENTS; docs обновлены.
- Проверки: ruff + 4 import-linter contracts + pyright зелёные; error emitters 331
  (прежнее warning о 64 непокрытых кодах сохраняется); **Taxonomy 316 fast + 6 db +
  4 baseline passed**.

### S6 (Normalization): AuthoringNormalization

- Research-оркестрация перенесена из `RuntimeNormalization.research` в новый
  `services/authoring.py::AuthoringNormalization`; runtime сохраняет только
  deterministic execution/read models/publication/maintenance.
- CLI, ingestion и behavioral tests используют новый класс; низкоуровневый
  `agent.suggest` остаётся injected runner, как `run_observation` у Parser.
- Два DB-теста переведены со старого `service.research` patch на фактический
  `ingest.AuthoringNormalization` seam; старого метода больше нет.
- Services README/DREAM/HOW_IT_WORKS синхронизированы.
- Проверки: ruff + 5 import-linter contracts + pyright + error-code contract
  зелёные; **Normalization 195 fast + 126 db + 2 baseline passed**.

### S6 (D1a): канонический map_normalized + явный map_raw

- `RuntimeMpTaxonomy.map(parser_id, raw, context)` → `map_raw`; старого
  compatibility-имени `map` больше нет. Все library tests и README обновлены.
- `map_normalized(NormalizationResult, parser_release, normalization_release)`
  закреплён каноническим runtime/HTTP входом. Native `map(FactoryInput)` сохранён,
  потому что принимает typed input, а не RAW convenience.
- Решение записано в D1a; PLAN/NEXT синхронизированы.
- Проверки: ruff + import-linter (4 kept) + pyright зелёные;
  **Taxonomy 315 fast + 6 db + 4 baseline passed**.

### S6 (Parser): RuntimeParser + AuthoringParser

- Бывший модуль-фасад `services/runtime.py` преобразован в `RuntimeParser`:
  все 50 операций стали методами; публичный function-фасад не сохранён.
  Общий stateless-инстанс `runtime` используется Parser, Normalization и smoke
  consumers; snapshots/releases не кэшируются.
- Добавлен `services/authoring.py` с `AuthoringParser`: `/v1/research` и
  extraction-requirement research используют injected runner/factory; typed
  failures и поведение ответов сохранены. Golden requirement replay перенесён в
  `RuntimeParser.replay_extraction_requirement`.
- Мигрированы Parser agent/entrypoints/services/tests, Normalization aliases
  `registry_storage`/`parser_runtime`, связанные Runtime Gateway/MP SDK smoke
  scripts и services documentation. HTTP API стал тонким адаптером.
- При финальном consumer-grep найдены и исправлены пропущенные прошлыми rename
  ссылки в четырёх Factory smoke: `NormalizationService` → `RuntimeNormalization`,
  `FactoryService` → `RuntimeNativeTaxonomy`; Taxonomy docs синхронизированы.
- Проверки: ruff + import-linter + pyright зелёные у Parser/Normalization;
  error-code emitters 261/303; **Parser 215 fast + 78 db + 3 baseline**,
  **Normalization 195 fast + 126 db + 2 baseline**, **Taxonomy 315 fast + 6 db +
  4 baseline** passed. Runtime Gateway scripts ruff green.
- Parser не требовал live smoke: agent loop/prompt/model/agent_core не менялись.

### S6 (Normalization): переименование runtime сервиса

- `NormalizationService` → `RuntimeNormalization` (runtime `/v1/normalize`),
  механический rename по 23 файлам (normalization_agent + taxonomy_agent consumers).
- Проверки: ruff green обе; **normalization 195 fast + 126 db, taxonomy 315 fast + 6 db passed**.
- Parser приведён к той же схеме отдельным подшагом — см. S6 (Parser) выше.

### S6 (Taxonomy): переименование runtime/authoring сервисов

- Механический rename по всему пакету (33 файла):
  `TaxonomyService` → `RuntimeMpTaxonomy` (runtime MP mapping),
  `FactoryService` → `RuntimeNativeTaxonomy` (runtime Native/Factory).
  Это делает runtime-контур явным по D1 (Runtime/Authoring glossary).
- Проверки: ruff green; **315 fast + 6 db + 4 baseline passed** (taxonomy).
- Runtime Gateway Factory consumers и Taxonomy docs догружены в S6 (Parser) после
  финального grep по всем пакетам.
- Дальше (подшаги S6/S7): `map_normalized` canonical + `map_raw`, authoring-имена
  (AuthoringNativeTaxonomy/AuthoringMpTaxonomy), agent_core механика + Qwen XL.

### S3b (Taxonomy): удаление coordinated-швов

- Удалены `domain/models/coordinated.py`, `agent/prompts/taxonomy_coordinated.md`,
  `tests/test_coordinated_payload.py`.
- `CaseForm`: убран `coordinated_event`; `mp_formula` оставлен.
  `domain/models/__init__` — экспорт `COORDINATED_RUBACKUP_PARSER_ID`/
  `CoordinatedEventPayload` убран. `errors.py` — `taxonomy_coordinated_scope_forbidden` убран.
- `agent/modes.py`: `TargetMode=native|mp`, фильтры упрощены. `agent/tools.py` —
  убран `coordinated_event` + `target_mode in {mp,coordinated}`. `agent/loop.py` —
  `== "mp"`. `prompts/__init__.py` — убран coordinated prompt. `entrypoints/cli.py` —
  `--target-mode native|mp`.
- `services/cases.py` — убраны coordinated_event обработка/scope checks в
  `fill_form`/`case_status`/`submit`.
- Тесты: `test_agent_prompts.py` (mp-only prompt), `test_mp_sdk_tools.py`
  (убран CoordinatedEventPayload + coordinated_registry).
- Проверки: ruff green; **315 fast + 6 db passed** (taxonomy, native+mp без регрессий).
- Итог S3b по всем агентам: parser 215+78, normalization 195+126, taxonomy 315+6
  passed. Coordinated полностью удалён из всех трёх агентов.

### S3b (Normalization): удаление coordinated-швов

- Удалены `domain/models/coordinated.py`, `agent/prompts/registry_coordinated.md`,
  `tests/test_coordinated_payload.py`, `fixtures/prompts/system_prompt_coordinated.txt`.
- `CaseForm`: убраны `coordinated`, `coordinated_payload` + валидатор; `mp_formula`
  оставлен. `domain/__init__`/`models/__init__` — экспорт убран (CaptureReference и
  др. coordinated-типы). `errors.py` + `fixtures/error_codes.json` — coordinated-коды убраны.
- `agent/modes.py`: `TargetMode=native|mp`, фильтры упрощены. `agent/tools.py` —
  убраны coordinated-аргументы/коды/`target_mode in {mp,coordinated}`. `agent/loop.py` —
  убрана coordinated-ветка. `prompts/__init__.py` — убран coordinated prompt.
- `services/cases.py` — убрана coordinated-обработка в `fill_form`/outstanding/submit.
- `entrypoints/cli.py` — `--target-mode` теперь `native|mp`.
- `test_prompt_golden.py` — coordinated-тесты/части убраны.
- Проверки: ruff green; **195 fast + 126 db passed** (normalization, native+mp без
  регрессий).

### S3b (Parser): удаление coordinated-швов

- Удалены `domain/models/coordinated.py`, `services/coordinated.py`,
  `agent/prompts/registry_coordinated.md`.
- `CaseForm`: убраны `coordinated`, `coordinated_extraction` + валидатор;
  `mp_formula` оставлен (обычный MP). `domain/__init__`/`models/__init__` —
  экспорт убран. `errors.py` — 8 coordinated-кодов удалены.
- `agent/modes.py`: `TargetMode=native|mp`, убраны `_COORDINATED_ARGUMENTS`,
  `resolve_target_mode`; `case_tool_schema`/`case_argument_error` упрощены до
  mp_formula. `observation.py` — убраны `coordinated`/`_workflow_mode` и
  `run_coordinated_observation`. `cli.py` — убран `make_coordinated_agent`.
  `validation.py` — убран `check_coordinated_extraction`. `tools.py` — убраны
  coordinated-аргументы/submit-гейт/коды. `prompts/__init__.py` — убран
  coordinated prompt + `resolve_target_mode`.
- `services/cases.py` — убрана coordinated-обработка в `fill_case`/`case_status`.
- Тесты: удалены `test_coordinated_payload.py`, `system_prompt_coordinated.txt`;
  coordinated-части в `test_mp_sdk_tools`, `test_agent_boundary`, `test_case_form`,
  `test_standalone_runtime`, `test_prompt_golden` (+ недостающие pytest imports).
- Проверки: ruff green; **215 fast + 78 db passed** (parser, native+mp без
  регрессий). Baseline parser **3 passed**.

### S4: удаление Rust crate

- `src/rust_log_data_plane` заархивирован в `archives/rust_log_data_plane-2026-12-23.tar.gz`
  (исключён `target/`), read-back подтверждён, удалён из дерева.
- `docs/refactoring/AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` остаётся отдельным треком (уже помечен как
  план, не реализация).
- `MPSIEM_RUST_ROOT` указывает на Saturn mpsiem-библиотеку (не на crate) —
  converter-тесты не затрагиваются; `test_container.py` имеет отрицательный
  assert (`rust_log_data_plane not in compose`) — не сломан.
- Обновлены `.gitignore`, `src/.dockerignore`, package-таблицы в `README.md` и
  `src/parser_agent/README.md` (удалены/помечены web, coordinated, rust).
- Root `AGENTS.md` и исторический `REFACTORING.md` (git history) sync — отложено в S14.
- Проверки: crate архивирован read-back; runtime-кода crate не импортировал.

### S3a: архивация coordinated_workflow + rule_orchestration

- Заархивированы `src/coordinated_workflow` → `archives/coordinated_workflow-2026-12-23.tar.gz`
  и `src/rule_orchestration` → `archives/rule_orchestration-2026-12-23.tar.gz`
  (исключены .venv/кэши/tmp/.env), read-back подтверждён.
- `src/runtime_gateway/scripts/smoke_docker.py` архивирован (git rm): он сидировал
  synthetic RuBackup через `rule_orchestration` (`synthetic_rubackup_603_spec` +
  `NativeBackend.lower`) — после удаления библиотеки его seeding невозможен.
  Это RuBackup combined-authoring smoke; базовый runtime-flow покрывается
  `runtime_gateway/tests/test_api.py` и factory-smoke.
- `checks/check-fast.ps1`: удалены шаги `rule_orchestration` и
  `coordinated_workflow`. `compose.yaml`/CI на пакеты не ссылаются.
- Решение D3a владельца: «архивируй coordinated + rule_orchestration».

### S2: минимальный доверенный behavioral baseline

- Зарегистрирован маркер `baseline` в parser/normalization/taxonomy pyproject.
- Помечено 9 behavioral-тестов по контрактам REFACTORING §12.3: cross-agent flow
  (taxonomy MP event), Native Factory event (genesis+execution), publish/replay/
  read-back (parser/normalization), release lifecycle, requirement exchange
  (reverse chain close), traces/feedback/findings, no-side-effects-on-error.
- Документ `docs/refactoring/index.md` (запуск `pytest -m baseline`, покрытие,
  ограничения).
- Проверки: collect-only по всем агентам корректен; прогон — parser **3 passed**,
  normalization **2 passed**, taxonomy **4 passed** (вкл. Native Factory genesis
  на изолированной parser_test). Исправлены недостающие `import pytest` в
  test_agent_authoring/test_normalization_service/test_runtime (иначе каскад
  NameError при коллекции).

### S1 (часть): smoke-скрипты — run-specific ресурсы и сохранение volumes (D7)

- 7 smoke-скриптов (`smoke_docker`, `smoke_factory_docker`,
  `smoke_factory_runtime_docker`, `smoke_factory_research_docker`,
  `smoke_authoring_docker`, `explore_factory_second_family_docker`,
  `checks/smoke-logicore-export.py`): unique per-run Compose project и
  report/outputs (uuid suffix) — повторный запуск не переиспользует stale data и
  не перезаписывает прошлые отчёты; `down -v --remove-orphans` →
  `down --remove-orphans` (volumes/диагностика сохраняются, контейнеры останавливаются).
- Docstring'и обновлены под D7. `explore_factory_second_family_docker` использует
  `RUN_ID`/`compose` из `smoke_factory_research_docker`.
- Проверки: ruff green по всем скриптам; `py_compile` OK; фактический `down -v`
  больше не встречается (остался только в комментариях). Docker-smoke **не
  запускались** (тяжёлые/destructive) — проверка синтаксиса/линта, не live-прогон.

### S1 (часть): явная категория `infra`/`opt-in` для env-gated тестов

- Зарегистрирован маркер `infra` в `taxonomy_agent/pyproject.toml` и
  `mpsiem_xp_converter/pyproject.toml`.
- Помечены: `taxonomy test_factory_clickhouse.py` (`db`+`infra`, ClickHouse),
  `converter test_eventlog_set_report.py::test_report_on_eventlog_set` (`infra`,
  EVENTLOG_SET_DIR), `converter test_field_cast_runtime.py::test_generated_field_casts_in_saturn`
  (`infra`, MPSIEM_RUST_ROOT).
- Routine gate исключает `infra` (не тихий skip): `check-fast.ps1` taxonomy
  `not db and not infra`, converter `not infra`; `check-db.ps1` taxonomy
  `db and not infra`; justfile taxonomy/converter синхронизированы. Отдельный
  запуск — `pytest -m infra`.
- Проверки: collect-only подтверждает фильтры (taxonomy `not db and not infra` → 320,
  `infra` → 1, `db and not infra` → 6; converter `not infra` → 3781, `infra` → 2);
  converter fast **3781 passed**; taxonomy fast **316 passed + 4 failed** — падения
  из-за ambient `TAXONOMY_MODE=mp` в shell (D12, env-изоляция — scope S11), с чистым
  env те же 4 теста **passed**. Не связано с правками.

### S1 (часть): retention не удаляет `running`-трейсы

- Во всех трёх агентах `prune_traces` (`parser/storage/observation_traces.py`,
  `normalization/storage/traces.py`, `taxonomy/storage/traces.py`) теперь удаляет
  только завершённые (`succeeded`/`failed`) сверх retention; `running` и прочие
  не-терминальные статусы сохраняются (D7 — активная работа не удаляется).
- Behavioral-тесты: `parser test_trace_analysis.py::test_trace_retention_preserves_running_traces`,
  `normalization test_traces.py::test_retention_preserves_running_traces`,
  `taxonomy test_traces.py::test_retention_preserves_running_traces`.
- Проверки: ruff + import-linter green (parser 4, normalization 5, taxonomy 4 kept);
  parser `test_trace_analysis.py -m db` **5 passed**; normalization `test_traces.py`
  **3 passed**; taxonomy `test_traces.py` **3 passed**.

### План вертикальных срезов + независимое ревью

- Написан `docs/refactoring/PLAN-slices.md` (P0 + S1–S14) под принятые решения.
- Прогнан через независимое ревью чистым субагентом; найдено 5 блокеров (нет
  baseline-среза, нет среза Logicore/D4, D2 не операционализирован, D5 не учтён,
  приёмка ошибочно §15.1–15.11 вместо 17 критериев). Все блокеры и 15 рекомендаций
  внесены в v2.
- Закрыт D5 (почти полный паритет) — внесён в v3: добавлен срез S8 (Taxonomy
  Dream/Outbox + Factory analysis), Factory CLI в S6, runtime ID в S7.
- **D13 — владелец разрешил весь план (P0 + S1–S14), включая destructive-операции.**
  Начало реализации — S1 (после проверки `git status` и read-only инвентаризации
  живых ресурсов). Остались решение-гейты: D3a (rule_orchestration),
  D1a/D1b/D1c, под-вопросы D2/D6 — на своих срезах.

### Пройдены открытые решения D1–D14 с владельцем

Собраны и записаны в `DECISIONS.md`:

- D1 — схема нейминга Runtime/Authoring принята;
- D2 — MP reference: обе версии (8.0 и 28.0);
- D3 — coordinated заархивировать/удалить (вместо него х2 по агентам и СУБД);
- D4 — Logicore Export сохранить (вторая по важности фича);
- D6 — отдельная СУБД/registries/volumes на режим (Native ≠ MP);
- D7 — целевая политика сохранения (REFACTORING §11);
- D9 — удалить `rust_log_data_plane`; `docs/refactoring/AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` —
  отдельный трек;
- D10 — единый общий ERROR_CATALOG/обработка ошибок + короткие доки;
- D11b — оставить pyright и ужесточить (не mypy);
- D12 — целевая система тестов + явный infra/opt-in для env-gated тестов;
- D14 — Qwen ∞ XL (138k/16k) + 3 потока (итого 6 потоков, 60/мин).
- D5 — почти полный паритет: добавить Taxonomy Dream/Outbox, Factory analysis,
  Factory CLI для обоих режимов, унифицировать runtime ID и Normalization
  контуры; исключение — Factory локальный reuse-поиск.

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

### S10: единый ERROR_CATALOG и behavioral error handling — 2026-12-25

- Ранние шаги `1fa8132`, `06ac69e`, `4f4d9bb`: incremental trace isolation, dynamic remainder recovery,
  probe/lease catalog entries. `a166659` добавил Exchange request/resolution contracts во все три агента;
  `1e1abbd` закрыл 11 Normalization validation emitters с golden catalog regressions.
- `3b43d17` зарегистрировал `factory_case_verdict_mismatch` и устранил bypass structured verdict через
  `recovered_terminal`: wrong/blocked response после submit больше не маскируется успехом, short acknowledgement
  остаётся допустимым. Taxonomy **203 fast + 177 DB**.
- Live project `4c3e1a9a` / runtime `38dd8fd3a8dc4f21bb067b655bdad175` выявил отдельный unchanged-reuse
  failure; `8c5a5b7` разрешил close без нового draft только после exact active hash + fresh capability read-back.
  Повторный smoke полностью зелёный: Normalization release 2, Factory release 1, 11 captures/14 normalized
  values, compatible variant без stale constants, restart/replay, complete-event read-back и zero open feedback.
- `2b7c052` научил общий checker принимать полный dynamic literal (`invalid_ip:...`) как behavioral coverage;
  Taxonomy warnings **63 → 24**. `075cd32` закрыл Parser requirement guards и удалил мёртвые typed codes:
  Parser **299 passed**, zero missing-code warnings. `028358b` закрыл оставшиеся 24 Taxonomy operational
  emitters: **207 fast + 185 DB**, zero warnings.
- `5220dae` и `58d89d7` закрыли Normalization domain/engine/operational emitters и удалили
  `tests/fixtures/error_codes.json` плюс declarative operational set. Итог — **351 passed**, **222 local + 21
  external codes** и **267 AST emitters** без self-referential fixture и без warnings.
- `71ddcb5` вынес идентичные `completion_recovery`/`final_content` в `agent_core`, сохранил wrapper names и
  JSON envelope, убрал duplicate `ErrorSpec` из Normalization. Проверки: agent_core **82**, Parser **299**,
  Normalization **351**, Taxonomy **207 fast + 185 DB**; root fast зелёный по всем активным пакетам,
  root DB зелёный: **83 Parser + 193 Normalization + 185 Taxonomy + 39 Gateway**.
- Ограничения доказательства: `smoke_authoring_docker.py` остановлен до LLM отсутствием official MP SDK.
  Три Native live-запроса к провайдеру завершились OpenAIRateLimitError 429 (`002690d0`, `d997c3e1`,
  `a91f4c2e`); это не считается product acceptance и не скрывается. Успешный Native Factory run выше
  подтверждает pre-change operational path, full owning suites подтверждают текущие изменения.

### S11: common/Native/MP/reference/cross-agent — 2026-12-25

- `9274cdd` ввёл marker axes и отдельный `check-reference.ps1`: runtime **5 passed mp_siem_8.0** и
  **2 passed mp_siem_28.0**, без изменения default 8.0 fixture. После расширения классификации те же отдельные
  процессы дают **96 passed 8.0** и **102 passed 28.0**.
- `59f30be` выделил `check-mp.ps1` из common+Native fast. Итоговый `check-mp`: **7 Parser + 4 Normalization +
  19 Taxonomy**; official Linux `rcc`/`normalizer-cli` acceptance отдельно не заявляется. `check-native.ps1`:
  **3 Parser + 2 Normalization + 129 Taxonomy**. `check-cross-agent.ps1`: **1 Normalization + 1 Native Taxonomy +
  44 Runtime Gateway + 2 MP Taxonomy**.
- Factory files отмечены `native`; MP/XP, AST и runtime references — `mp` и/или `reference_mp_siem_*`.
  Смешанные `api`, `cli`, `agent_prompts`, `ingestion`, `postgres`, `analysis` классифицированы по функциям;
  cross-mode comparisons оставлены common и выполняются один раз. Parser acceptance автоматически получает
  `native`, process env сохраняет явно выбранный режим вместо принудительного native.
- Root common fast: **207 Parser + 153 Normalization + 17 Taxonomy**, другие активные пакеты зелёные.
  Root common DB: **82 Parser + 191 Normalization + 26 Taxonomy**. Gateway полностью вынесен в
  `check-cross-agent.ps1`, поэтому пустой common suite/pytest exit 5 устранён без ослабления фильтров.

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
