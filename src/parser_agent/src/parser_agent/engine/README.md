# Engine — исполняющий слой parser_agent

Движок — «смысл»: детерминированное исполнение реестра. Форму он берёт на веру
(объекты проверены доменом при сборке) и отвечает на вопрос «что означает эта
RAW-строка». У движка нет I/O: ни базы, ни LLM, ни сети — только аргументы
вызовов и процессные кэши; одни и те же аргументы на том же снапшоте дают один
и тот же ответ. Из пакетов проекта ему разрешены только `domain` и `config` —
сторожит import-linter («Engine does not depend on outer layers»).
Описание каждой функции — в коде; здесь — суть слоя; как менять — в
`AGENTS.md` рядом (общие правила пакета — корневой `AGENTS.md`).

## Зона ответственности

Движок отвечает на три вопроса.

1. **Как собрать реестр.** `build_snapshot` собирает снапшот из базы и
   дополнений: словари по именам, слияние дублей (`merge_parser_evidence`:
   разные позитивные RAW и schema-политика предыдущей версии сохраняются, а
   expected на той же RAW и negative assertions заменяются текущей версией), резолв ссылок
   `%{имя}` с content-id пинами (`identified()`/`canonical_hash`), проверка tree-паттернов,
   derive пустых `EvidenceCase.expected` (дописывает захваты прогоном парсера по
   raw; непустые не трогает), enrichment (описания и `record_schema` по факту
   прогонов) и near-miss
   (`ensure_near_miss_evidence`: первая строка чужих парсеров, которая этому не
   подошла, — бесплатное доказательство различимости, одна на парсер).
   Сборка — точка, где кривой реестр ещё можно отбраковать исключением.
2. **Как разобрать строку.** `execute_parser` гоняет строку через DAG слоёв
   парсера, `dispatch` выбирает парсер для строки по всему снапшоту и чинно
   отвечает одним статусом: `covered` / `ambiguous` / `unknown` (плюс
   `diagnosis` — попытка, уехавшая глубже всех по `failed_stage`).
3. **Когда реестру можно верить.** `validate_snapshot` — семантический гейт
   перед публикацией (отчёты `ValidationReport` со scopes),
   `compact_snapshot` — сжатие реестра с доказательством эквивалентности.

### Кто зовёт движок

| Кто | Чем |
|---|---|
| `agent/tools.py` | руки агента: `inspect`/`execute`/`save_draft`/`validate_draft` |
| `agent/validation.py` | перепроверка вердикта LLM (`dispatch` + `execute_parser`) |
| `services/runtime`, `services/publication` | публикация релизов, compaction |
| `services/workbench*` | интерактивная доводка парсеров в UI (режимы `search`/`prefix`) |
| `services/dream`, `entrypoints/dream` | фоновый обзор, восстановление coverage |
| `entrypoints/corpus` | replay лога (`execute_observation`) |
| `normalization_agent` | исполняет парсеры parser_agent как библиотеку (`execute_parser`, `validate_snapshot`, `pointer_value`) |

Убери движок — и домен станет мёртвыми схемами: форму все проверят, смысл не
исполнит никто.

## Карта файлов

| Файл | Что в нём |
|---|---|
| `build.py` | сборка снапшота: merge, пины зависимостей, derive пустых expected, enrichment, near-miss |
| `execute.py` | прогон одного парсера на строке: цикл слоёв, слияние capture, контракты, `ExecutionResult` |
| `layers.py` | граф слоёв: порядок (топологический), источники (`$raw`/SourceRef + JSON Pointer), coverage probe-остатка |
| `fields.py` | семантика полей выхода: типы, timestamp-формы, условия, обязательность |
| `dispatch.py` | выбор парсера + статусы + LRU-кэш результатов |
| `validate.py` | early authoring validation static/applicability captures + гейт публикации: `Issue`-диагностика → `ValidationReport` |
| `compact.py` | сжатие реестра + доказательство эквивалентности |
| `pipeline.py` | кодеки: CEF / CSV / KV / JSON, закрытые наборы параметров |
| `matchers/atoms.py` | regex-матчинг атомов: библиотека `regex`, раскрытие `%{имя}`, таймауты |
| `matchers/tree.py` | исполнитель tree-DSL: детерминированный `Executor` с бюджетами |
| `matchers/components.py` | «чем матчить» (composite → tree, atom/literal → regex) + детектор catch-all |
| `matchers/codecs.py` | кодеки как слой движка (`try_parse`, `probe_json`) |

