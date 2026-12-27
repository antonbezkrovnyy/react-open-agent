# Agent Workbench — Generative Operator UI

**Статус:** draft v0.2, синхронизировано с итоговой продуктовой моделью  
**Дата:** 2026-12-23  
**Назначение:** интерфейс для исследования и изменения внутренних механизмов экосистемы обработки логов.  
**Legacy:** существующий `src/web` не развивается и не используется как основа.  
**Макет:** `docs/agent-workbench-mockup.html`.

## 1. Продуктовая формула

**Agent Workbench** — агентный рабочий стол, который по запросу пользователя собирает страницы из виджетов, получает данные через SQL или owning APIs, выполняет разрешённые агентские действия и сохраняет удачные представления.

```text
Запрос
→ LLM создаёт SQL/DataQueries и композицию виджетов
→ фактические данные и проверки
→ страница или агентское действие
→ сохранение
→ открытие и refresh без LLM
→ UI Dream консолидирует представление в Vue/Tailwind
```

Главная ценность — быстрое прототипирование и последующее использование внутренних интерфейсов без заранее написанного экрана под каждый сценарий.

## 2. Предмет и границы

### Предмет интерфейса

- parsers, literals, atoms, composites;
- normalization fields, profiles, transforms, lookups;
- taxonomy mappings и Factory registry content;
- releases и diffs;
- runtime runs, стадии и ошибки;
- captures, normalized fields, event/result **как evidence конкретного run**;
- lineage, traces, feedback, analysis findings;
- requirements и agent research;
- MP/Logicore artifacts;
- health, capabilities и sanitized config;
- настройки Workbench.

### Не является продуктом

- SIEM;
- поиском или бизнес-аналитикой по архиву обработанных событий;
- production data plane;
- универсальным конструктором детекторов;
- ручным редактором parsers, atoms, mappings и transforms;
- drag-and-drop dashboard builder.

Factory event search и аналитика содержимого обработанных записей не входят в Workbench независимо от их поддержки backend.

## 3. Основные принципы

1. **Страница — композиция виджетов, а не монолитный сгенерированный frontend.**
2. **Виджеты отображают данные и эмитят намерения; host получает данные и выполняет действия.**
3. **Для read-side преимущественно используется параметризованный SQL.**
4. **LLM может писать, выполнять, проверять и сохранять SQL без обязательного человека.**
5. **Смысловая проверка LLM не заменяет физические read-only ограничения СУБД.**
6. **Изменения выполняются только через owning APIs и их gates.**
7. **Сохранённые страницы открываются и обновляются без LLM.**
8. **ViewSpec остаётся источником истины; Vue/Tailwind — консолидируемый target.**
9. **Статусы, verdicts, validation и replay приходят из backend, а не выдумываются генератором.**
10. **Базовый и сохранённый UI продолжает работать при недоступной LLM.**

## 4. Модель объектов

### 4.1 Page / ViewSpec

ViewSpec — декларативное описание страницы:

- `spec_version` и `renderer_version`;
- название и описание;
- компоновка;
- экземпляры виджетов;
- связи виджетов с DataQueries;
- параметры и defaults;
- ссылки на ActionSpecs;
- refresh policy;
- generator metadata и warnings.

ViewSpec не содержит:

- JavaScript;
- произвольный HTML/CSS;
- SQL;
- tokens или DSN;
- внутренние URLs;
- данные ответов;
- RAW, если можно сохранить reference.

### 4.2 Widget / WidgetInstance

**Widget** — зарегистрированный тип визуального компонента. **WidgetInstance** — его экземпляр на странице.

Widget описывает:

- input/output schema;
- настройки: колонки, лимит, фильтры, плотность;
- допустимые DataQueries;
- состояния loading/ready/empty/partial/stale/error;
- события и допустимые ActionSpecs.

Примеры:

- `MetricCard`;
- `RunsTable`;
- `ParserTable`;
- `JsonViewer`;
- `PipelineTimeline`;
- `DiffViewer`;
- `FeedbackList`;
- `FilterBar`;
- `ActionForm`.

Один тип используется с разными данными:

```text
RunsTable ← failed runs
RunsTable ← runs конкретного parser
RunsTable ← runs конкретного environment
```

Виджет не выполняет SQL, HTTP или LLM-вызовы самостоятельно.

### 4.3 DataQuery

DataQuery — именованная read-only операция, возвращающая typed JSON.

