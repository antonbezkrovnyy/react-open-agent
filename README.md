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
taxonomy_agent       по normalized-полям и их описаниям строит событие:
   Native Factory    полный typed event с modules и lineage; MP SIEM — только явный opt-in,
                      с полным taxonomy reference, ordinary/semantic search и строгой валидацией.
```

Рядом с конвейером:

| Пакет | Что |
|---|---|
| `src/taxonomy_agent` | Native typed events и MP SIEM mapping: полный reference, ordinary/semantic search, mapping lineage и строгая валидация required fields |
| `src/parser_agent` | Standalone `compose.yaml` + `Dockerfile`: PostgreSQL `55433`, SearXNG `58081`, HTTP API `8800`, CLI/workers; обязательный `native|mp`, настройки — `SETTINGS.md` |
| `src/runtime_gateway` | HTTP-only управляющий runtime: `POST /v1/process` → Parser → Normalization → опционально Taxonomy; корневой `compose.yaml` поднимает весь контур |
| `src/mp_siem_sdk` | Независимый adapter официальных `rcc`/`normalizer-cli` и поиск по MP reference; используется parser, normalization и taxonomy tools |
| `src/logicore_export` | Независимый read-only HTTP export последних MP XP normalization rules в общий Saturn YAML + development report; источник только MP-mode Taxonomy |
| `src/mpsiem_xp_converter` | Вендоренный MP XP → VRL/YAML converter; используется Logicore Export только через normalization facade |
| `src/agent_core` | Общее ядро **механизмов**: LLM/model config, metrics, trajectory, compaction, checkpoint/loop state, limits, requirements CAS/transitions и exchange |
| `src/deploy` | `compose.yaml`: Postgres 16 (127.0.0.1:55432) + SearXNG (127.0.0.1:58080) |

Архивированы в `archives/` (вне scope): `web`, `coordinated_workflow`, `rule_orchestration`, `rust_log_data_plane`.

Standalone Parser Agent требует явный `target_mode=native|mp` без implicit default: через CLI или
`PARSER_TARGET_MODE`. Native не предоставляет MP SDK tools/инструкции и не запускает SDK; `mp`
включает formula/task. Coordinated больше не существует как active contour.

Официальный developer reference MP SIEM 28.0 сохранён в `docs/mp_siem_28.0/`;
границы syntax subset — `docs/refactoring/RUBACKUP_MP_CAPABILITY.md`.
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
  normalization. Taxonomy также имеет typed durable Semantic Exchange: Taxonomy → Normalization → Parser.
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
примеры `POST /v1/process`, release identity и ошибки подробно описаны в `docs/refactoring/RUNTIME.md`.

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
# Web, coordinated_workflow, rule_orchestration и rust_log_data_plane заархивированы (вне scope).
```

Полные прогоны и детали — в `src/*/AGENTS.md` и `just`-рецептах парсера;
корневой `AGENTS.md` — правила работы по репозиторию целиком.
