# Экосистема агентов обработки логов

Монорепо LLM-агентов, которые превращают сырые логи в исполняемые контракты
данных. Каждый агент — отдельный Python-пакет со своим доменом, слоистой
архитектурой и своим `AGENTS.md`; общий механизмный код — в `src/agent_core`.

## Конвейер

```
RAW-строки логов
   │
   ▼
parser_agent          изучает строку, собирает грамматику из «кирпичиков»
   кирпичи+парсеры    (atoms/literals/composites), публикует релизы реестра.
   → релизы           Решение LLM, форма — контракт: inspect → set_case → submit.
   │
   ▼
normalization_agent   по captures парсера строит нормализацию: поля, value sets,
   профили            lookups, transforms, профили на parser_id+schema-хэш.
   → normalized-записи Публичный контракт: $raw запрещён, lineage обязателен.
   │
   ▼
taxonomy_agent       по normalized-полям и их описаниям строит MP SIEM event:
   MP SIEM events    полный taxonomy reference, ordinary/semantic search,
                     mapping lineage и строгая валидация required fields.
```

Рядом с конвейером:

| Пакет | Что |
|---|---|
| `src/taxonomy_agent` | MP SIEM mapping: полный taxonomy reference, ordinary/semantic search, deterministic flat events и mapping lineage; MP AST для coordinated variant |
| `src/parser_agent` | Standalone `compose.yaml` + `Dockerfile`: PostgreSQL `55433`, SearXNG `58081`, HTTP API `8800`, CLI/workers; обязательный `native|mp`, настройки — `SETTINGS.md` |
| `src/coordinated_workflow` | Опциональная точка входа combined authoring: последовательно вызывает трёх агентов и передаёт exact submitted payloads в rule library; standalone parser от него не зависит |
| `src/runtime_gateway` | HTTP-only управляющий runtime: `POST /v1/process` → Parser → Normalization → опционально Taxonomy; корневой `compose.yaml` поднимает весь контур |
| `src/rule_orchestration` | Детерминированная библиотека Semantic RuleSpec/RuleBundle, Native lowering/replay и MP SIEM 28.0 `formula.xp`; используется coordinated workflow, не является LLM-агентом или runtime |
| `src/mp_siem_sdk` | Независимый adapter официальных `rcc`/`normalizer-cli` и поиск по MP reference; используется parser, normalization и taxonomy tools |
| `src/logicore_export` | Независимый read-only HTTP export последних MP XP normalization rules в общий Saturn YAML + development report; источник только MP-mode Taxonomy |
| `src/mpsiem_xp_converter` | Вендоренный MP XP → VRL/YAML converter; используется Logicore Export только через normalization facade |
| `src/agent_core` | Общее ядро **механизмов** (без агентской семантики): JSONL-трасса, хэш/гарды промпта, движки репозиторных проверок, compaction истории наблюдения, контракт обмена требованиями (`exchange`), триггер сна (`dream_trigger`) |
| `src/web` | Наблюдатель/оператор: FastAPI + frontend, реестры parser/normalization, case-form, dream-отчёты и фидбеки; taxonomy в web пока не подключена |
| `src/rust_log_data_plane` | Детерминированный рантайм для одобренных Family Bundles (исполнение утверждённых парсеров вне LLM-цикла) |
| `src/deploy` | `compose.yaml`: Postgres 16 (127.0.0.1:55432) + SearXNG (127.0.0.1:58080) |

Standalone Parser Agent требует явный `target_mode=native|mp` без implicit default: через CLI или
`PARSER_TARGET_MODE`. Native не предоставляет MP SDK tools/инструкции и не запускает SDK; `mp`
включает formula/task. Coordinated не является третьим standalone mode: workflow использует
controller-only integration seams и closed neutral payloads для combined Native+MP authoring.

План coordinated Native/MP-контура и фактические статусы WP0–WP6 —
`MP_SIEM_GENERATION_PLAN.md`. Официальный developer reference MP SIEM 28.0 сохранён в
`docs/mp_siem_28.0/`; границы первого syntax subset — `docs/RUBACKUP_MP_CAPABILITY.md`.
Пример детерминированной генерации RuBackup — `src/rule_orchestration/README.md` и
`src/rule_orchestration/tmp/smoke_rubackup_offline.py` (артефакты в `tmp/`, не release).
Onboarding/reuse live-smoke трёх агентов — `src/coordinated_workflow/tmp/smoke_rubackup_agent_payloads.py`:
parser/normalization `reuse`, taxonomy `new_mapping`, Native replay 6/6, open feedback 0.
Official `rcc + normalizer-cli` replay той же MP formula — 6/6 synthetic cases
(`src/mp_siem_sdk/tmp/official_sdk_report.json`); live tool-invocation smoke —
`src/mp_siem_sdk/tmp/smoke_agent_tools_live.py`: все три агента вызвали SDK, cases `submitted`,
open feedback 0. Оба не являются MP import acceptance. Агентский Cisco ASA 106100 `formula.xp`
и clean single-pass positive/near-miss replay — `src/mp_siem_sdk/tmp/cisco_agent_formula.xp` и
`.report.json`: точные UTC/protocol/required fields, reviewed categories и meaningful fallback проверены.

