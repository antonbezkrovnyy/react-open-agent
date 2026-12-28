# План программы: конфигурация, разделение режимов, параллельная верификация корпусов

Статус: активный план текущей программы (`GOAL.md` в корне). Составлен по read-only аудиту
2026-12-27 (четыре независимых аудита: конфигурация, границы native/MP, инвентарь корпусов,
карта оркестрации) и закрыт независимым ревью (замечания внесены — см. историю ревизий).
Статус программы — `index.md`; evidence — append-only `PROGRESS.md`; автономные решения —
`DECISIONS.md` (D-P1…D-P5). Прогресс по задачам отмечается прямо в этом файле по ходу работы.

## История ревизий

- v1 — план по четырём аудитам.
- v2 — внесены замечания независимого ревью: (1) ленивые SDK-импорты нужны в `services/mp/*`
  и `agent/mp_tools.py` всех агентов, не только в тестах; (2) fallback `PARSER_SEMANTIC_MODE`
  сохранён как документированный seam (гейты на нём завязаны); (3) аудит потребителей
  `*_ENV_FILE` перед flip-ом приоритета; (4) runner-пакет включён в гейты (T4.1b);
  (5) D-P1…D-P5 записаны в `DECISIONS.md`; (6–15) уточнения T2.1/T2.2/T2.4/T2.5, критерии
  T4.4, порядок T3.3, судьба `positive_int`/`config_value`, предел провайдера (D14: 6 inflight
  подтверждено; GOAL-бюджет 12 упирается в провайдера — замеряется и документируется в T4.5).

## 0. Фактическая база (из аудита, не выдумывать)

- **Конфигурация.** Полный typed Settings + env-file-селектор + catalog-тест есть только у
  parser (`config.py`, `SETTINGS.md`, `tests/test_container.py`). Normalization/Taxonomy —
  4 механизма: parser-шов (`Settings.config_value`), собственные `ApiSettings` (env > файл),
  ручной `os.getenv` в `storage/db.py` и `services/semantic.py`, untyped `positive_limit`
  с расходящимися reader'ами (normalization — dotenv-чувствительный, taxonomy — нет).
  Дублирование ×3: `make_model`, `agent_limits`, `embedding_client`, `_semantic_mode`,
  `database_url()`, `public_dict()` ×5, `GIT_COMMIT` ×3. Мёртвое: `Settings.positive_int`,
  `PARSER_RUN_NAME`/`PARSER_TRACE_PATH` в normalization `.env.example`. Недокументировано:
  `NORMALIZATION_AGENT_MAX_*`, `TAXONOMY_SEMANTIC_MODE`; у taxonomy нет `.env.example`.
  Приоритеты противоречивы: parser «файл > env», остальные «env > файл».
- **Режимы.** Сканер `check-mode-boundaries.py` (AST, 3 пакета) не видит транзитивные
  цепочки и режимные ветки. Главная находка: **native-процесс Taxonomy физически грузит
  `mp_siem_sdk`** по module-level цепочкам (`agent/__init__.py:3` → `agent/loop.py:29` →
  `services/mp/artifacts.py:9`; `entrypoints/dream_runner.py:18`; `services/{dream,analysis}.py`;
  `services/authoring.py` → `agent.loop`). Аналогичные module-level SDK-импорты живут в
  `services/mp/*` и `agent/mp_tools.py` всех трёх агентов — их ленификация обязательна для
  «native без MP SDK». Режимные сущности в нейтральных слоях: `parser storage/ingestion.py:49`
  (ветка legacy-идентичности), `taxonomy storage/mp_artifacts.py` (MP-репозиторий вне
  mp-локации), MP-доменные типы в shared-слоях normalization (`engine/parser_contract.py:5`,
  `services/runtime_base.py:20`, `workbench.py:15`, `publication.py:8`), `taxonomy
  engine/mp/siem.py` (разрешённая mp-локация). Гейты: check-native падает на коллекции без
  python-пакета `mp_siem_sdk` (module-level импорты в MP-тестах и в `services/mp/*`);
  корпуса check-mp не трогает (проверено grep).
