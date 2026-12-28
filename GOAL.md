# GOAL.md — активная программа

Постановка задачи для агента-исполнителя. Правила корневого `AGENTS.md` и `AGENTS.md`
пакетов действуют поверх этого документа. Предыдущая программа (унификация
конфигурации, разделение native/MP, параллельный конвейер, Temporal ADR) закрыта:
цели 1/2/4/5 выполнены полностью, цель 3 — частично (Cisco закрыт с детерминизмом
0 расхождений, остальные 9 корпусов — нет). Статус и evidence: `docs/refactoring/index.md`,
`docs/refactoring/PROGRESS.md`, сводка ошибок — `docs/refactoring/RUN_ERRORS-2026-12-28.md`,
решения владельца — `docs/refactoring/DECISIONS.md` (D-P1…D-P8).

## Система — что есть (проверено, не выдумывай)

- **Три агента с явными зонами ответственности:** parser (грамматика из кирпичиков,
  релизы), normalization (canonical поля, профили), taxonomy (события: core + modules +
  lineage). Общая механика — `src/agent_core`; runtime — `src/runtime_gateway` (HTTP-only).
- **Режимы native/mp физически разделены** (ленивые импорты SDK, subprocess-тесты
  независимости, `check-mode-boundaries`); швы задокументированы в `DATA_CONTRACTS.md` §9.
- **Параллельный runner — продуктовый код** (`src/pipeline_runner`): бюджет-семафор,
  stage-пулы, per-family/per-parser локи, resume по журналу, replay-сравнение хэшей,
  compose-launcher. Доказан на 12+ живых прогонах.
- **Квант доверия движка за цикл 28.12:** Cisco 1763/1763 строк с детерминированным
  replay (0 расхождений); `check-acceptance` 38 passed / 1752 строк; CRLF-толерантность
  границы исполнения; rebase черновиков (strict merge для base>0, candidate-wins для
  base-0); кэш factory-снапшота (~7× на стадии map); квиесцентное правило replay (D-P8).
- **Известные стены (решения владельца 28.12):** расширение grammar DSL (CSV,
  `unknown_dependency`, статический текст) — НЕ делаем до отдельного решения;
  авторинг в runner — построчная прод-семантика (см. цель 1).
- **Провайдер:** neuraldeep; бюджет — **12 одновременных LLM-потоков суммарно**
  (подтверждён текстом 429); 429/таймауты — backoff, не дожим.
- **Корпуса — `test_data/`:** 10 файлов ~12.3K строк. Состояние: `cisco_firewall`
  закрыт полностью; `edr_av` blocked (стены CEF, 2 попытки); `paloalto`/`cybercamp_art_unix`/
  `auditd_linux` прерваны на дефектах, починенных 28.12 (журналы для resume целы);
  `crypto_kontinent`/`mail_communigate`/`web_nginx`/`juniper` не стартовали.
- Открытые фидбеки агентов: 88 (сводка по классам в `RUN_ERRORS-2026-12-28.md`).
- Актуальный статус срезов — `docs/refactoring/index.md`.

## Цели (по приоритету)

### 1. Прод-семантика авторинга в runner (решение владельца 28.12)

- Семейная группировка по эвристической структурной подписи — неверный подход для
  прода и запрещена как механика маршрутизации. Целевое поведение:
  - каждая строка файла проходит dispatch по опубликованным правилам (код);
  - unknown-строка → authoring **этой строки** (research получает её как есть);
  - дедупликация очереди авторинга — **только по точному хэшу сырой строки**;
  - после публикации — re-dispatch накопленной очереди, чтобы waiting-строки
    разошлись по новым правилам;
  - эвристическая подпись допустима только как отчётная статистика (~N форм в файле),
    не в механике.
- Инвариант неизменен: строка нормализуется парсером, которым реально покрыта
  (не «представителем семьи»).