## Как устроен агент (общая форма)

Луковичные слои, форсируются import-linter (4 контракта у парсера, 5 у
нормализатора, 4 у таксономии):

```
agent/entrypoints → services → {engine, storage} → domain
```

Домен гарантирует форму и идентичность, engine — смысл (детерминизм без LLM),
storage — персистентность, services — оркестрацию, agent — решение модели.
Вердикты (`reuse/extend/new_branch` у парсера, `reuse/extend/new_profile/blocked`
у нормализатора, `reuse/extend/new_mapping/blocked` у таксономии) **выводит код по
фактам прогона** — ответ модели не является источником истины для verdict.
Коды ошибок — публичный контракт: они доходят до LLM как recoverable-подсказки
и закрываются каталогами (`ERROR_CATALOG`) и тестами.

## Что общего и как агенты разговаривают

- Общее ядро — `agent_core`; правило: дословно повторяющийся механизм нескольких
  агентов переезжает сюда, смысловое ядро (loop/limits/cases/validation) остаётся
  в агентах.
- Фидбеки: общий реестр у парсера (`agent`/`target_agent`, дедуп по подписи),
  собственный ящик capability/runner-фидбеков у нормализатора и research feedback
  у таксономии. Тестовые ящики пересоздаются — вечная память только в трассах.
- Межагентские требования: `agent_core.exchange` (`ExchangeRequest` /
  `ExchangeResponse`, идемпотентный `signature()`) используется между parser и
  normalization. Taxonomy пока принимает typed observation без exchange-контура.
- «Сон» (`dream`) есть у parser и normalization с единым инвариантом фаз: **работа
  (recovery/кандидаты) → детерминированная компактификация после работы под
  equivalence-гейтом → верификация и публикация только при всём зелёном →
  закрытие почты последним шагом** (письмо не закрывается, пока гейты сна не
  прошли). Нормализатор: триггер — по времени или объёму входа
  (`agent_core.dream_trigger`); публикация за гейтом replay-эквивалентности;
  `process_feedback` резолвит письма после publish. Парсер
  (`entrypoints/dream.py`): триггер — инициатор (`manual` / сигнал
  `normalization` / `automatic` после corpus-прогона при `PARSER_DREAM_AUTO`);
  компактизация — гейт `compaction_equivalence_failed`, верификация — coverage
  всех RAW на active release, `_resolve_mail` закрывает письма финальным
  шагом.
- История наблюдения сжимается `compaction_middleware` только в model-запросе
  (env `*_AGENT_COMPACT_KEEP_ROUNDS` / `..._PREVIEW`); трасса и история — полные.

## Запуск и проверки

**Просто отправить сообщение и получить `normalized`/`event`:** корневой `compose.yaml` поднимает
PostgreSQL, Parser, Normalization, Taxonomy, Logicore Export и Runtime Gateway. Запуск, входы/выходы каждой стадии,
примеры `POST /v1/process`, release identity и ошибки подробно описаны в `RUNTIME.md`.

```powershell
Copy-Item .env.example .env
docker compose up -d --build --wait
# Gateway: http://127.0.0.1:8880/v1/process
# Для исследования новых форматов заранее заполните src/parser_agent/.env (LLM/embeddings).
```

Известные форматы исполняются детерминированно без LLM. По умолчанию `authoring="auto"`: при отсутствии
parser/profile/mapping Gateway вызывает `/v1/research` owning-агента, который проводит исследование и
публикацию через свои gates, затем повторяет deterministic replay. `authoring="never"` отключает это и
возвращает исходный `no_parser_matched`/`..._not_found` без создания правил.

Standalone Parser Agent: `just up` из `src/parser_agent` использует его собственный
`compose.yaml`; API слушает `127.0.0.1:8800`. Shared/legacy инфраструктура остальных пакетов —
`docker compose -f src/deploy/compose.yaml up -d`. Ключи LLM/embeddings — parser `.env`
(`PARSER_AI_API_KEY`, `EMBED_API_KEY`); обязательный `PARSER_TARGET_MODE` выбирается явно.
LLM temperature по умолчанию `0` и настраивается (`SETTINGS.md`); детерминизм прогона не
гарантируется — трасса важнее повтора. Python 3.14+, зависимости только через `uv`.

```powershell
checks\check-fast.ps1   # agent/parser + Logicore export: ruff + pyright + контракты + pytest без БД
checks\check-db.ps1     # routine DB integration; full-corpus acceptance исключён явно
checks\check-acceptance.ps1  # полный Cisco acceptance, только явный отдельный запуск
# Web и Rust пока не входят в fast/CI по решению владельца (2026-12-21).
```

Полные прогоны и детали — в `src/*/AGENTS.md` и `just`-рецептах парсера;
корневой `AGENTS.md` — правила работы по репозиторию целиком.