- **Корпуса.** `test_data/` = 10 файлов, 12352 строки (сверено), все untracked. Ровно один
  дубликат: `artifact_cisco_firewall.log` байт-идентичен копии в
  `src/parser_agent/tests/data/` (4 tracked-потребителя + 4 tmp-скрипта указывают на копию).
  Остальные 9 файлов ниоткуда не читаются. Состав семейств: `cybercamp_art_audit` 1 семейство
  × 19 audit-типов (859 полных событий); `edr_av` 2 вендора / 3 группы (CEF Manager 876,
  CEF Agent 256, Symantec 997 с 3 подформатами); `paloalto` TRAFFIC 916 + THREAT 84,
  5 устройств; `cisco` 3 семейства / 6 msgid-групп (→ 11 парсеров, известно); малые файлы
  1 семейство каждый, у `mail_communigate` ~10 модульных подформатов. У 4 файлов в GOAL.md
  имена без префикса `artifact_`, на диске — с префиксом (GOAL не точен, диску верить).
- **Оркестрация.** Публичные входы: parser/normalization/taxonomy `POST /v1/research`
  (синхронные LLM-прогоны), parser `POST /v1/observations`, gateway `POST /v1/process`.
  Глобального лимитера LLM-конкурентности нет; 429-бэкоффа нет (только встроенные ретраи).
  In-process локи публикаций/реиндексации; advisory-локи делают workers single-instance;
  пулы SQLAlchemy дефолтные (5+10). Прототип раннера — `src/parser_agent/tmp/run_full_mp_corpus.py`
  (bounded queues, per-parser_id RLock, resume через START/END, append-only progress) и
  `src/runtime_gateway/scripts/smoke_authoring_docker.py` (per-run compose-проект,
  `docker compose port`). Zero open feedback = пустые `status='open'` в трёх feedback-таблицах,
  проверяется `GET /v1/feedback?status=open`. Dream закрывается через CLI агентов.
- **Провайдер.** D14/PLAN-slices: подтверждённый предел провайдера — 6 inflight-запросов;
  GOAL-бюджет 12 потоков — целевая утилизация, фактический предел замеряется прогона́ми
  (429 → backoff), числа фиксируются в `PARALLEL_PIPELINE_DESIGN.md`.

## 1. Решения по умолчанию (автономный режим, владелец может пересмотреть)

Записаны в `DECISIONS.md` как D-P1…D-P5.

- **D-P1. Канонический источник корпусов — `test_data/` в корне, коммитится в git**
  (дефолт GOAL.md). Дубликат `src/parser_agent/tests/data/artifact_cisco_firewall.log`
  удаляется после перевода потребителей на корневой путь. `test_data/` не редактируется.
- **D-P2. Параллельный конвейер — отдельный runner-пакет вне gateway** (дефолт GOAL.md):
  новый пакет `src/pipeline_runner` (host-процесс, только публичные HTTP/CLI агентов,
  своих таблиц нет; resume-журнал — append-only файл).
- **D-P3. Единый приоритет конфигурации — как в GOAL.md:** явный аргумент вызова →
  process env → env-файл → code default. Это меняет исторический parser-приоритет
  «файл > env» (документирован в SETTINGS.md) на общий. Обязательное следствие: env-файл
  добавляет значения, но **не перекрывает process env** — все потребители `*_ENV_FILE`
  (смоки, check-скрипты, compose.local) проверяются задачей T1.8 на ambient-конфликты;
  положительная сторона flip: явный env гейтов детерминированно побеждает протухший `.env`.
- **D-P4. Швы режимов.** MP-доменные типы (данные, не ветки) в shared-слоях normalization
  и `taxonomy engine/mp/` остаются как осознанные швы с обоснованием (контрактные типы
  обоих режимов) — фиксируются в DATA_CONTRACTS.md; ветка в `parser storage/ingestion.py:49`
  — legacy-идентичность миграции 0009, документируется и уходит в S13. Fallback
  `PARSER_SEMANTIC_MODE` → `NORMALIZATION_SEMANTIC_MODE`/`TAXONOMY_SEMANTIC_MODE` сохранён
  как документированный seam (на нём завязаны check-скрипты и conftest).