- Приёмка: файл обрабатывается построчно без семейной маршрутизации; identical-строки
  не порождают повторных research; после публикации очередные unknown проходят.

### 2. Верификация оставшихся 9 корпусов

- Порядок: resume `paloalto`/`cybercamp_art_unix`/`auditd_linux` (журналы целы,
  движок и workflow починены) → `crypto_kontinent`/`mail_communigate`/`web_nginx`/
  `juniper` → `cybercamp_art_audit` (7187 строк, самый тяжёлый) → `edr_av` остаётся
  blocked до отдельного решения по grammar DSL (решение C от 28.12: не расширять).
- Для каждого файла: полный authoring → deterministic replay всех строк → сводка
  (parser IDs, releases, фидбеки, lost captures) в `PROGRESS.md`.
- Систематический отказ семейства — максимум 2 повторных исследования, дальше
  честный `blocked` с разбором; циклиться запрещено.
- Приёмка нового контура — `test_data_mp/eurohim.log` на чистой БД (проект
  `runner-mp` поднят, partial state в БД, resume по run-id `eurohim-1`); после него
  — сводка в `PROGRESS.md`.

### 3. Фидбеки → 0 (триаж всех 88)

- Каждый открытый фидбек получает исход: починено (с тестом) / задокументированная
  граница (запись в `DATA_CONTRACTS.md` или AUDIT пакета) / закрыт как дубликат.
- «Граница» требует формулировки в терминах контракта, не «модель не смогла».
- Приёмка: `list_feedback` всех трёх агентов на всех активных стеках — 0 open,
  либо каждая строка имеет исход и ссылку.

### 4. Полный круг гейтов

- `check-fast`, `check-db`, `check-native`, `check-mp`, `check-mode-boundaries`,
  `check-acceptance` (явно) — все зелёные в одном финальном круге, числа в `PROGRESS.md`.
- Живой-smoke затронутых потребителей после правок промптов/ядра — по правилам
  корневого `AGENTS.md`.

### 5. Финальный отчёт программы

- Что готово / что blocked с причинами / числа по всем 10 корпусам / финальные
  решения на пересмотр. Обновлённые `index.md`/`PROGRESS.md`.

## Параллельность — требование, не опция

- Бюджет ≤ 12 одновременных LLM-запросов по всем агентам; пулы по стадиям;
  429/таймауты — backoff. Перекрытие стадий обязательно; простой стадии в
  стабильной фазе — дефект организации.
- Единица параллелизма — строка/батч/стадия (после цели 1 — не «семья»).
- Измеримость: фактическая concurrency по трассам, средняя/максимальная в
  стабильной фазе, простой стадий — в `PROGRESS.md`.
- Безопасность: authoring-прогоны — отдельные compose-проекты/БД, не `parser_test`;
  трассы append-only, run-specific.

## Как работать (обязательный порядок)

1. Сначала read-only аудит изменяемого участка, потом код.
2. План → декомпозиция на задачи с ID и критериями; план/статусы —
   `docs/refactoring/PLAN-*.md`, evidence — append-only в `PROGRESS.md`.
3. Правки ядра = live-smoke всех трёх агентов.
4. После каждого живого прогона — триаж фидбеков и трасс.
5. Прогресс долгих прогонов всегда виден; таймауты shell — под объём работы.
6. Независимую работу — параллелить (прогоны фоном, аудиты субагентами).

## Автономный режим (владелец недоступен)

- Контракты и запреты `AGENTS.md` неоспоримы; конфликт — консервативный вариант
  + запись в отчёте.
- Развилки закрываются решением по умолчанию в `DECISIONS.md`, работу не останавливать.
- Систематические отказы — максимум 2 повторных исследования, дальше честный
  `blocked` и переход к следующей задаче.
- Коммиты: осознанные, после полных прогонов, в теле — что реально прогнано.
- Скоуп закрыт — финальный отчёт и остановка.

