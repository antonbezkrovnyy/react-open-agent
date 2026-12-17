# taxonomy-agent

Детерминированный вертикальный срез третьего агента: преобразование результата
`normalization-agent` в плоское событие **MaxPatrol SIEM 8.0** с полной mapping
lineage. В пакете нет LLM, БД, storage, outbox и Dream.

## Публичная поверхность

```python
from taxonomy_agent.engine import apply_mapping, build_observation, validate_event, validate_mapping
from taxonomy_agent.reference import load_taxonomy

taxonomy = load_taxonomy()
built = build_observation(
    normalization_result,
    parser_description=parser.description,
    family=parser.family,
    parser_release=parser_snapshot.version,
    normalization_release=normalization_snapshot.version,
    field_metadata=normalization_snapshot.normalization_fields,
)
assert built.ok, built.errors
result = apply_mapping(definition, taxonomy, built.observation)
assert result.ok, result.errors
```

Единственный mapping input — `TaxonomyObservation`. Builder соединяет normalized values
с `FieldDefinition.name/type/description` и обязательной lineage, добавляет parser/
release metadata, `NormalizationContext` и unused captures с optional reasons.
Отсутствующие metadata/lineage возвращают typed errors; типы и описания не выводятся
из значений. RAW сохраняется только как untrusted `raw_evidence` и никогда не читается
mapping engine. `MappingRule.source_kind` допускает только `normalized_field` и `constant`.

Результат содержит:

- `event` — плоский `dict[str, object]` с ключами вроде `event_src.vendor`;
- `lineage` — происхождение каждого созданного поля, включая constants и value maps;
- `errors` — стабильные коды из `ERROR_CATALOG`;
- `unmapped_normalized` — фактически неперенесённые поля; ошибку дают только те из
  них, для которых нет непустой `unused_normalized_reasons` причины;
- `ok` — производное `not errors`, а не модельный вердикт.

`validate_mapping` дополнительно проигрывает evidence и сравнивает весь expected
event рекурсивно и строго по типам (`True != 1`, `1 != 1.0`). Необязательный аргумент
`normalized_fields` проверяет полный normalized contract, а не только поля evidence.

## Время и условия

Все `DateTime` targets приводятся к UTC ISO-8601 с `Z`. Aware offsets конвертируются.
Naive timestamp требует `MappingRule.timezone`; без неё возвращается
`naive_datetime_requires_timezone`, текущее время никогда не подставляется.

`MappingCondition(format="ip"|"hostname")` реализован через закрытый в коде реестр
предикатов. Неподходящая форма пропускается. Hostname не принимает IP, пробелы и
составные значения с `/`; новые format handlers добавляет владелец кода.

## Полный taxonomy search

`TaxonomySearchService` строит детерминированный in-memory index всех **666 documents**
и предоставляет `search_taxonomy`, `get_taxonomy_field`, `get_taxonomy_values`,
`get_taxonomy_categories` и `get_mapping_guidelines`. Поиск по умолчанию охватывает все
kinds; `kind=field|value|category` ограничивает выдачу. Есть exact/substring,
`semantic` и `hybrid` modes, включая descriptions, optional/datafield/numfield и
category hierarchy.

Semantic/hybrid используют только `agent_core.embedding.encode/encode_many` и общий
lexical scoring. Client/model внедряются вызывающей стороной; embedding I/O находится
в services, engine остаётся чистым. Ответ сообщает `provider_mode=semantic`, `lexical`
или `lexical_fallback:<диагноз>`. Ошибка провайдера не скрывается и не отключает поиск.
`semantic_mode="lexical"` предназначен для изолированных unit-тестов/явного local mode,
а не для глобального отключения настроенных embeddings. Persistence и atomic reindex —
следующая storage-фаза, здесь их нет.

## Taxonomy reference

Bundled `reference/mp_siem_8.0.json` извлечён READ-ONLY из R028 SQLite и содержит:

| Данные | Количество |
|---|---:|
| Fields | 212 |
| Enum values | 232 |
| Categories | 222 |

Required fields не захардкожены: engine получает их из `TaxonomyField.required`.
`TaxonomySnapshot.identified()` вычисляет SHA-256 через публичный
`parser_agent.domain.models.primitives.canonical_hash` по канонически отсортированному
содержимому. Release `version` в content hash не входит.

Семантика Cisco-теста адаптирована из R028, но имена источников взяты из актуального
`normalization-empty-db-cisco.replay.jsonl`: `source_ip`, `destination_ip`,
`event_action`, `event_timestamp` и т.д. Старые mapping field names не копируются.

## Проверка

```powershell
uv sync
just test
```

Все тесты non-DB. Подробные правила — в `AGENTS.md`.