- **D-P5. MP_SIEM_SDK_PROFILE в compose-оверлеях**: root берёт его из `TAXONOMY_REFERENCE`
  (один селектор reference на весь MP-контур), parser-оверлей — из собственной переменной.
  Расхождение документируется, не унифицируется (поведение MP не меняется).

## 2. Декомпозиция задач

Формат: ID — задача — критерий приёмки — статус. Статусы: `todo` / `doing` / `done` / `blocked`.
После каждой задачи — строка evidence в `PROGRESS.md` (не постфактум).

### T0 — программная обвязка

- **T0.1** План + независимое ревью субагентом + правка замечаний. **Критерий:** ревью
  без блокирующих замечаний или они закрыты. — `done` (v2, замечания 1–15 внесены)
- **T0.2** Обновление `index.md`, `PROGRESS.md` и запись D-P1…D-P5 в `DECISIONS.md`. — `done`
- **T0.3** Декомпозиция выполнена, статусы ведутся в этом файле по ходу. — `done`

### T1 — цель 1: унификация конфигурации в agent_core

- **T1.1** `agent_core.settings`: общий typed-механизм — база `AgentSettingsBase`
  (pydantic-settings, frozen, extra=ignore), загрузка с приоритетом D-P3
  (init > env > dotenv > default), выбор env-файла (явный аргумент → `<PREFIX>_ENV_FILE`
  → `.env`), fingerprint-кэш (path, mtime, env), обязательные поля, `require_postgres_url`,
  `public_settings_dict`, `settings_aliases`, `dotenv_values_cached`.
  **Критерий:** модуль в agent_core, ruff+pytest+pyright (новые файлы) ядра зелёные,
  домены не импортированы. — `done`
- **T1.2** Parser переводится на общий механизм: `from_env` поверх ядра, приоритет D-P3,
  удаление `Settings.positive_int` (вместе с его test-пином), `config_value`/
  `bind_external_adapters` — env-first и для MP-имен (задокументировано). Обновить тесты,
  пинавшие «файл > env», SETTINGS.md («Правила чтения»), `.env.example` (EMBED_BATCH_SIZE /
  EMBED_SEARCH_TIMEOUT_SECONDS вместо PARSER_-префиксованных). **Критерий:** `just check` +
  тесты конфигурации + fast-гейт зелёные, catalog-тест зелёный. — `done`
- **T1.3** Normalization: один typed `Settings` поверх ядра (env-файл `NORMALIZATION_ENV_FILE`):
  + `NORMALIZATION_DATABASE_URL`, бюджеты/compaction, `NORMALIZATION_SEMANTIC_MODE`, API-поля.
  Убрать `os.getenv` из `storage/db.py`, untyped `positive_limit` из `agent/limits.py`;
  `ApiSettings` исчезает (без compat). EMBED-блок и AI-провайдер остаются у parser Settings
  (документированная библиотечная поверхность); embedding_client соседей получает
  `EMBED_TIMEOUT_SECONDS`/`EMBED_MAX_RETRIES` вместо hardcoded 30/2. Fallback
  `PARSER_SEMANTIC_MODE` сохранён (D-P4). **Критерий:** grep по пакету — 0 `os.getenv`
  вне тестов/документированных seam-ов; `just test` зелёный. — `done` (fast 157 passed,
  pyright 0; db-сьют в общем check-db прогоне)
- **T1.4** Taxonomy: то же (`TAXONOMY_ENV_FILE`, `TAXONOMY_DATABASE_URL`, бюджеты,
  `TAXONOMY_SEMANTIC_MODE`), budgets становятся dotenv-чувствительными как у остальных
  (снятие противоречия 4.4 аудита). **Критерий:** аналогично T1.3. — `done` (fast/common
  17 passed, pyright 0, catalog-тест зелёный)
- **T1.5** Catalog-тест полноты у всех трёх агентов по `Settings.model_fields`:
  каждый alias есть в `.env.example` и в `SETTINGS.md` пакета (обобщение parser-теста).
  **Критерий:** тесты в трёх пакетах зелёные; у normalization/taxonomy появились
  `.env.example` и `SETTINGS.md`. — `done`