## Запреты (из истории претензий — за это раньше всего били)

- Никакой обратной совместимости, shims, legacy-веток. Не в проде — удаляй.
- Не уничтожать диагностику: не дропать общие/чужие БД, volumes, образы; не чистить
  `tmp` с evidence; новые run-контуры — отдельные ресурсы/проекты. `test_data/` и
  `test_data_mp/` не редактировать без явного решения владельца.
- Один системный промпт на все входы. Чини промпт агента/описание тула, не подгоняй
  под конкретную строку/vendor. Вердикты и статусы деривирует код, не модель.
- Механики экосистемы (dream/report/request/трассы/feedback/конфигурация) — для всех
  трёх агентов сразу.
- Эвристическая группировка строк — запрещена как механика маршрутизации/авторинга
  (решение владельца 28.12); только построчная прод-семантика.
- Разделение native и MP: работы раздельными файлами/коммитами/гейтами;
  `check-mp.ps1` зелёный до и после.
- Тесты — после наблюдённого живого поведения, пропорционально правке. Не трогай
  `archives/`, web, rust.
- Коммит: нижний регистр, плотная тема, в теле — что реально прогнано.

## Приёмка

- Все гейты раздела «Полный круг гейтов» зелёные одним кругом.
- `eurohim.log` на чистой БД: полный authoring + deterministic replay, сводка в `PROGRESS.md`.
- По каждому из 10 файлов `test_data/`: сводка parser IDs / releases / фидбеков /
  lost captures; `edr_av` — documented blocked.
- Прод-семантика цели 1 доказана живым прогоном (построчно, exact-дедуп, re-dispatch).
- Фидбеки: 0 open либо каждая с исходом.
- `RUN_ERRORS` дайджест актуален; обновлённые `index.md`/`PROGRESS.md`.

## Не входит в эту программу

- Расширение grammar DSL (CSV-разбор, `unknown_dependency`, статический текст) —
  решение C от 28.12: не делаем до отдельного решения владельца.
- Развитие MP-функциональности: только структурные правки разделения без изменения
  MP-поведения. MP acceptance остаётся заблокирован отсутствием официального Linux SDK.
- `archives/`, web, rust.

## MP-контур: живой аудит стенда и решение владельца (28.12, вечер)

Дополнение к разделу выше: решением владельца 28.12 (вечер) MP-ограничение
«только структурные правки» снято в объёме этого раздела — ниже зафиксированы
дефекты, доказанные живым прогоном на стенде, утверждённый контракт
парсер↔нормализатор в MP и хотфиксы, сделанные прямо в контейнерах (эфемерные).

### Решение владельца — контракт парсер↔нормализатор в MP

1. Парсер в MP **максимально вытаскивает данные захватами** в TEXT формулы.
2. `{$msg=REST}` — разрешён как provisional. Инвариант «все смысловые поля
   вытащены» **не существует статически**: состав смыслового решает даунстрим,
   поэтому гарантом глубины захвата является пункт 3, а не авторинг парсера.
3. Нормализатор **обязан возвращать работу парсеру** typed requirement'ом
   (MP-аналог extraction requirements): точная RAW + substring/значение +
   предлагаемое имя захвата + потребитель (normalized-поле); закрытие — только
   после exact replay новой ревизии формулы; `blocked` = доказанная стена
   грамматики (честный терминал, цикл запрещён). Механизм re-pin уже есть:
   `refresh_mp_parser_schema`.
4. Гейты нормализатора (детерминированные, добавить): composed `mp_formula`
   TEXT ≡ parser TEXT байт-в-байт; `mp_capture_map` keys ⊆ захваты TEXT
   парсера; нормализатор никогда не редактирует TEXT. Варианты сообщений =
   разные формулы/parser_ids одного family; family-семантика живёт в mapping
   таксономии.