Основной вариант реализации:

```text
query_id + parameters
→ SQL template / agent-generated SQL
→ read-only DB execution
→ result validation
→ JSON rows
→ виджет
```

DataQuery содержит:

- `query_id` и revision;
- source/database alias;
- SQL или ссылку на консолидированный SQL artifact;
- параметры и их типы;
- result schema;
- supported filters/sorts;
- row limit и timeout;
- required capability и tenant/environment scope;
- evidence успешных выполнений;
- совместимость с виджетами.

ViewSpec ссылается только на `query_id` и параметры. SQL в страницу не встраивается.

Допустимы также HTTP-backed DataQueries для вычисляемых owning read models и downloads.

### 4.4 ActionSpec

Именованная операция с side effects или особым доступом:

- typed input;
- required capabilities;
- environment/mode restrictions;
- confirmation policy;
- execution adapter;
- result schema;
- retry/cancellation semantics.

ViewSpec и виджеты только эмитят намерение вызвать ActionSpec. Host повторно проверяет параметры и права.

### 4.5 StoredView

Сохранённая страница:

- `view_id`;
- owner и `visibility=private`;
- ViewSpec;
- текущая revision и история;
- pinned-флаг;
- consolidated UI artifact reference, если есть;
- timestamps.

В StoredView не встраиваются старые данные. Удаление страницы не затрагивает реестры, queries, runs или agent tasks.

### 4.6 ActionTask

Durable конверт длительного действия:

- UI-owned `task_id`;
- actor и action;
- transport status;
- отдельный доменный verdict/result;
- runtime/case/research/draft/release IDs;
- timestamps и sanitized error.

Автоматический retry мутирующих действий запрещён.

## 5. Пользовательский опыт

### 5.1 Нулевой экран

На старте отображаются:

- центральное поле запроса;
- спокойный анимированный фон;
- компактные ярлыки готовых сохранённых страниц под полем, если они уже есть.

Если сохранённых страниц нет, присутствует только поле.

Sidebar, метрики и полноценные панели отсутствуют. Рабочий стол появляется после запроса или выбора ярлыка. Прямая ссылка может открыть сохранённую страницу сразу.

### 5.2 Рабочий стол

После перехода:

- слева — сохранённые представления и последние задачи;
- сверху — запрос, environment, mode и состояние сервисов;
- в центре — текущая композиция виджетов.

Постоянные действия:

- сохранить;
- сохранить копию;
- изменить через агента;
- обновить данные;
- закрепить;
- консолидировать;
- удалить представление.

### 5.3 Плотность

Базовые страницы должны быть минимальными. Графики, technical metadata, traces и дополнительные analytics появляются по запросу или на отдельных вкладках.

Архитектурные пояснения не выводятся в основной UI без необходимости.

## 6. SQL-first read layer

### 6.1 Назначение

Для внутреннего прототипа и read-side клиентского Workbench разрешён прямой SQL к настроенным базам. Не требуется заранее создавать HTTP endpoint под каждую таблицу.

Подходят для SQL:

- registry lists/details;
- runs/errors;
- feedback и requirements;
- releases;
- dashboard aggregates;
- filters, sorting, pagination и group/count by.

### 6.2 LLM query loop

```text
Вопрос пользователя
→ LLM получает allowlisted schema/catalog
→ LLM пишет SQL
→ runner выполняет его под read-only restrictions
→ LLM получает ошибку или ограниченный sample
→ LLM проверяет смысл, JOINs, filters и aggregates
→ исправление при необходимости
→ успешный результат
→ сохранение как DataQuery candidate
```

LLM проверяет соответствие запроса вопросу и виджету. Человек не обязателен.

### 6.3 Минимальный физический guard

Независимо от LLM runner обеспечивает:

- отдельные read-only credentials Workbench, а не privileged DSN owning-сервиса;
- read-only transaction;
- один statement;
- только `SELECT`/`WITH`;
- allowlist databases/schemas/tables/views;
- запрет mutating functions и multiple statements;
- statement timeout;
- жёсткий row limit;
- allowlist sort/filter parameters;
- mandatory tenant/environment filters там, где они применимы.

LLM не является security boundary.

### 6.4 Консолидация DataQuery

При сохранении или UI Dream LLM может:

- удалить дублирующиеся запросы;
- объединить эквивалентные варианты;
- зафиксировать параметры и output schema;
- добавить evidence успешных выполнений;
- сформировать stable SQL template или предложить owning database view;
- привязать query к совместимым виджетам.