- **T1.6** Документация и чистка: `SETTINGS.md` normalization/taxonomy (полный каталог:
  env, compose-only, caller-controlled, code-owned; seam-ы `PARSER_AI_*`/`EMBED_*`/
  `PARSER_SEMANTIC_MODE`-fallback), обновление parser SETTINGS.md, корневые `.env.example`
  (удалить мёртвые `PARSER_RUN_NAME`/`PARSER_TRACE_PATH` из normalization-файла, добавить
  недостающие), compose-дефолты (400/3600) помечены как deployment-настройки.
  **Критерий:** карта «какая настройка где живёт и почему» в трёх SETTINGS.md. — `doing`
  (normalization/taxonomy SETTINGS.md + .env.example готовы; parser compose-секции pending)
- **T1.7** Живой smoke всех трёх агентов после правки ядра: отдельные compose-проекты,
  живой провайдер, фидбеки разобраны; критерий включает `provider_mode == semantic`
  (ловит молчаливую lexical-деградацию) и отсутствие ambient-конфликтов env-файла.
  **Критерий:** smoke-трассы + 0 открытых фидбеков. — `todo`
- **T1.8** Аудит потребителей `*_ENV_FILE` (flip D-P3): grep `PARSER_ENV_FILE`/
  `NORMALIZATION_ENV_FILE`/`TAXONOMY_ENV_FILE` по checks/, tmp/, compose, smoke-скриптам;
  каждый смок при старте сбрасывает конфликтующие ambient-переменные или передаёт явные
  аргументы. **Критерий:** список потребителей + правки смоков; в SETTINGS.md зафиксировано
  «env-файл добавляет значения, но не перекрывает shell env». — `todo`

### T2 — цель 2: разделение native/MP («развиваются параллельно»)

- **T2.1** Физическая независимость native от MP SDK: (а) module-level MP-импорты → ленивые
  в taxonomy (`agent/loop.py`, `entrypoints/dream_runner.py`, `services/dream.py`,
  `services/analysis.py`); (б) module-level `mp_siem_sdk`-импорты → ленивые в
  `services/mp/*` всех трёх агентов (`agent/mp_tools.py` остаются module-level — это
  MP-only модули, импортируемые лениво и только в MP-режиме; schema-декорация требует
  имени); (в) subprocess-тест с meta_path-блокировкой SDK в каждом агенте
  (`tests/test_native_sdk_independence.py`); (г) MP-тесты — `pytest.importorskip`
  перед SDK/mp_tools-импортами (честный skip без пакета, полный прогон в check-mp).
  **Критерий:** subprocess-тесты зелёные у всех трёх. — `done`
- **T2.2** Расширение `check-mode-boundaries.py`: (а) импорты `<pkg>.domain.mp` /
  `<pkg>.engine.mp` вне mp-файлов — нарушение; `_is_mp_file` проверяется ДО neutral-root
  exempt (ревью №6); (б) детекция режимных веток `if ... == "mp"` / `target_mode` в
  нейтральных слоях domain/engine/storage; (в) allowlist — по полному grep-списку
  фактических импортёров (ревью №8: `taxonomy entrypoints/api.py:24` и др.), не «что
  нашлось при реализации». **Критерий:** сканер ловит намеренно внесённые нарушения
  (негативные кейсы), fast-гейт зелёный. — `done` (self-test 8/8; allowlist: осознанные
  швы MP-домена в shared-слоях + composition roots + режимные ветки parser storage /
  taxonomy scope)
- **T2.3** Независимость гейтов: (а) check-native — шаг `Invoke-IndependenceStep`
  (subprocess-тест с заблокированным SDK) перед native-сьютами; (б) check-mp — шаг
  `checks/check-mp-no-native-corpus.py` (mp-тесты не ссылаются на `artifact_*`/
  tests-data). **Критерий:** оба шага в скриптах гейтов, зелёные. — `doing`
  (скрипты обновлены; верификация — прогонами check-mp/check-native)
