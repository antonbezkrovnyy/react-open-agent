# AGENTS.md — engine/

- Чистый deterministic код без I/O, БД, сети, LLM и часов текущего времени.
- На данных не бросать ожидаемые исключения: возвращать стабильные коды в result/errors.
- Required fields, enum values, automatic flags и category hierarchy берутся только из
  переданного `TaxonomySnapshot`.
- Не делать silent coercion enum/semantics. Разрешены только документированные
  представительские преобразования: DateTime→UTC и scalar int→String для MP identifiers.
- Каждое созданное event field получает provenance. Ошибочные unknown/automatic targets
  в event не записываются. Explicit semantic invariants из bundled guidelines проверяются
  кодом: logged deny connection с `status=failure` отклоняется как
  `semantic_action_result_conflict`; произвольные category/importance choices код не угадывает.
- Новые condition formats добавляются в реестр предикатов вместе с implementation,
  ERROR_CATALOG/recovery и тестами; неизвестный format — typed error.