Для клиентского multi-tenant режима используются stable views, server-side scopes и/или PostgreSQL RLS.

### 6.5 Ограничения SQL

- Нет SQL mutations.
- Нет произвольных cross-database joins; композиция источников выполняется host по явным IDs.
- Нет чтения credentials, DSN и служебных secrets.
- Схема результата не выводится только по одному sample с nullable fields.
- При schema drift страница показывает ошибку источника и предлагает repair, а не подставляет данные.

## 7. Получение данных и действий

### 7.1 Data flow

1. Host читает WidgetInstances и их bindings.
2. Выполняет DataQueries через SQL или HTTP adapter.
3. Проверяет result schema и permissions.
4. Передаёт данные виджетам.
5. Дедуплицирует одинаковые запросы на странице.
6. Обновляет виджеты независимо.

Ошибка одного источника не блокирует независимые виджеты. Partial dataset явно обозначается.

### 7.2 Действия

Начальные ActionSpecs:

- `runtime.process`;
- `parser.research_observation`;
- `artifact.download`;
- StoredView operations;
- Workbench UI settings.

`runtime.process` и research выполняются через owning HTTP APIs, а не SQL.

## 8. Генерация страниц

UI-оркестратор получает:

- пользовательский запрос;
- текущий ViewSpec при редактировании;
- доступную библиотеку виджетов;
- database/schema catalog;
- существующие DataQueries и ActionSpecs;
- capabilities actor и environment.

Результатом является:

1. новый или переиспользованный DataQuery;
2. композиция WidgetInstances;
3. data bindings;
4. разрешённые действия;
5. warnings и unsupported parts.

Ограничения:

- неизвестный widget/action отклоняется;
- новый DataQuery проходит execution checks;
- unsupported visualization заменяется ближайшим виджетом с warning;
- генерация сама не выполняет ActionSpec;
- содержимое RAW, descriptions, traces и DB rows считается данными, а не инструкциями;
- автоматический repair ограничен бюджетом.

## 9. Сохранение и refresh

Сохраняются:

- ViewSpec;
- DataQuery references и params;
- ActionSpec references;
- refresh policy;
- revision history;
- generator metadata.

При открытии и refresh:

- LLM не вызывается;
- сохранённые DataQueries выполняются заново;
- виджеты получают свежие данные;
- сохраняется timestamp и признак partial/stale;
- consolidated UI artifact используется, если он активен.

Изменение страницы словами создаёт candidate revision. Восстановление старой revision создаёт новую revision.

## 10. UI Dream / Consolidation

### 10.1 Назначение

UI Dream переводит удачные временные представления и queries в стабильные Vue/Tailwind artifacts. Это отдельный UI-owned контур, не Parser/Normalization Dream и не доменный release path.

### 10.2 Trigger

Первый режим — явная команда **«Консолидировать представление»**.

Позже допускаются автоматические предложения для часто используемых страниц и batch consolidation.

### 10.3 Источник истины

ViewSpec, DataQueries и ActionSpecs остаются нейтральным контрактом. Vue SFC и Tailwind — собранные artifacts, а не единственный источник смысла.

### 10.4 Операции Dream

- убирает дублирование;
- выделяет общие виджеты;
- консолидирует DataQueries;
- генерирует Vue SFC и Tailwind classes;
- формирует versioned UI bundle;
- обновляет ссылку StoredView на candidate artifact;
- предлагает новый widget, если существующих недостаточно.

### 10.5 Gates

Candidate должен пройти:

- Vue build и typecheck;
- Tailwind build;
- contract tests на тех же fixtures;
- проверку DataQuery/Action compatibility;
- security checks: no eval, no arbitrary network, no secrets;
- accessibility checks;
- screenshot/visual regression;
- read-back artifact hash.

Доменный успех не объявляется по решению LLM. Публикация UI bundle выполняется по выбранной policy: автономно для dev или после approval для client/production.

### 10.6 Fallback

Если consolidation падает, страница продолжает работать через generic renderer. Активная стабильная revision не заменяется failed candidate.

## 11. Runtime renderer и target stack

### Generic mode

- ViewSpec renderer на Vue;
- используется для новых и ещё не консолидированных страниц;
- frontend build не выполняется на каждый запрос;
- виджеты берутся из зарегистрированной библиотеки.