Обоснование живым прогоном: модель нормализатора переписала TEXT парсера
(захардкодила литералы сообщения, убила захваты `$pri`/`$host`) — наблюдение
гейты пропустили, домен сузился, а в MP-рантайме активна **одна композиция на
parser_id** (`profiles` ключуются по parser_id), так что сужение фатально.

### Доказанные дефекты MP-контура (стенд, 28.12)

1. **Taxonomy MP research структурно мёртв** —
   `taxonomy_agent/services/mp/normalization.py` строит normalization-сервис на
   **Native** `RuntimeNormalization` (`formula_executor=None`,
   `services/native/runtime.py:28-33`) → каждый research падает
   `mp_formula_executor_required` до LLM (`model_calls: 0`); первый mapping
   создать невозможно. Fix: `runtime_class_for_mode("mp")` (шов allowlist не
   меняется).
2. **SDK-сайдкар устарел относительно adapter** — образ `mp-siem-sdk:local`
   не принимает `process_retries`/`retry_backoff_seconds` в `MpResourceLimits`
   → 422 `extra_forbidden` на **каждый** `/v1/validate`. Adapter тело 422
   прячет (пустые diagnostics) — модель упиралась в стену без диагноза
   (фидбеки 6/7 это документируют). Fix: пересобрать SDK из текущего исходника
   + пробрасывать detail ответа в report.
3. **Gateway MP-авторинг не срабатывает** — MP `/v1/parse` unknown не содержит
   `error=no_parser_matched`; gateway (`api.py:478`) триггерит research только
   по коду → 422 `parser_failed` вместо research.
4. **MP replay не толерантен к trailing CRLF** — RAW с `\r\n` →
   `ok=False, cases=0` (native движок толерантен с `23a34dc`). Выровнять
   границы; submit-путь прогоняет case RAW байт-в-байт.
5. **`TAXONOMY_TARGET_MODE` не выводится из `TAXONOMY_MODE`** в root compose →
   taxonomy crash-loop `config_mode_mismatch` при старте, пока не задан явно.
6. **Нет публикации draft вне research-пути** — при `agent_recursion_limit`
   после submit (case 0270de92…, research_id 1) draft остаётся
   неопубликованным, отдельного endpoint нет. Fix: финализация (publish +
   read-back replay) после submit обязана выполняться даже при stop по бюджету,
   либо standalone controller publish.
7. **Расход бюджета моделью** — 10 дублей `preview_normalization`, 10
   `upsert_profile`, 16 duplicate calls за один прогон; ужесточить
   промпт/kill-guard-политику.

### Хотфиксы, сделанные прямо в контейнерах (эфемерные — до recreate)

- Стенд: compose-проект `mp-probe` (compose.yaml + compose.mp.yaml), env
  `tmp/mp-probe.env` (порты 197xx; все трое в MP; `TAXONOMY_REFERENCE=
  mp_siem_28.0`; `TAXONOMY_TARGET_MODE=mp`; `AGENT_ENV_FILE=tmp/mp-probe.env`
  на базе `.env.neuraldeep`; `MP_SIEM_SDK_IMAGE=mp-siem-sdk:local-patched`).
  Factory-сервисы (clickhouse/seaweedfs/polaris/logicore) сняты — в MP не нужны.
- Образ `mp-siem-sdk:local-patched` (`tmp/sdk-patch.Dockerfile`): текущий пакет
  `mp_siem_sdk` поверх старого образа; baked rcc/normalizer-cli сохранены.
  Собран: `docker build -f tmp/sdk-patch.Dockerfile -t mp-siem-sdk:local-patched src`.
- Контейнер `mp-probe-taxonomy-1`: файл
  `.venv/lib/python3.14/site-packages/taxonomy_agent/services/mp/normalization.py`
  заменён хотфиксом (`tmp/mp_normalization_hotfix.py` — `runtime_class_for_mode("mp")`)
  + restart. Это fix дефекта №1, перенесённый в контейнер до правки исходника.
