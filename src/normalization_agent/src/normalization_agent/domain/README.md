# domain/ — Normalization Registry

Домен нормализатора: кирпичи реестра, форма наблюдения, extraction-требования,
каталог кодов ошибок. Домен знает только про pydantic (плюс общие primitives из
`parser_agent.domain.models.primitives` — осознанная зависимость от публичной
доменной поверхности парсера). Ничего про БД, LLM, движок или соседние слои.

Главное отличие от парсера: здесь нет grammar и матчинга. Единица смысла —
**mapping-контракт**: как captures одного `parser_id` отображаются в normalized
поля, с lineage и Evidence. Вход нормализатора — captures парсера, RAW ему
запрещён контрактом (`$raw` отбраковывается валидаторами).

## Кирпичи (`models/registry.py`)

Идентичность кирпича — content-id (`id`/`identified()`), как в реестре парсера:
одинаковое содержимое даёт одинаковый id; `NormalizationSnapshot.content_hash()`
не чувствителен к порядку внутри коллекций.

| Кирпич | Смысл |
|---|---|
| `FieldDefinition` | Поле normalized-контракта: имя, тип, описание, aliases, опциональный `allowed_values` |
| `LookupDefinition` | Наблюдаемое → каноническое, политика `on_unknown` |
| `TransformDefinition` | Зарегистрированная детерминированная операция; `implementation` существует только в коде engine, golden positive+negative обязательны |
| `NormalizationComponent` | Переиспользуемая группа `Rule` с абстрактными `inputs` (список имён); идентичность — `component_hash` состава |
| `ComponentBinding` | Привязка компонента к профилю: logical_name → capture JSON Pointer |
| `Rule` | capture/constant/lookup/computed/parser → поле через expression `source`; `sources` для multi-source computed; RAW-доступ отбракован валидатором |
| `Condition` | Условие применимости правила (equals/one_of/present по capture JSON Pointer) |
| `EvidenceCase` | Позитивное доказательство профиля (raw + expected normalized) |
| `NormalizationDefinition` | Профиль ровно одного parser_id: rules + bindings + required/allowed + Evidence; вердикты-контракт профиля |
| `NormalizationSnapshot` | Снимок всего реестра нормализации |
| `Provenance` / `NormalizationResult` | Lineage каждого normalized-значения; результат движка |

## Остальные модели

- `models/case.py` — форма наблюдения (`ObservationCase`/`CaseForm`/`CaseResult`/`FieldMetadata`).
  В форме **нет слота verdict**: вердикт выводит код деривации (`services.cases`)
  по фактам прогона, модель его не объявляет. Вердикты доменные:
  `reuse / extend / new_profile / blocked`. `CaseResult` содержит `field_metadata`
  (тип и описание каждого normalized-поля для taxonomy agent) и
  `unused_capture_reasons` (объяснение каждого unused capture).
- `models/requirements.py` — extraction-требование (контракт ожидаемого поля,
  evidence, golden, impact, history переходов). Здесь только форма; гейты —
  `engine.gates`, state-machine — `services.extraction`/`storage.requirements`.
- `models/response.py` — `NormalizationResponse`: финальный ответ модели;
  принятый вердикт обязан нести `state_hash` последнего `validate_draft`.
- `models/errors.py` — `ERROR_CATALOG`: единый источник правды кодов ошибок
  (публичный контракт для LLM и web, см. AGENTS.md).
- `models/dream.py` — контракт discovery-находок Dream.
- `models/tool_results.py` — `ToolResult`: маркерная обёртка ответов инструментов.