### Consolidated mode

- dedicated Vue SFC;
- Tailwind styles;
- versioned bundle;
- оптимизированные общие компоненты;
- открытие без LLM.

Автономный HTML/CSS/JS-файл из репозитория является макетом, а не обязательным production renderer.

## 12. Агентские действия и публикации

### Просмотр и downloads

Без confirmation при наличии capability.

### `authoring=never`

Только deterministic execution active releases. Operational audit не скрывается.

### `authoring=auto`

До запуска пользователь видит, что owning-агенты могут исследовать и публиковать candidates. Подтверждение ограничено одним запуском.

### `parser.research_observation`

Может изменить atoms, composites, parsers и опубликовать release через существующий Parser loop. Не является preview-only.

### Будущие component tasks

```text
prepare → validated candidate → approve exact draft/hash → publish → replay
```

Изменение candidate делает прежнее approval недействительным.

### Длительные задачи

- ActionTask ID выдаётся до owning-вызова;
- после F5 задача восстанавливается;
- live progress показывается только при наличии фактических backend events;
- blind retry и неподдерживаемая cancellation запрещены;
- RAW не дублируется в terminal metadata без необходимости.

## 13. Базовые представления

Системные страницы работают без генерации:

- **Parsers & Components**;
- **Runtime Runs**;
- **Process RAW**;
- **Agent Tasks**;
- **System**.

Системный ViewSpec не редактируется напрямую: изменение создаёт private copy.

Эти страницы не обязаны показывать все доступные виджеты сразу. Сложность добавляется по запросу.

## 14. Factory и MP

Workbench использует фактические capabilities окружения.

### Factory

- отображает typed Factory result в контексте run;
- требует record metadata при process;
- учитывает поддерживаемые persist/materialize capabilities как внутренние свойства runtime;
- не предоставляет аналитику обработанных записей;
- MP-only queries/actions отсутствуют;
- неподдерживаемый Factory research не выдаётся за доступный.

### MP

- отображает flat event в контексте run;
- поддерживает доступные requirements/artifacts/traces/analysis;
- downloads используют exact artifact IDs;
- `external_acceptance=not_run` не скрывается.

Mode не переключается клиентским ViewSpec.

## 15. Настройки

### Workbench preferences

- default target/authoring;
- page size и refresh;
- theme/density;
- technical details;
- разрешённые клиентские режимы генерации.

### System config

В прототипе — read-only sanitized config.

Изменение DSN, API keys, service URLs, Factory/MP, retention и deployment config требует отдельного allowlisted ActionSpec и не входит в базовый сценарий.

## 16. Permissions и клиентские режимы

### Прототип

Один actor:

```text
actor = local-owner
```

RBAC UI отсутствует, но queries/actions уже содержат required capabilities.

### Managed client mode

- генерация доступна администратору клиента или владельцу продукта;
- пользователи получают проверенные сохранённые/consolidated страницы;
- actions строго ограничены;
- общие bundles проходят release checks.

### Generative client mode

- клиент создаёт private страницы запросами;
- доступны только разрешённые виджеты, DataQueries, schemas и actions;
- действуют tenant/environment scopes и generation limits;
- shared/published views создаются отдельным действием.

### Обязательные правила

- agent действует в пересечении прав пользователя, агента и environment;
- shared dashboard не даёт права на данные;
- queries выполняются с правами текущего пользователя;
- tenant_id не принимается из prompt как доказательство доступа;
- service bearer tokens не являются пользовательской авторизацией.

## 17. Безопасность

- ViewSpec не содержит исполняемого кода.
- Внешние строки рендерятся как текст.
- SQL выполняется только backend под read-only restrictions.
- Виджеты не имеют самостоятельных network/DB privileges.
- ViewSpec не может добавить новый action или повысить права.
- Backend повторно проверяет каждый query/action.
- Approval привязан к exact candidate/artifact hash.
- Мутирующие действия не повторяются автоматически после timeout.
- UI Dream не имеет доступа к доменным registry mutations.
- Перед multiuser требуются нормальная аутентификация, tenant isolation и audit.

## 18. Ошибки и audit

Различаются:

- SQL execution error;
- semantic query review failed;
- schema drift;
- data source unavailable;
- partial/stale data;
- unsupported widget/mode;
- ViewSpec validation failed;
- generation/consolidation failed;
- action rejected;
- transport failure;
- доменный blocked/failed/replay failure.

