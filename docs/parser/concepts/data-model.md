# Доменная модель

## Зачем эта страница

Понять, из каких сущностей состоит Registry, как они связаны и какие
инварианты гарантируют сами модели. Это фундамент для всего остального:
движок, хранение и агент работают с этими типами.

Все модели наследуют `RegistryModel` (`extra="forbid"`), кроме `Issue` и
`ToolResult`, которым разрешены дополнительные поля. Полные сигнатуры:
[API reference](../../reference/parser-domain-engine.md).

## Связи

```mermaid
erDiagram
  RegistrySnapshot ||--o{ Literal : contains
  RegistrySnapshot ||--o{ Atom : contains
  RegistrySnapshot ||--o{ Composite : contains
  RegistrySnapshot ||--o{ ParserDefinition : contains
  ParserDefinition ||--o{ Layer : has
  ParserDefinition ||--o{ FieldSpec : has
  ParserDefinition ||--o{ EvidenceCase : has
  ParserDefinition ||--o{ CaptureCondition : has
  Layer ||--o| SourceRef : source
  Composite }o--o{ Literal : references
  Composite }o--o{ Atom : references
  Composite }o--o{ Composite : references
```

## Компоненты

### Literal

Именованный набор точных строк.

| Поле | Правило |
|---|---|
| `name` | по `NAME`: `[A-Za-z][A-Za-z0-9_]*` |
| `values` | минимум одно, непустые, уникальные |
| `negative_examples` | минимум один |
| `description` | свободный текст |
| `id` | вычисляется: `canonical_hash({"name", "values"})` |

Валидатор `check_values` запрещает пустые значения, дубликаты и пересечение
`values` с `negative_examples`.

### Atom

Именованный regex-паттерн — минимальный исполняемый кирпичик.

| Поле | Правило |
|---|---|
| `name` | по `NAME` |
| `pattern` | непустой regex |
| `positive_examples` / `negative_examples` | минимум один пример каждого |
| `id` | `canonical_hash({"name", "pattern"})` |

Atom не должен содержать `%{...}`-ссылки на другие компоненты и пробелы вне
character class — это проверяет `atom_pattern_issues` при валидации.

### Composite

Именованная грамматика из ссылок `%{NAME}`.

| Поле | Правило |
|---|---|
| `name` | по `NAME` |
| `pattern` | непустой |
| `syntax` | `regex` (по умолчанию) или `tree` |
| `dependencies` | имя → content hash; заполняется сборкой |
| `id` | `canonical_hash({"name", "pattern", "syntax", "dependencies"})` |

`regex` использует обычный regex с раскрытием `%{NAME}`, `tree` — структурный
DSL с бэктрекингом и диагностикой. В `tree` сырой текст запрещён: статические
символы (пробелы, пунктуация) выносятся в Literal и подключаются как
`%{NAME}`. Разрешены только ссылки, `(?:...)`, `|`, `?` и `{m,n}`.

## Слои и парсеры

### Layer

Один шаг Layer DAG.

| Поле | Правило |
|---|---|
| `id` | `[a-z][a-z0-9_]*` |
| `source` | `"$raw"` или `SourceRef` |
| `kind` | `pattern` или `codec` |
| `mode` | `fullmatch` или `probe` |
| `composite` | обязателен для `pattern`, запрещён для `codec` |
| `codec` | обязателен для `codec`, запрещён для `pattern` |

Ограничения: `probe` + codec разрешён только для `json`; у `pattern`-слоя не
может быть `codec`, у `codec`-слоя не может быть `composite`.

### SourceRef

Ссылка на выход другого слоя: `layer` плюс `path` — JSON Pointer, пустой или
начинающийся с `/`.

### ParserDefinition

Законченный парсер.

| Поле | Правило |
|---|---|
| `parser_id` | `PARSER_ID`: нижний регистр, минимум одна точка |
| `family` | непустая |
| `layers` | DAG: уникальные `id`, ровно один `$raw`-корень, без циклов |
| `applicability` | условия на captures |
| `required_fields` | минимум одно, уникальные |
| `record_schema` | список `FieldSpec` |
| `evidence` | минимум один положительный пример |
| `negative_evidence` | минимум один отрицательный пример |

### FieldSpec

Описание выходного поля: `name`, `source`, `required`, `category`
(`static`/`dynamic`), `type` (`string`, `integer`, `ip`, `hex`, `timestamp`,
`boolean`, `json`), `role`, `description`, `value` для static, `confidence`,
`allowed_when`, `required_when`. `source` указывает на `$raw`,
`$raw.<capture>` или `$.<capture>`.

## Snapshot

`RegistrySnapshot` — полный снимок: `version`, `family_descriptions`,
`literals`, `atoms`, `composites`, `parsers`.

`content_hash()` считается от всех компонентов и парсеров, но **не включает
`version`**: одинаковое содержимое даёт одинаковый хеш и не создаёт новый
release.

## Ответ агента

`ParserResponse`:

| Поле | Правило |
|---|---|
| `decision` | `reuse`, `extend`, `new_branch`, `unknown` |
| `parser_id` | обязателен для всех, кроме `unknown`; запрещён для `unknown` |
| `log_description` | описание самой RAW |
| `reason` | непустая причина решения |
| `research_report` | `ResearchReport` для изменений |

`ResearchReport` содержит `essence`, `structure`, `strategy`,
`record_schema`, `format_features`, `pitfalls`, `uncertainties`. Его
cross-block валидатор проверяет, что каждый `record_schema.source` есть в
`structure.path`, поле `raw` — dynamic и required, а static `msg_id` /
`message_id` — required.

## Output contract

`parser_output_contract(parser, release)` строит `ParserOutputContract`:
`parser_id`, `family`, `parser_release`, `schema_version` (хеш слоёв,
applicability, required fields и схемы), `outcomes`, число Evidence и
`ParserOutputField` на каждое поле с `required`, `nullable` и `coverage` из
Evidence. Это стабильная поверхность для нормализатора и UI.

## Куда дальше

- Какие ошибки и результаты бывают: `parser/concepts/issues-and-results.md`.
- Точные сигнатуры: [API reference](../../reference/parser-domain-engine.md).
