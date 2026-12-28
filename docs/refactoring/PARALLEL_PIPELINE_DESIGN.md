# PARALLEL_PIPELINE_DESIGN — фактические числа живого прогона

Статус: living document по итогам T3.3/T3.4 живых прогонов (декабрь 2026). Числа —
из journal/tracker реальных прогонов pipeline_runner против compose-стеков
(`runner-cisco`, `runner-t34`) с провайдером neuraldeep.

## 1. Ограничение провайдера — главный потолок

- GOAL-бюджет: ≤ 12 одновременных LLM-запросов по всем агентам. Лимиты провайдера
  neuraldeep (авторитетно от владельца, D-P7): **12 одновременных потоков, 120
  запросов/минуту на моделях**; 429 = лимит частоты/параллельности/квоты (включая
  дневную ёмкость ключа), обработка — ожидание `Retry-After` секунд.
- Клиент агентов (openai SDK под `ChatDeepSeek`, `max_retries=8`) уважает `Retry-After`,
  поэтому 429 не теряет заявки, а откладывает их. Ночные 429-бури возникали при
  превышении **минутного** лимита (120 req/min): research-цикл агента делает десятки
  model-call подряд, 6–8 конкурентных research утилизируют минутную квоту за секунды.
- Фактическая concurrency при бюджете 12: max_concurrent=6 наблюдался в ранних прогонах
  (минутный лимит резал всплески), с поднятым терпением ретраев ожидается ~10–12.

| Прогон | Конфигурация | LLM-вызовов | avg conc | max conc | Утилизация бюджета |
|---|---|---|---|---|---|
| cisco №1 (29 вызовов, 2271s) | CONCURRENCY=12, pools 6/3/3 | 29 | 4.77 | 6 | 39.8% |
| cisco №5 (24 вызова, 2290s) | CONCURRENCY=12 | 24 | 3.32 | 6 | 27.7% |
| cisco №7 (18 вызовов, 2289s) | CONCURRENCY=12 | 18 | 1.25 | 6 | 10.4% |
| cisco №8 (28 вызовов, 784s) | CONCURRENCY=12, TAXONOMY_WORKERS=1 | 28 | 1.91 | 5 | 15.9% |
| cisco №9 (8 вызовов, 1079s) | workers=1/1/1 (секвенциально) | 8 | 0.55 | 1 | 4.6% |
| wave1 edr_av (попытка 1) | 2 процесса × CONCURRENCY=4 + dream | — | — | — | 429-буря (>120 req/min), семьи выжгли ретраи при max_retries=5 |

Вывод: при бюджетe 12 и `max_retries=8` (Retry-After) провайдер — не узкое место по
потокам; узкое место — минутная квота 120 req/min при залпах. Конфигурация волн:
3 процесса × `RUNNER_CONCURRENCY=4`; смягчение бурь — терпеливые ретраи агентов и
разнос тяжёлых research во времени.

## 2. Перекрытие стадий

- Единица параллелизма — семейство (структурная подпись строки: host + tag + форма
  payload). Семейства одного файла идут concurrently (`parser_workers`), стадии
  перекрываются между семействами: normalization authoring семьи A идёт пока parser
  research семьи B в полёте (подтверждено: max_concurrent=6 при pools 6/3/3).
- Группа grouping: fine-подпись (key-set формы payload) схлопывается в coarse
  (host, tag) при >64 семействах на файл и для файлов <200 строк — иначе cisco
  даёт 657 семейств по 1 LLM-циклу (первый прогон), после фикса — 12 семейств.
- Батчи детерминированных стадий (parse/normalize/map по строкам) LLM-бюджет не
  занимают.

## 3. Гонки конкурентного authoring на общем реестре (структурные находки)

Каждый publish двигает release-номера; все артефакты, пинящиеся к номерам, устаревают:

1. **parser stale_draft (AUDIT P3):** draft привязан к `base_release` кейса; publish
   другого семейства делает publish_draft невыполнимым; rebase = полный re-research.
2. **normalization profile pin:** профиль пинится к `parser_release`; чужой publish
   → `parser_release_mismatch` на каждый normalize. Runner лечит single-flight
   `POST /v1/maintenance/refresh-parser-pins` + re-prove.
3. **normalization maintenance race:** research при stale-пинах запускает dream-apply;
   его публикация гоняет другие публикации → `normalization_maintenance_failed`.
4. **factory_stale_draft:** factory-кейс связан с `base_factory_release`; publish
   другого research (включая публикацию из вложенного requirement-исполнения) стейлит
   кейс. Сериализация taxonomy (`TAXONOMY_WORKERS=1`) убирает гонки между research'ами,
   но публикация из requirement-пути остаётся (агентский шов).
5. **release-drift ValueError на research:** `build_input` ревалидирует релизы в момент
   вызова; publish между normalize строки и research → `taxonomy_authoring_failed`.
   Runner: один re-prove + retry.
6. **Дрейф маппингов:** Factory-маппинг связывает expected_modules с фигурой профиля;
   эволюция профиля (в т.ч. через requirement-проекции) делает маппинг
   `factory_mapping_not_found` до пере-авторинга.

**Итог сходимости:** конкурентный authoring на общем реестре осциллирует; детерминированный
replay возможен только из квиесцентного состояния (без публикаций во время replay).
Секвенциальный authoring (workers=1/1/1) сходится — cisco №9: 10/12 семейст, 1552/1763
строк через все три стадии (против 5/12 и 1264 у конкурентного №5).

## 4. Рекомендованная конфигурация

- Один файл: `RUNNER_CONCURRENCY=5`, pools по умолчанию (6/3/3 ограничены бюджетом).
- Несколько файлов на одном стеке: процессы по 2–3 concurrency; `RUNNER_TAXONOMY_WORKERS=1`
  в каждом процессе; cross-process factory-гонки поглощаются family retry (max 2).
- Финальная сходимость/replay: секвенциальный проход (workers=1/1/1) по квиесцентной БД.
- Контекст: `RUNNER_CONTEXT_JSON` с детерминированным `reference_time` — обязателен для
  корпусов с year-less BSD-таймстампами (иначе `timestamp_requires_reference_time`).

## 5. Что мешает достичь «близко к 12 потокам»

- Минутная квота 120 req/min при залпах research-циклов (главное; лечится Retry-After
  ретраями и разносом тяжёлых research во времени).
- Agent-side публикации из вложенных исполнений (requirement-путь) — единственный
  класс гонок, который runner не может устранить (вердинки деривирует код агентов).
- Тяжесть research-циклов (60–300 с каждый) — wall-time диктуется числом
  research-циклов, а не HTTP-стадиями.
