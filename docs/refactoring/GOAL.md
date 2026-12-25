# Цель до 09:00 — честный Native acceptance на Cisco corpus

## Результат, который обязан быть достигнут

К текущему рабочему дедлайну 09:00 получить и задокументировать **честный Native acceptance на полном Cisco corpus**:
**11 parser IDs / 1752 строки**.

Цель считается выполненной только при одновременном выполнении всех критериев:

1. **Событие:** фактический Native pipeline возвращает полное событие. Semantic review подтверждает типы, domains,
   lineage и сохранность всех distinct source/normalized values без stale constants и потерянных captures.
2. **Releases:** Parser, Normalization и Factory releases опубликованы через существующие winning-only gates. Неполный
   bundle отклоняется до terminal submit и может быть исправлен в том же bounded research.
3. **Replay и persistence:** fresh deterministic replay, restart и запрошенная persistence подтверждены на фактических
   active releases с exact archive/Core read-back.
4. **Cisco acceptance:** `checks/check-acceptance.ps1` выполнен на полном corpus с фактическими counts. Дополнительно
   доказаны Normalization и Native semantic coverage; parser-only результат не выдаётся за полный system acceptance.
5. **Data contracts:** `DATA_CONTRACTS.md` соответствует коду. Одинаковые semantic payloads используют одни canonical
   Pydantic models на совместимых границах; `source_value/value/context`, Create/Edit/Durable/Execution и release identity
   однозначны. Все найденные audit defects закрыты regression, а не только описаны.
6. **Feedback и metrics:** open feedback во всех owning agents — ноль. Wall-clock, stages, model calls и tokens сообщаются
   только из фактической metadata, иначе `unavailable`.
7. **Проверки и коммиты:** полные owning suites, root fast/DB и обязательный acceptance зелёные. Изменения разбиты на
   малые проверенные коммиты и запушены без посторонних untracked-файлов.

## Что не является достижением цели

- synthetic RuBackup smoke без полного Cisco acceptance;
- parser-only `check-acceptance.ps1` без Normalization и Native semantic coverage;
- HTTP 200, self-authored replay или failed authoring;
- новый план, prompt или очередная абстракция без рабочего кода и фактического результата;
- скрытие blockers или выдача их за success.

Если критерии не выполнены, результатом является **точный список недоказанных блокеров с traces**, а не ложный success.
После достижения цели продолжить S10–S12; MP acceptance не заявлять без official SDK.

## Текущий статус

**Цель достигнута 2026-12-25 до 09:00.** Полный Native Cisco acceptance подтверждён на **11 parser IDs / 1752 строки**:

- Parser release 1, Normalization release 12 и Factory release 55 опубликованы через winning-only gates; все 11 mappings активны.
- Active replay: **1752/1752**, deterministic second pass **1752/1752**. Fresh-process restart: те же 1752/1752.
- Persistence: **1752/1752** archive + ClickHouse Core read-back, idempotent retry подтверждён, failures нет.
- Semantic review: **32658 captures**, **30867 normalized values**, **47718 Factory lineage entries**, ошибок типов,
  domains, captures, output values и lineage — **0**. Полный report: `src/taxonomy_agent/tmp/native-cisco-final-semantic-review.json`.
- Parser acceptance: **38 passed**. Normalization: **331 passed**. Taxonomy: **203 fast + 174 DB**. Root fast и root DB зелёные.
- Open feedback Parser/Normalization/Taxonomy — **0**. Длительности измерены по фактическим monotonic timestamps;
  агрегированные model calls/tokens — `unavailable`, поскольку provider не вернул пригодную usage metadata.
- Evidence: `native-cisco-ipssi-scoped/manifest.json` (authoring), `native-cisco-restart-persistence/manifest.json`
  (fresh-process replay/persistence) и `native-cisco-final-semantic-review.json` в `src/taxonomy_agent/tmp/`.

Следующий этап — S10–S12. MP acceptance по-прежнему не заявляется без official Linux `rcc` и `normalizer-cli`.
