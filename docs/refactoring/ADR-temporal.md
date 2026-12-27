# ADR: Temporal как замена текущих durable-контуров (read-only, без кода)

Статус: предложение (цель 5 программы GOAL.md). Решение не принято; документ фиксирует
сравнение, рекомендацию и явные критерии «когда переходить». Написан по фактическому
состоянию кода 2026-12-27 (аудит оркестрации — `PLAN-config-native-parallel.md` §0).

## Контекст: что уже есть и работает

| Контур | Механизм сегодня | Где |
|---|---|---|
| RAW ingestion | PostgreSQL outbox + advisory-локи, leases, attempts/retry/dead_letter, dedup по identity | `parser_ingestion_outbox`, `normalization_ingestion_outbox`, `taxonomy_ingestion_outbox`; workers `entrypoints/ingest.py` ×3 |
| Dream | Durable runs/artifacts, статусы `pending→running→succeeded|failed|dead_letter|interrupted`, stale-lease recovery, baseline-продвижение | `*_dream_runs/_artifacts` ×3; `entrypoints/dream_runner.py` ×3 |
| Authoring-прогоны | Durable research/case/trace записи, gateway `runtime_gateway_runs/stage_runs`, requirement exchange с revisions/CAS | таблицы агентов + `runtime_gateway/storage/runs.py` |
| Межагентские требования | Typed Exchange envelope, статусы `pending/running/waiting_* → succeeded`, закрытие только после replay/read-back | `agent_core/requirements.py`, `agent_core/exchange.py` |
| Возобновление после падения | outbox retry/next_retry_at, requirement resume по exact revision, dream recover_interrupted, append-only трассы | per-agent |

Вывод: экосистема уже реализовала собственный «minimal workflow engine» — durable
очереди с lease/retry/dead-letter, статус-машины с CAS, idempotent resume, append-only
evidence. Это работает (Cisco acceptance: fresh-process restart/persistence 1752/1752).

## Сравнение с Temporal

Критерий | Сегодня | Temporal
---|---|---|
Durable state | Собственные таблицы PostgreSQL, схема под контролем агентов | Temporal service + его хранилище (Cassandra/PostgreSQL/MySQL), отдельная эксплуатация |
Retry/timeout политики | Явные env-поля (attempts, stale_after, backoff min/max) — код деривирует статусы | Политики в workflow-коде/конфиге Temporal |
Наблюдаемость | Трассы JSONL + БД, `/v1/traces`, gateway runs/evidence — контракт агентов | Temporal Web UI, история executions; трассы агентов остаются отдельно |
Модель программирования |LLM-циклы в LangGraph + контроллеры; статусы деривирует код | Workflow-код с детерминизмом (replay activity-истории); LLM-недетерминизм требует activity-обёрток |
Зависимости | Только PostgreSQL (уже обязателен) | Отдельный кластер Temporal (+ workers), версии SDK для Python |
Параллелизм | Runner-бюджет ≤12 LLM-потоков, per-family локи, compose-проекты | Task queues/concurrency на стороне Temporal; бюджет провайдера всё равно нужен отдельный лимитер |
Смешение режимов Native/MP | Физические границы пакетов + сканер | SDK-клиенты в каждом агенте — новый слой, который надо делить по режимам так же |
Тесты | Локальные pytest с БД-фикстурами, xdist-клоны | Интеграционные тесты против test-сервера Temporal (`temporalio.testing`) |

## Аргументы «за» Temporal (что купили бы)

- Единая замена трём копиям outbox/dream-статусов: меньше собственного кода статусов,
  стандартные retry/heartbeat/timeout политики.
- История execution «из коробки» с поиском и replay-визуализацией.
- signaling/child workflows могли бы упростить requirement-ожидание (сейчас —
  waiting_normalization/waiting_parser + resume по revision).

## Аргументы «против» (что теряем / добавляем)

- Дублирование durable-истины: агентские таблицы остаются контрактом (releases, cases,
  requirements — публичные данные), Temporal добавил бы второй источник состояния.
- Эксплуатация: ещё один кластер (и его апгрейды) в контуре, где сейчас один PostgreSQL.
- Детерминизм workflow несовместим с недетерминированными LLM-вызовами без жёсткой
  activity-дисциплины; миграция циклов — большой рискованный рефакторинг.
- Слои/границы: каждый агент получил бы SDK-зависимость (native/MP-разделение пришлось
  бы продлить на новый слой), import-linter-контракты усложняются.
- Текущие механизмы закрыли acceptance-требования (lease/retry/resume/evidence) и
  протестированы в бою; выигрыш — удобство, а не новая способность.

## Рекомендация

**Не переходить сейчас.** Оставить собственные durable-контуры; при появлении новых
run-контуров (цель 3/4) использовать существующие outbox/requirement механизмы и
runner-журнал, а не Temporal. Temporal рассматривать как решение «заменить три копии
статус-машин», только если их сопровождение станет основной статьёй затрат.

## Критерии «когда переходить» (явные, измеримые)

1. **Дублирование статусов боли**: ≥3 новых run-контура за 6 месяцев, каждый требует
   собственных lease/retry/dead-letter таблиц — т.е. копии статус-машин растут, а не
   переиспользуются.
2. **Эксплуатационные инциденты из-за самодельных очередей**: повторяющиеся (≥2 за
   квартал) инциденты классов «stale lease не восстановился», «dead_letter потерян»,
   «resume сломал revision» — и их причина в собственной механике, а не в данных.
3. **Кросс-агентные долгие саги**: потребность в многошаговых транзакциях между тремя
   агентами с компенсациями, которую requirement-exchange уже не выражает (сейчас
   выражает: waiting_* + exact-revision resume).
4. **Готовность платить эксплуатацией**: принят кластер Temporal (HA, бэкапы, апгрейды)
   и его SDK-слой в слоях агентов; native/MP-границы продлены на новый слой сканером.
5. **Пилот-критерий**: один не-продуктовый контур (например, Code Evolution analysis)
   переведён на Temporal и в A/B показал сокращение кода статусов ≥50% без потери
   evidence-трасс — до любых продуктовых миграций.

Если ни один критерий не выполнен — пересматривать ADR не чаще, чем раз в квартал.