## Жизнь строки

```mermaid
flowchart LR
    RAW["raw"] --> D["dispatch: все парсеры снапшота"]
    D -->|"один ok"| C["covered: captures"]
    D -->|"несколько ok"| A["ambiguous: matches[]"]
    D -->|"ни одного"| U["unknown + diagnosis"]
    subgraph E ["execute_parser: один парсер"]
        L1["$raw root (codec/pattern)"] --> L2["SourceRef: слой→слой по JSON Pointer"]
        L2 --> K["applicability → record_schema → required_fields"]
    end
```

Слои исполняются в топологическом порядке (`ordered_layers`); результат слоя
виден следующим как `fields` (+`$input`, у probe — `$body`/`$remainder`/`$span`).
Capture'ы сливаются со столкновениями (`capture_collision`), провал слоя —
`failure` с `failed_stage`/`failed_layer` и полным `trace` (нужен LLM как
recoverable-подсказка). Хвост probe-слоя обязан съесть ровно один потребитель
(`/$remainder`, коды — в `layers.py`). `execute_observation` — тонкая форма
`covered → parsed`, всё остальное `rejected` (для corpus/dream).

Слово **mode** — два разных closed-набора: у слоя `Layer.mode` —
`fullmatch | probe` (что делать со входом), у матчеров режим вызова —
`fullmatch | probe | prefix | search` (как искать: prefix — самый длинный
префикс, search — левейшее вхождение; их потребляет только workbench).

## Три матчера

- **Атом (regex).** Библиотека `regex` (не `re`), `PARSER_REGEX_TIMEOUT_SECONDS=1` на прогон;
  ссылки `%{имя}` раскрываются в regex с depth-лимитом (20 проходов). Компиляция
  кэшируется `lru_cache(4096)`. Нет совпадения — код `no_match`, сбой regex —
  текст ошибки; исключений матчер не поднимает никогда.
- **Composite (tree DSL).** Паттерн парсится в дерево (Ref/Seq/Alt/Opt/Repeat) и
  исполняется `Executor`: для каждой узловой позиции перебираются *все* концы
  вхождений, варианты мемоизируются по `(узел, offset, путь)`. Это не
  backtracking regex: два разных полных разбора — не «первый выиграл», а
  `ambiguous_parse` (неоднозначность — дефект реестра, её должен чинить автор).
  `prefix`/`search` выбирают самый длинный/левейший probe, режим `probe`
  требует ровно один кандидат (`ambiguous_probe`).
- **Кодеки (`pipeline.py`).** CEF (заголовок с экранированиями + extension с
  закрытым набором ошибок), CSV/KV (closed set параметров на кодек:
  `delimiter`, `duplicate_policy`, positionals…; молчаливый дефолт вместо
  опечатки в имени параметра — ошибка `unsupported_params`), JSON (root обязан
  быть объектом; обе дорожки — `parse_json` и `probe_json` — отбраковывают
   `$`-ключи, иначе они молча
  топят служебные `$body`/`$remainder`); результат кодека несёт только
   `fields` — «статистика разбора» не контракт).

## Бюджеты: движку нельзя зависнуть

Строка приходит из враждебного мира, паттерны — от LLM. Каждый цикл, который
может не закончиться, ограничен, и предел — результат с кодом, не исключение:

| Бюджет | Значение | Код при превышении |
|---|---|---|
| длина строки | `PARSER_MAX_RAW_CHARS` (100000) | `resource_limit:max_raw_chars` |
| шаги tree-Executor'а | `PARSER_MAX_PARSE_STEPS=10000` | `resource_limit:max_parse_steps` |
| wall-clock на компонент | `PARSER_REGEX_TIMEOUT_SECONDS=1`; явный `deadline_seconds` важнее | `resource_limit:parse_deadline` |
| кандидатов / бэктреков | `PARSER_MAX_PARSE_CANDIDATES=1000` / `PARSER_MAX_PARSE_BACKTRACKS=1000` | `resource_limit:max_candidates` / `:max_backtracks` |
| regex атома | `PARSER_REGEX_TIMEOUT_SECONDS=1` | сбой/таймаут — текст ошибки в результате (матчер не бросает) |
| раскрытие `%{имя}` | 20 проходов | `pattern_reference_depth_exceeded` — тоже текст в результате |
| JSON глубина/поля | `PARSER_MAX_JSON_DEPTH=64` / `PARSER_MAX_JSON_FIELDS=10000`; codec params важнее | `resource_limit:max_json_depth` / `:max_json_fields` |

