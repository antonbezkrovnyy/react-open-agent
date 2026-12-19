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
| `src/rule_orchestration` | Детерминированный Semantic RuleSpec/RuleBundle, Native lowering/replay и генерация MP SIEM 28.0 `formula.xp`; не является четвёртым LLM-агентом |
| `src/mp_siem_sdk` | Независимый adapter официальных `rcc`/`normalizer-cli` и поиск по MP reference; используется parser, normalization и taxonomy tools. Native по умолчанию, MP/coordinated выбираются контроллером |
| `src/agent_core` | Общее ядро **механизмов** (без агентской семантики): JSONL-трасса, хэш/гарды промпта, движки репозиторных проверок, compaction истории наблюдения, контракт обмена требованиями (`exchange`), триггер сна (`dream_trigger`) |
| `src/web` | Наблюдатель/оператор: FastAPI + frontend, реестры parser/normalization, case-form, dream-отчёты и фидбеки; taxonomy в web пока не подключена |
| `src/rust_log_data_plane` | Детерминированный рантайм для одобренных Family Bundles (исполнение утверждённых парсеров вне LLM-цикла) |
| `src/deploy` | `compose.yaml`: Postgres 16 (127.0.0.1:55432) + SearXNG (127.0.0.1:58080) |

LLM-контуры получают controller-owned `target_mode=native|mp|coordinated` (default `native`).
Native не предоставляет MP SDK tools/инструкции и не запускает SDK; `mp` включает formula/task,
`coordinated` сохраняет Native artifacts + MP formula + closed neutral payloads.

План coordinated Native/MP-контура и фактические статусы WP0–WP6 —
`MP_SIEM_GENERATION_PLAN.md`. Официальный developer reference MP SIEM 28.0 сохранён в
`docs/mp_siem_28.0/`; границы первого syntax subset — `docs/RUBACKUP_MP_CAPABILITY.md`.
Пример детерминированной генерации RuBackup — `src/rule_orchestration/README.md` и
`src/rule_orchestration/tmp/smoke_rubackup_offline.py` (артефакты в `tmp/`, не release).
Onboarding/reuse live-smoke трёх агентов — `src/rule_orchestration/tmp/smoke_rubackup_agent_payloads.py`:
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

Инфраструктура: `docker compose -f src/deploy/compose.yaml up -d` (или
`just up` из `src/parser_agent`). Ключи LLM/embeddings — `src/parser_agent/.env`
(`PARSER_AI_API_KEY`, `EMBED_API_KEY`); модель — DeepSeek, `temperature=0`
(детерминизм прогона не гарантируется — трасса важнее повтора). Python 3.14+,
зависимости только через `uv`.

```powershell
checks\check-fast.ps1   # ruff + pyright + контракты + pytest без БД (все пакеты)
checks\check-db.ps1     # alembic + pytest -m db (нужен поднятый Postgres)
```

Полные прогоны и детали — в `src/*/AGENTS.md` и `just`-рецептах парсера;
корневой `AGENTS.md` — правила работы по репозиторию целиком.
