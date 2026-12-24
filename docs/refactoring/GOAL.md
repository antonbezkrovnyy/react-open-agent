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

**В работе, цель не достигнута.** Промежуточный Native live используется только для локализации дефектов. Финальная
проверка выполняется на полном Cisco corpus.