- **T2.4** Физические перемещения по границам: `taxonomy storage/mp_artifacts.py` →
  `storage/mp/artifacts.py` (импортеры `services/mp/{artifacts,publication}.py`
  обновлены, allowlist-запись сканера снята) + MP-доки/SDK маунты и `MP_SIEM_DOCS_DIR`
  из базовых compose (корневой и standalone parser) → `compose.mp.yaml`; корневой
  `AGENTS.md` обновлён (`storage/mp/` — MP-локация). **Критерий:** compose config
  валиден в native (без MP-материалов) и mp-оверлеях; `check-mp.ps1` зелёный. — `doing`
  (compose config проверен; гейты — в T2.6)
- **T2.5** Карта осознанных швов — DATA_CONTRACTS.md/DECISIONS.md: MP-доменные типы в
  normalization shared-слоях, `engine/mp/siem.py`, ветка legacy-идентичности parser storage,
  fallback `PARSER_SEMANTIC_MODE`, общие механизмы agent_core; плюс явные пункты аудита
  DB-схем/scope (разделение по БД/таблицам, `storage/scope.py`) и промптов/mode-specific
  instructions (ревью №10). **Критерий:** документ обновлён с обоснованиями. — `todo`
- **T2.6** Прогон гейтов до/после: `check-fast`, `check-native`, `check-mp`,
  `check-mode-boundaries` на всех пакетах. **Критерий:** все зелёные, MP-поведение
  не изменилось. — `todo`

### T3 — цель 3: параллельная native-верификация 10 корпусов

- **T3.1** Канонизация корпусов (решение D-P1): коммит `test_data/` (10 файлов), перевод
  4 tracked-потребителей (`cisco_registry.py`, `test_release.py`,
  `test_mapping_evidence.py`, DREAM.md) и 4 tmp-скриптов на корневой путь, удаление
  копии из `src/parser_agent/tests/data/`; один осознанный коммит. Запись D-P1 в
  DECISIONS.md. **Критерий:** дубликата нет, parser fast + taxonomy test_mapping_evidence
  зелёные, `test_data/` в git. — `doing` (правки готовы, 212+4 passed; коммит после
  полного прогона parser)
- **T3.2** Оценка бюджета 9 семейств (tokens/время) от Cisco-базлайна (числа T3.3):
  авторинг Cisco: 852s wall на 11 parser IDs / 3 семейства; полный replay 333s / 1752 строк
  (без LLM). Для 9 новых файлов (состав из аудита): ~60-80 структурных семейств суммарно
  (cybercamp_art_audit ~19 audit-типов, edr_av ~5-7 подформатов, paloalto ~5 csv-форм,
  малые файлы 1-2); ≈ 3 LLM-цикла на семейство (parser/normalization/taxonomy) →
  ~150-250 LLM-циклов × 60-120s; при подтверждённых ~6 inflight у провайдера (D14) и
  бюджете ≤12 — wall-оценка ~1.5-3.5 часа + replay-стадии (7187+2129+1000 строк
  детерминированно, параллельно по семействам). Точные числа — в
  `PARALLEL_PIPELINE_DESIGN.md` по факту прогона. **Критерий:** числа записаны до
  прогона. — `done` (оценка выше; фактическая утилизация — T4.4/T4.5)
- **T3.3** Cisco-регрессия (b): детерминированный replay принятого acceptance-состояния
  на живом `parser_test` (без LLM-authoring): parser 1752/1752, normalization/taxonomy
  replay, сравнение с manifests закрытого acceptance. Запускается сразу после T3.1 —
  ранняя проверка перевода потребителей и источник базлайна для T3.2.
  **Критерий:** числа совпали с `index.md` (11 parser IDs / 1752 строки / release 1/12/55),
  0 фидбеков. — `doing` (диагноз исправлен: дефект был в runner — normalization получала
  парсер представителя семьи вместо собственного покрывателя строки; фикс 9e8b508,
  регресс-тест ловит старый код. **cisco-final4: авторинг 12/12 семей** — включая все 4
  вчерашних падающих (`0884dd1b` 766/766, `61e0feb0` 945/945, llm≈11 суммарно); replay
  того же прохода упал `mapping_missing` на квиесцентной БД — маппинги привязаны к номеру
  релиза и протухли от публикаций самого авторинга (D-P8). Идёт финальный сходящийся
  проход cisco-final5: его авторинг пересоздаёт маппинги, его replay — детерминистичен)
