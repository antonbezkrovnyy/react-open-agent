# Сборка и валидация

## Зачем эта страница

Понять, как из отдельных кирпичиков получается консистентный `RegistrySnapshot`
и почему публикация невозможна без успешной валидации.

## Сценарий: собрать и проверить Registry

### Когда

Агент сохраняет draft, webui превьюит изменения, publication проверяет
кандидата перед созданием release.

### Что происходит

```mermaid
flowchart TD
  B[base snapshot] --> M[merge компонентов по имени]
  N[новые Literal/Atom/Composite/Parser] --> M
  M --> U[проверка уникальности имён]
  U --> RES[разрешение зависимостей]
  RES --> T[валидация tree-композитов]
  T --> NM[ensure_near_miss_evidence]
  NM --> EN[enrich_record_schemas]
  EN --> S[готовый snapshot + content_hash]
  S --> V[validate_snapshot]
  V -->|ok| PUB[publication]
  V -->|issues| FIX[исправление draft]
```

### Сборка

`build_snapshot(base=None, atoms=None, composites=None, parsers=None,
family_descriptions=None, enrich=True, literals=None)`:

1. Мержит компоненты с базой по имени, а парсеры — по `parser_id`.
2. Идентифицирует Literal/Atom/Composite: `id` вычисляется из содержимого.
3. Заполняет пустые описания, если `enrich=True`.
4. Проверяет глобальную уникальность имён:
   `component_names_must_be_unique`.
5. Рекурсивно разрешает `%{NAME}`-ссылки:
   - неизвестная ссылка → `unknown_dependency:<name>`;
   - цикл → `dependency_cycle:<name>`;
   - composite без ссылок → `composite_has_no_dependencies:<name>`;
   - tree-композит не может ссылаться на regex-композит:
     `tree_reference_requires_tree_composite:<name>`.
6. При `enrich=True` добавляет near-miss Evidence и дополняет
   `record_schema` фактическими captures из Evidence.

### Near-miss

- `compute_near_miss_evidence(snapshot)` — чистая функция: для каждого
  парсера берёт Evidence соседних парсеров и добавляет первый несовпавший
  RAW в negative evidence.
- `apply_near_miss_evidence(snapshot, evidence)` — применяет результат.
- `ensure_near_miss_evidence(snapshot)` — обе операции вместе.

Инвариант: у каждого парсера при наличии соседей negative evidence должен
пересекаться с их Evidence.

### Валидация

`validate_snapshot(snapshot)` проверяет:

1. Архитектуру компонентов: identity/dependency pins, описания, примеры,
   явный `syntax`.
2. Достижимость: каждый Literal/Atom/Composite входит в замыкание хотя бы
   одного парсера.
3. Near-miss Evidence.
4. Field contract: `required_fields` против `record_schema`, дубликаты,
   источники, static-значения.
5. Catch-all композиты запрещены.
6. Положительный Evidence каждого парсера исполняется и сверяется с
   `expected`.
7. Negative Evidence обязана не матчиться.
8. Глобальный dispatch: каждый positive RAW покрывается ровно одним
   парсером.

`validate_components(snapshot)` проверяет только компонентную часть — это
быстрый режим для черновика.

### Что видит пользователь

`ValidationReport` со scopes `architecture`, `execution`, `semantic`,
`documentation` и `not_checked: ["independent_golden",
"unknown_generalization"]`. Подробнее:
[issues и результаты](../concepts/issues-and-results.md).

### Как проверить

```powershell
uv run pytest -q -m "not db"
uv run python -m parser_registry.entrypoints.cli
```

В CLI: `validate_draft(draft_id, scope="components")` для быстрой проверки и
`scope="release"` перед публикацией.

## Частые ошибки

| Ошибка | Значение |
|---|---|
| `component_names_must_be_unique` | Одно имя у разных кирпичиков. |
| `unknown_dependency:<name>` | Composite ссылается на несуществующее имя. |
| `dependency_cycle:<name>` | Циклические ссылки. |
| `invalid_identity_or_dependency_pins` | `id` не соответствуют содержимому. |
| `unreachable_component` | Кирпичик нигде не используется. |
| `missing_near_miss` | Нет пересечения negative evidence с соседями. |
| `catch_all` | Слишком широкий composite. |

## Куда дальше

- Публикация: `parser/workflows/publication-replay.md`.
- Слои и границы: [луковичные слои](../architecture/onion-layers.md).
