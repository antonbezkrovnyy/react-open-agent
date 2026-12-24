# P1: Model-facing tool schema visibility

Статус: **inventory и remediation завершены; live acceptance впереди, 2026-12-24**. Это обязательный
cross-agent audit, а не частный Factory fix.

Связь с рефакторингом: **blocking-часть S10** (единый ERROR_CATALOG/error handling). S10 не считается
завершённым переносом кодов, пока фактические model-facing schemas и recovery не прошли этот audit.

## Инцидент

Live runs `cc9cb633` и `62f44fda` показали одинаковый failure mode: модель десятки раз угадывает
поля Factory tools, получает validation errors и выдумывает architectural gap. Корневая причина найдена в
коде: `upsert_factory_event_type`, `upsert_factory_module` и `upsert_factory_mapping` принимали
`definition: dict`, поэтому LangChain не показывал LLM вложенную JSON Schema уже существующих Pydantic models.
Reasoning не устраняет скрытый контракт.

## Обязательный инвариант

- Каждый closed model-facing argument имеет typed Pydantic contract, который попадает в фактическую
  `tool.args`/JSON Schema **до вызова модели**.
- Plain `dict` допустим только для намеренно open-form данных. Он не должен скрывать закрытый набор полей,
  discriminated unions, evidence или model-specific schema.
- `reuse_review` и другие sibling arguments описываются отдельными typed models; их нельзя угадывать по
  тексту ошибки.
- Validation response содержит compact field errors и, для сложных nested contracts, минимальный корректный
  `valid_example`. Preview failures содержат явный `error/recovery`.

## Inventory, который обязательно завершить

| Область | Что проверить | Статус |
|---|---|---|
| Taxonomy Factory | Все `upsert_factory_*`, `definition`, `reuse_review`, mapping/module evidence | **Закрыто** |
| Taxonomy MP и case tools | `upsert_mapping` переведён на typed `MappingEdit`; case/formula/evidence проверены | **Закрыто** |
| Normalization | Все `upsert_*`, `definition`, `profile`, `field`, `transform`, `set_case`, `request_extraction`, `evidence`, `context` | **Закрыто** |
| Parser | Все `upsert_*`, `set_case`, `request_*`, research/evidence/report payloads | **Закрыто: только open-form maps** |
| `agent_core` и общие wrappers | Декораторы сохраняют typed signature и JSON Schema через `functools.wraps` | **Закрыто: OpenAI conversion test + fast gate** |

Для каждого `dict`-аргумента из AST/grep inventory записать вывод: **open-form** либо **заменён typed model**.
Нельзя закрыть audit только перечислением найденных строк: нужен regression фактической JSON Schema.

## Проверки

1. Unit: nested properties (`constant`, `source`, `mappings`, `fields`, `expected_values`, sibling review keys)
   присутствуют в `tool.args` и соответствуют доменным Pydantic models.
2. Unit: invalid nested input возвращает `invalid_tool_arguments` и корректный `valid_example`.
3. Unit: `preview_factory` `ok:false` с registry errors содержит явный `error` и actionable `recovery`.
4. Полные suites затронутых пакетов + root fast/DB gates.
5. Live: сначала `noreason`; reasoning fallback только при оставшемся model-side failure (D15). Acceptance
   требует submit, publication, exact replay и zero open feedback; failed loop не засчитывается.

## Реализованный срез

- Factory: typed `FactoryEventType`, `FactoryModuleEdit`, `FactoryMappingEdit`, `FactoryReuseReview` и
  `FactoryModuleReuseReview` вместо untyped `definition: dict`; общие примеры в system prompt и
  `valid_example` в validation responses; явный `error/recovery` у `preview_factory`.
- Taxonomy MP: `MappingEdit` с optional controller-scope и optional evidence; `MappingRule.constant`,
  `source_kind`, mappings и unused reasons видны в OpenAI-facing schema.
- Normalization: `NormalizationDefinitionsEdit`, `NormalizationProfileEdit`, `ExtractionRequest` и typed
  `FieldDefinition`/`LookupDefinition`/`TransformDefinition`/`NormalizationComponent`/`Rule`; `EvidenceCase`
  и `NormalizationContext` закрывают ранее пропущенные `list[dict]` и `context: dict`.
- Parser inventory подтвердил только open-form maps. Всего в `checks/check-tool-schema-visibility.py`
  задокументировано 5 open-form arguments; любой новый untyped dict/list[dict] ломает root fast gate.
- Regression проверяет именно `convert_to_openai_tool`, а не только исходную Pydantic model. Полные прогоны:
  Taxonomy **190 fast + 162 DB**, Normalization **309**; последующие focused schema checks также зелёные.
- Live acceptance по D15 остаётся отдельным обязательным шагом; успешные unit/inventory не выдаются за него.