- Публикация normalization draft `7cec291f…` выполнена вручную docker exec
  (`tmp/publish_mp_draft.py`): `MpParserSnapshot.from_observation` +
  `runtime_class_for_mode("mp")(snapshot).publish_draft(...)` → release 1.
- Probe-скрипты: `tmp/parse_probe.py`, `tmp/sdk_validate_probe.py`,
  `tmp/sdk_replay_probe.py` (копировались в контейнеры через docker cp).
- Финальный прогон (28.12 вечер) — исходные фиксы + зеркала в контейнеры:
  `taxonomy_mp.md` промпт (семантика полей → `search_taxonomy`/точные карточки,
  XP-доки только для синтаксиса; старая строка вела модель в корпус XP-док);
  `parser_agent/services/mp/runtime.py` (unknown → `error=no_parser_matched`,
  strip trailing CRLF на входе MP-replay — подтверждено живым вызовом);
  normalization release 2 добавляет канонический `time` (решение дефекта №8).
  YAML/report Logicore: `tmp/logicore_normalization.yml` (1 правило, 1/1
  succeeded), `tmp/logicore_results.json`.
- Все перечисленные файлы живут в `tmp/` (gitignore) — если должны пережить
  чистку, добавить `git add -f` осознанно.

### Состояние живого прогона (строка `<190> Dec 28 12:59:01 SC-4-9 AAA: …`)

- Parser MP: `vendor.aaa.msg_from_master` / family `vendor.aaa`, formula sha
  `1df30a0b1e84c4e9edb3b4a42e75ffcdd9a169cbc2ee1bbad58153ecc5b685cb`, case
  `475ade9c…`, official replay OK (3 near-miss negatives отклонены).
- Normalization MP: release 1 (draft `7cec291f…`), `/v1/normalize`
  детерминирован за 0.37s: 6 полей (`action=login`, `object=account`,
  `src_ip=10.10.200.2`, `status=success`, `importance=info`,
  `subject_account_name=ro-algorius`) + полный lineage; `user`/`ip` родились
  на уровне композиции, не парсера.