- **T3.4** Авторинг 9 семейств с нуля через runner (c/d): parser → normalization →
  taxonomy на отдельных compose-проектах/БД, параллельно по семействам/стадиям/батчам;
  deterministic replay всех строк каждого файла (второй проход authoring=never);
  lost captures = 0; сводка по каждому файлу (parser IDs, releases, фидбеки).
  Систематический отказ семейства — максимум 2 повторных исследования, дальше честный
  `blocked`. **Критерий:** по каждому из 9 файлов — полный replay всех строк и
  0 открытых фидбеков; сводка в PROGRESS.md. — `partial/blocked` (остановлено по запросу
  владельца: artifact_edr_av — 2 попытки, blocked с задокументированными стенами
  (контекст 138k, движковые ограничения CEF-грамматики, codec↔контракт); wave-2
  paloalto/unix/auditd остановлены посреди прогона (журналы для resume); остальные
  файлы не стартовали. Механизм runner работает end-to-end — доказано на cisco)
- **T3.5** Уникальные механизмы в бою (e): dream-прогоны после corpus-прогонов с
  пройденными гейтами (equivalence/verification/publication) у всех трёх агентов;
  триаж каждого report; реальный request-поток taxonomy → normalization → parser,
  закрытый replay-ом. **Критерий:** dream-манифесты/артефакты, триаж-записи,
  exchange/requirement записи + трассы в PROGRESS.md. — `done` с оговорками
  (parser-dream: feedback inbox 0, verification 1772 covered / 0 unresolved, компакция
  release 14; normalization-dream: release 34, 8 review-профилей; taxonomy-dream:
  review succeeded, публикаций нет — 21 фидбек остаются как документация границ;
  localization-dream упал на schema-ошибке модели (null в переводах) — в триаж;
  request-поток: 7/8 normalization requirements succeeded с полным закрытием
  create→execute→replay/read-back в живых research)

### T4 — цель 4: рабочий параллельный конвейер

- **T4.1** Пакет `src/pipeline_runner` (D-P2, запись в DECISIONS.md): config (env `RUNNER_*`),
  HTTP-клиенты агентов, загрузка корпуса, группировка строк в семейства/батчи по структурной
  подписи (консервативно: неизвестное — отдельный батч), per-family authoring-локи.
  **Критерий:** ruff/pyright/tests пакета зелёные; импортирует только публичные HTTP/CLI. — `done`
  (12 tests passed, pyright strict 0, AST-граница тестом)
- **T4.1b** Гейты и ритуалы для runner-пакета (ревью №4): pyproject с ruff/pyright,
  `AGENTS.md` пакета (назначение, запрет импорта внутренностей, только публичные HTTP/CLI),
  шаг в `checks/check-fast.ps1`; граница «никаких импортов агентов» — AST-тест
  (import-linter не применим: запрещённые пакеты внешние). **Критерий:** check-fast
  включает pipeline_runner, зелёный. — `done` (шаг добавлен; полный check-fast — в T2.6/T6.1)
- **T4.2** Оркестрация стадий: очереди семейств, stage-воркеры (parser → normalization →
  taxonomy с перекрытием), общий бюджет-семафор ≤12 LLM-потоков на все стадии,
  429-бэкофф (экспоненциальный, не дожим), возобновление после падения (append-only
  журнал + идемпотентность стадий), видимый прогресс (лог + journal).
  **Критерий:** unit-тесты планировщика/бюджета/резюма; на одном файле бюджет
  загружается перекрытием семейств и стадий. — `doing` (16 tests: бюджет/резюме/честные
  отказы/перекрытие; stage-пулы normalization/taxonomy подключены; живая демонстрация
  загрузки бюджета — в повторном cisco-прогоне T3.3)