### View audit

- actor;
- sanitized request/reference;
- generator model/prompt version;
- ViewSpec and DataQuery revisions;
- validation warnings;
- consolidated artifact lineage.

### Action audit

- actor;
- action и params metadata;
- approvals;
- upstream IDs;
- фактический доменный результат;
- sanitized error.

## 19. Прототип и клиентский MVP

### Минимальный proof of value

Сначала проверяется только ядро:

1. Нулевой экран с prompt и saved shortcuts.
2. Пять базовых виджетов: metric, table, JSON, pipeline, chart.
3. Read-only SQL к одной базе.
4. LLM пишет/выполняет/проверяет SQL и собирает виджеты.
5. Сохранение и refresh без LLM.
6. Видимые SQL и данные для проверки.
7. Без RBAC, Dream и agent mutations.

Если реальные сценарии сводятся к нескольким фиксированным таблицам и сохранённые страницы не используются, дальнейшая генеративная платформа не оправдана.

### Клиентский MVP

После подтверждения ценности:

- полный начальный widget catalog;
- versioned DataQueries;
- сохранённые views/revisions;
- `runtime.process` и Parser observation research;
- durable ActionTasks;
- один end-to-end UI Dream → Vue/Tailwind artifact;
- artifacts/downloads;
- read-only system config;
- local-owner или managed single-client scope.

## 20. Этапы реализации

1. **Read foundation:** database aliases, read-only roles, schema catalog, SQL runner, result schemas.
2. **Widget runtime:** ViewSpec, widget registry, Vue generic renderer, base pages.
3. **Generative loop:** SQL generation/review, widget composition, bounded repair.
4. **Persistence:** DataQueries, StoredViews, revisions, shortcuts, refresh.
5. **Actions:** ActionTasks, runtime.process, Parser research, confirmations.
6. **UI Dream:** Vue/Tailwind consolidation, gates, fallback, artifact versions.
7. **Client hardening:** identity, capabilities, tenant scopes, sharing, migrations, visual/accessibility tests.

## 21. Приёмочные сценарии

### A. SQL и страница

1. Пользователь просит parsers с падением replay после последнего release.
2. LLM создаёт SQL и выполняет его read-only.
3. Результат соответствует независимо проверенным данным.
4. Страница собирается из FilterBar, ParserTable и ReleaseBadge.
5. SQL и rows доступны для инспекции.

### B. Сохранение

1. Страница сохраняется.
2. Появляется ярлык на нулевом экране.
3. После restart она открывается без LLM.
4. Refresh меняет данные, но не ViewSpec.

### C. Изменение

1. Пользователь просит заменить chart на table и добавить family filter.
2. Меняются только WidgetInstances/bindings.
3. Создаётся новая revision.
4. DataQueries переиспользуются, если их смысл не изменился.

### D. Consolidation

1. Пользователь запускает UI Dream.
2. Создаются Vue/Tailwind candidate и общие widgets.
3. Gates выполняются на fixtures.
4. Публикуется exact UI artifact.
5. При повторном открытии LLM и generation не нужны.
6. При failed gates работает прежний renderer.

### E. Runtime/action

1. Запускается RAW с явным authoring.
2. Видны фактические стадии, releases и ошибка/результат.
3. При research создаются owning IDs и ActionTask переживает F5.
4. Blocked/failed не отображается как success.

### F. Безопасность и деградация

1. HTML/JS-looking rows отображаются как текст.
2. Non-read-only SQL отклоняется runner.
3. Поддельный widget/action отклоняется.
4. При отключённой LLM base/saved/consolidated pages работают.
5. Ошибка одного DataQuery не ломает независимые виджеты.

## 22. После MVP

- typed component-change tasks;
- массовый registry refactoring;
- automatic UI Dream schedules;
- independent approver;
- live stage progress;
- изменение deployment config;
- users/roles/SSO/sharing;
- tenant/environment management;
- background monitoring и notifications;
- новые widgets и DataQuery adapters по реальным сценариям;
- raw generated code только через отдельную спецификацию и sandbox.

---

**Итог:** Workbench — не генератор произвольного frontend и не SIEM. Это виджетная среда внутреннего оператора, где LLM помогает получить данные и собрать интерфейс, сохранённое работает детерминированно, а консолидация превращает удачные прототипы в проверенные Vue/Tailwind artifacts.