- Taxonomy MP: map → `taxonomy_mapping_not_found:vendor.aaa.msg_from_master:1`
  (честный детерминированный отказ); после фиксов research #4 опубликовал
  **taxonomy release 1** (draft `f85c7eed…`, mapping + XP-артефакт
  `9c4fdf8a…`, formula `adb9b938…`, official replay exact-match, 3 негатива
  отклонены normalizer-cli). Финальный детерминированный `POST /v1/map`:
  ok=True, errors=0, событие подтверждено. Блок research #3 (`research_blocked:
  missing_required_field:time`) вскрыл дефект №8: нормализатор объявил
  парсерский `time` unused capture («уже отдан рантаймом»), а маппинг принимает
  источники только из normalized fields → исправлено детерминированно
  (release 2: normalized `time` (timestamp) ← `capture:$.time`, draft
  `b61b93b5…`).
- Фидбеки парсера: 5 open (ids 1, 6, 7, 8, 9) — документируют 429, SDK-стенку
  и CRLF; закрыть с резолюциями после фиксов (ритуал корневого AGENTS.md).
- Внимание: проект `runner-mp` (приёмка `eurohim.log`, resume по run-id
  `eurohim-1`) не имеет контейнера `mp-siem-sdk` — перед resume проверить, чем
  он валидирует формулы; вероятно, тот же класс отказа.

### Осталось доделать (после живого прогона 28.12 вечер)

Выполнено в этом цикле: fix №1 (исходник + контейнер), fix №3, fix №4,
промпт-фикс направления таксономии (точные карточки
`get_taxonomy_field/values/categories` уже существовали — модель вела не туда),
канонический `time` (дефект №8), вся цепочка до финального MP event, Logicore
YAML/report (1/1 succeeded). Далее — по порядку:

1. **Коммит исходников и гейты.** Незакоммичены 4 файла:
   `taxonomy_agent/services/mp/normalization.py`,
   `taxonomy_agent/agent/prompts/taxonomy_mp.md`,
   `parser_agent/services/mp/runtime.py` (+ env-правки в `tmp/`). Перед
   коммитом: pyright-фикс аннотации (`RuntimeMpTaxonomy.normalization_service`
   → `NormalizationRuntimeBase`, сейчас туда передаётся MP-класс);
   регенерация golden-промптов таксономии (`prompt_hash` изменился); прогон
   `just test` (или `just check`) в taxonomy и parser + import-linter +
   `check-mode-boundaries`. Live-smoke по ритуалу — сам прогон на стенде
   является live-smoke цепочки, но скриптовые смоки затронутых агентов не гонялись.
2. **Фидбеки — закрыть резолюциями.** Parser ids 1/6/7/8/9 (429, SDK-стенка,
   CRLF-стена) + открытые фидбеки таксономии из research #3 (blocked) —
   резолюции со ссылками на фиксы; после этого `open_feedback=0` на стенде.
3. **Дефект №2 — SDK-образ.** Пересобрать `mp-siem-sdk` из текущего исходника
   с vendor-dist (найти источник `PTSIEMSDK_GUI…tar.gz`; сейчас живёт патч-образ
   `mp-siem-sdk:local-patched`). Adapter: пробрасывать тело ошибки SDK в
   diagnostics (сегодня 422 теряется — модели нечем чинить).
4. **Дефект №5 — compose.** `TAXONOMY_TARGET_MODE` наследуется от
   `TAXONOMY_MODE` в root compose (сейчас crash-loop до ручной правки env).
5. **Дефект №6 — финализация после submit.** При бюджетном stop после submit
   (research #2 нормализатора) draft остаётся неопубликованным; добавить
   финализацию (publish + read-back replay) после submit даже при stop, либо
   standalone controller publish endpoint.
6. **Дефект №7 — бюджетная гигиена.** 10 дублей `preview_normalization` /
   10 `upsert_profile` за прогон; ужесточить промпт и kill-guard-политику.
7. **MP requirement-канал (решение владельца, пункты 1–4 решения).**
   Реализовать: typed requirement нормализатор → парсер (RAW + значение +
   предлагаемый capture + потребитель, close-after-replay, `blocked` = стена);
   гейты нормализатора: composed TEXT ≡ parser TEXT байт-в-байт,
   `mp_capture_map keys ⊆ захваты TEXT`; промпт парсера — «максимум захватов»,
   ветка not-captured у нормализатора — только через requirement.
8. **Канонический `time` — закрепить контрактом.** Сейчас добавлено
   детерминированным действием; закрепить в промпте/гейте нормализатора:
   парсерский `time` обязан становиться normalized-полем (timestamp), не
   unused capture.
9. **Наблюдаемость таксономии.** В JSONL-трассе таксономии нет событий
   `tool_call` (у парсера есть) — добавить, иначе разбор прогонов вслепую.
10. **`runner-mp` / eurohim.** Перед resume приёмки проверить, чем проект
    валидирует формулы: контейнера `mp-siem-sdk` в проекте нет — вероятно,
    тот же класс отказа, что на стенде.
11. **Эфемерность хотфиксов.** Любой `--force-recreate` контейнеров стенда
    стирает docker-cp патчи (нормализация/промпт/парсер). Пересобрать образы
    агентов из исправленного исходника. Артефакты `tmp/logicore_*.{yml,json}`,
    probe-скрипты и `tmp/mp-probe.env` — `git add -f` осознанно или переэкспорт.
12. **Сводка.** Обновить `PROGRESS.md` и `docs/refactoring/index.md`:
    MP-цепочка впервые пройдена end-to-end (parser → normalizer → taxonomy →
    event → Logicore YAML), числа прогона, дефекты и фиксы.
