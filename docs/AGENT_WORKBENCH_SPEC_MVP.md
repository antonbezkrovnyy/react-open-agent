# Agent Workbench — MVP Specification

**Статус:** draft v0.2  
**Дата:** 2026-12-23  
**Полная версия:** `docs/AGENT_WORKBENCH_SPEC.md`  
**Макет:** `docs/agent-workbench-mockup.html`

## 1. Идея

**Agent Workbench** — интерфейс внутреннего оператора, который по запросу собирает страницы из виджетов, получает данные преимущественно через read-only SQL и позволяет сохранить удачный результат.

```text
Запрос
→ LLM пишет и проверяет SQL
→ композиция виджетов
→ фактические данные
→ сохранение
→ refresh без LLM
→ consolidation в Vue/Tailwind при необходимости
```

Это не SIEM и не аналитика обработанных логов. Captures, normalized fields и event/result показываются только как evidence работы внутреннего pipeline.

## 2. Главный экран

На старте:

- центральное поле запроса;
- анимированный фон;
- компактные ярлыки сохранённых страниц, если они есть.

Если сохранённых нет — только поле.

Sidebar и рабочие панели появляются после запроса или выбора ярлыка. Прямая ссылка может открыть сохранённую страницу сразу.

## 3. Страницы и виджеты

**Страница = ViewSpec с композицией WidgetInstances.**

Виджет содержит:

- тип и input schema;
- настройки отображения;
- DataQuery binding;
- loading/ready/empty/partial/error states;
- разрешённые события и ActionSpecs.

Начальные виджеты:

- metric;
- table;
- JSON;
- pipeline;
- chart.

Для клиентского MVP добавляются filter bar, diff, feedback list, releases и action form.

Виджет не выполняет SQL, HTTP или LLM самостоятельно. Host получает данные и передаёт их виджету.

Один виджет переиспользуется с разными параметрами:

```text
RunsTable ← failed
RunsTable ← конкретный parser
RunsTable ← конкретный environment
```

## 4. DataQuery = преимущественно SQL

Для read-side не требуется HTTP endpoint на каждый запрос.

```text
Widget
→ query_id + params
→ backend
→ SQL template / LLM-generated SQL
→ read-only PostgreSQL
→ typed JSON
→ Widget
```

### LLM query loop

1. Получает allowlisted schema/catalog.
2. Пишет SQL.
3. Выполняет через runner.
4. Получает ошибку или небольшой sample.
5. Проверяет смысл, JOINs, filters и aggregates.
6. Исправляет при необходимости.
7. Сохраняет удачный запрос как DataQuery.

Человек не обязателен.

### DataQuery содержит

- query ID и revision;
- source alias;
- SQL/template reference;
- parameters;
- result schema;
- limits/timeout;
- permissions/scopes;
- evidence успешных выполнений.

ViewSpec хранит query ID и params, **не SQL и не старые данные**.

### Минимальный guard независимо от LLM

- отдельный read-only DB user;
- read-only transaction;
- только один `SELECT`/`WITH`;
- allowlist databases/schemas/tables/views;
- запрет mutations и mutating functions;
- statement timeout;
- row limit;
- mandatory tenant/environment filters при их наличии.

LLM проверяет смысл запроса, но не является security boundary.

## 5. Изменения через owning APIs

SQL используется только для чтения.

Действия выполняются через ActionSpecs и owning HTTP APIs:

- `runtime.process`;
- `parser.research_observation`;
- `artifact.download`;
- StoredView operations;
- Workbench settings.

Parser research может изменять atoms, composites и parsers через существующие tools/gates. UI-агент напрямую реестры не меняет.

`authoring=auto` явно обозначает возможную публикацию. `parser.research_observation` не является preview-only.

Мутирующие действия не повторяются автоматически после timeout. Доменные verdicts и replay приходят из backend.

## 6. Сохранённые страницы

StoredView содержит:

- ViewSpec;
- DataQuery references и params;
- ActionSpec references;
- refresh policy;
- owner=`local-owner`, visibility=`private`;
- revision history;
- consolidated artifact reference, если есть.

При открытии и refresh:

- LLM не вызывается;
- DataQueries выполняются заново;
- виджеты получают свежие данные;
- partial/stale/error состояния видны;
- ошибка одного query не ломает независимые виджеты.

Удаление страницы не затрагивает реестры или runs.

## 7. UI Dream / Consolidation

UI Dream переводит удачные страницы и queries в стабильные Vue/Tailwind artifacts.

Первый trigger — явная команда **«Консолидировать представление»**.

Dream:

- выделяет общие виджеты;
- убирает дублирующиеся DataQueries;
- генерирует Vue SFC и Tailwind;
- собирает versioned UI bundle;
- связывает его с StoredView.

ViewSpec и DataQueries остаются источником истины. Vue/Tailwind — собранный target.

Проверки:

- build/typecheck;
- contract tests на fixtures;
- DataQuery/Action compatibility;
- no eval/arbitrary network/secrets;
- accessibility и visual regression;
- exact artifact read-back.

При failed gates страница продолжает работать через generic Vue renderer. UI Dream не изменяет доменные реестры.

## 8. Базовые страницы

Работают без генерации:

- Parsers & Components;
- Runtime Runs;
- Process RAW;
- Agent Tasks;
- System.

Они должны быть минимальными. Графики, technical metadata и дополнительная аналитика добавляются по запросу или на отдельных вкладках.

Изменение системной страницы создаёт private copy.

## 9. Прототип для проверки ценности

До инвестиций в платформу достаточно:

1. Нулевой экран с saved shortcuts.
2. Пять виджетов.
3. Read-only SQL к одной базе.
4. LLM-generated SQL и композиция виджетов.
5. Видимые SQL и rows для проверки.
6. Сохранение и refresh без LLM.

В proof of value не входят:

- RBAC и sharing;
- UI Dream;
- agent mutations;
- live progress;
- production hardening.

Если сценарии сводятся к нескольким фиксированным таблицам и сохранённые страницы не нужны, дальнейшая генеративная платформа не оправдана.

## 10. Клиентский MVP

После подтверждения ценности:

- расширенная библиотека виджетов;
- versioned DataQueries;
- StoredViews и revisions;
- `runtime.process`;
- `parser.research_observation`;
- durable ActionTasks с восстановлением после F5;
- один end-to-end UI Dream → Vue/Tailwind artifact;
- MP/Logicore downloads;
- read-only system config;
- local-owner или managed single-client scope.

### Managed client mode

- генерация доступна администратору клиента или владельцу продукта;
- пользователи получают проверенные сохранённые/consolidated страницы;
- actions строго ограничены.

### Generative client mode

- клиент создаёт private страницы;
- доступны только разрешённые виджеты, schemas, queries и actions;
- действуют tenant/environment scopes и generation limits.

Перед multiuser обязательны аутентификация, tenant isolation/RLS, audit и server-side permissions. Shared dashboard не даёт права на данные.

## 11. Сквозная приёмка

1. Пользователь просит parsers с failed replay после последнего release.
2. LLM создаёт SQL и получает правильные read-only rows.
3. Страница собирается из FilterBar, ParserTable и ReleaseBadge.
4. SQL и данные доступны для инспекции.
5. Страница сохраняется и появляется ярлыком на главной.
6. После restart она открывается без LLM.
7. Refresh обновляет данные без изменения ViewSpec.
8. Пользователь просит заменить chart на table и добавить family filter.
9. Создаётся новая revision без переписывания всей страницы.
10. UI Dream создаёт Vue/Tailwind candidate и прогоняет gates.
11. При failed gates прежняя страница продолжает работать.
12. `runtime.process` показывает фактические стадии и результат.
13. Parser research создаёт owning IDs и не скрывает blocked/failed.
14. HTML/JS-looking rows отображаются как текст.
15. Non-read-only SQL и поддельный widget/action отклоняются.
16. При отключённой LLM base/saved/consolidated pages работают.

## 12. После MVP

- typed component-change tasks;
- массовый refactoring;
- automatic UI Dream schedules;
- independent approver;
- live stage progress;
- deployment config changes;
- users/roles/SSO/sharing;
- tenant/environment management;
- background monitoring;
- новые widgets/adapters по реальным сценариям.