Учёт шагов (`tick`) — часть поведения: тёплый путь кэша leaf-сканов
(`leaf_ends`) проигрывает ровно те же тики, что холодный цикл, поэтому бюджеты
и запечатлённое goldens'ами поведение не зависят от того, разогрет процесс.

## Ошибки: закрытый каталог

Каждый отказ — код из каталога, `just error-codes` сверяет его с тестами.
Две плоскости, не смешивать: `IssueKind` — диагностика валидации (её читают
агент и БД), строковые коды `ExecutionResult.error` — рантайм-диагноз строки
(его читает LLM как recoverable-подсказку и dream как материал для recovery).
Исключение для движка — всегда про сломанный реестр или нарушенный инвариант,
никогда про строку: `dependency_cycle`, `unknown_dependency`,
`component_names_must_be_unique`, `invalid_tree_dsl:*` (сборка),
`compaction_did_not_converge`, `layer_dependency_cycle` (страховка поверх
доменного валидатора). На данных исключений нет.

## Кэши: correctness по отпечатку

Четыре процессных кэша + per-run memo; все потокобезопасны и содержательно
адресованы — изменение содержимого снапшота или execution budgets меняет ключ:

| Кэш | Ключ / размер | Зачем |
|---|---|---|
| dispatch LRU | `(snapshot hash, raw, execution_fingerprint всех execution budgets)`; `PARSER_DISPATCH_CACHE_RESULTS=4096` | coverage-прогоны гоняют одни строки всеми парсерами; возврат — `deepcopy`, кэш не протечёт мутацией |
| memo отпечатков | `id(snapshot)` + проверка `is`; `PARSER_DISPATCH_CACHE_SNAPSHOTS=32` | `content_hash()` дороги, снапшоты живут объектами |
| leaf_ends LRU | `(текст regex, источник, offset)`; 4096 записей, источник ≤ 4096 символов | атом матчат тысячи раз на срезах; тик-парити с холодным путём |
| validation success LRU | `(snapshot content_hash, execution_fingerprint)`; `PARSER_VALIDATION_CACHE_RESULTS=32` | только `ok=true`; failures/timeout повторяются, возврат — `deepcopy` |
| `Executor.memo`, hoist компиляции | per-run | внутри одного прогона дерево и regex переиспользуются |

`clear_dispatch_cache`/`clear_validation_cache` — публичные сбросы для изолированных тестов;
`tests/test_dispatch_cache.py` проверяет также deep-copy и no-cache для failed validation.

## Валидация и compaction

`validate_snapshot` прогоняет весь реестр и собирает `ValidationReport`:
architecture (таксономия кирпичиков, пины, catch-all, field contract),
execution (примеры компонентов, evidence парсеров, near-miss, глобальный
dispatch каждой positive-строки), semantic (типы значений), documentation.
`ok=true` — нет ни одной жалобы; публикация без этого не проходит. Отчёт честно
перечисляет `not_checked` (независимые golden, обобщаемость на unknown) — чего
гейт не доказывает, то не врал.

`compact_snapshot` сжимает реестр: unreachable-кирпичики вон, дубли по сигнатуре
(pattern/values с точностью до алиасов) сливаются в канонический по алфавиту,
алиасы переписывают паттерны и слои, — до неподвижной точки с guard'ом
сходимости. Публикуется только после `compaction_equivalence`: статус, парсер,
captures и residual всех evidence-строк «до» и «после» совпадают; не совпало —
`rejected`, `apply_compaction` не сохраняет ничего.

## Тесты движка

Пути — от `src/parser_agent`: `tests/test_layers.py`, `test_probe_layers.py`,
`test_tree_matcher.py` (DSL и Executor), `test_pipeline_codecs.py` (кодеки),
`test_dispatch_cache.py`, `test_security_limits.py` (бюджет raw, лимиты JSON),
`test_error_codes.py` (каталог кодов),
`test_release.py` (full-cisco replay), characterization `runtime.json`/
`tools.json` (запечатлённое поведение, включая тики и trace).