- **T4.3** Режимы запуска: (а) authoring на собственном compose-проекте (unique project,
  порты через `docker compose port`, свежие БД, ambient-env конфликты исключены — T1.8);
  (б) replay против уже поднятого стека. **Критерий:** оба режима работают в T3.3/T3.4. — `done`
  (authoring: runner-cisco/runner-t34 compose-проекты с уникальными портами; replay:
  replay-фаза verify против поднятого стека, прогон №6)
- **T4.4** Измеримость и приёмка (ревью №9): фактическая concurrency по трассам/интервалам
  research-вызовов; средняя/максимальная в стабильной фазе — цель ≥ 10 из 12 (при
  подтверждённом пределе провайдера ниже — фактическое число с объяснением); время простоя
  стадий; lock-ошибок нет; чужих событий в трассах нет; wall-clock против
  последовательного baseline — числами в PROGRESS.md. — `done` (числа 10 живых прогонов
  в PARALLEL_PIPELINE_DESIGN.md §1: max_concurrent 5–6 при бюджете 12, avg 0.5–4.8;
  объяснение — минутная квота 120 req/min при залпах research-циклов, D-P7;
  lock-ошибок нет, чужих событий в трассах нет — журналы per-run)
- **T4.5** `docs/refactoring/PARALLEL_PIPELINE_DESIGN.md` по итогам фактического прогона:
  что упёрлось (БД, локи, embeddings, провайдер — включая подтверждённый предел inflight
  из D14 и фактическую утилизацию), конфигурация пулов с лучшей утилизацией.
  **Критерий:** документ с числами реального прогона. — `todo`

### T5 — цель 5: Temporal ADR (read-only, без кода)

- **T5.1** ADR в `docs/refactoring/`: сравнение Temporal с текущими ingestion outbox /
  dream runners / gateway authoring (durable state, retry/lease, наблюдаемость,
  эксплуатация); рекомендация и явные критерии «когда переходить».
  **Критерий:** ADR-файл с критериями, без изменений кода. — `done`
  (`docs/refactoring/ADR-temporal.md`: рекомендация — не переходить сейчас; 5 измеримых
  критериев пересмотра)

### T6 — финальная приёмка

- **T6.1** Полные гейты: `check-fast`, `check-db`, `check-native`, `check-mp`,
  `check-mode-boundaries`, `check-acceptance` (явно, не подменён routine-гейтом).
  **Критерий:** все зелёные, числа в PROGRESS.md. — `partial` (check-fast зелёный
  2026-12-28 после pyright-фиксов; check-native зелёный в утреннем круге (129 passed)
  до остановки; check-db/check-mp/check-acceptance в этом круге не завершены —
  последний полный зелёный круг 2026-12-27, после него пакеты прогонялись
  индивидуально; владелец остановил программу до завершения круга)
- **T6.2** Финальный отчёт: что готово / blocked с причинами / числа / список решений
  по умолчанию. Открытые фидбеки = 0. **Критерий:** отчёт в финальном сообщении +
  обновлённые index/PROGRESS. — `todo`

## 3. Порядок работ и параллелизм собственной работы

1. T0 → T3.1 (канонизация) → T1 (конфигурация) → T2 (режимы) — кодовые цели с полными
   прогонами пакетов перед коммитами.
2. T3.3 (Cisco-регрессия) — сразу после T3.1, независимо от T1/T2.
3. T4 (runner) — параллельно с T2 по файлам (разные пакеты); после T1/T2 — T3.4
   (9 семейств, длинный фон).
4. Во время T3.4 — T5 (ADR) и T4.4/T4.5 (измерения по ходу прогона).
5. T3.5 (dream/reports/requests) — сразу после T3.4; T6 — финал.

Коммиты: осознанные, нижний регистр, по областям (`agent_core:`, `parser_agent:`,
`normalization:`, `taxonomy:`, `checks:`, `pipeline_runner:`, `docs:`), в теле — что
реально прогнано. В remote не пушить. Native-задачи не трогают MP-файлы и наоборот.
