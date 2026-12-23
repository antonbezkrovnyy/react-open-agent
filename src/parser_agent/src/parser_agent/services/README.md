# Services — оркестрирующий слой parser_agent

Services — оркестрирующий слой: из смысла движка и персистентности storage он
собирает операции, которые зовут сверху: опубликовать релиз, найти сущность,
просмотреть реестр, передать сигнал другому агенту. Это единственный слой
луковицы, говорящий с сетью (embedding-endpoint, SearXNG), и тот, кто умеет
открывать сессии к Postgres и собирать из операции транзакции. Граница «services ничего не знает про agent/entrypoints»
сторожит import-linter («Services do not depend on adapters above them»).
Описание каждой функции — в коде; здесь — суть слоя; как менять — `AGENTS.md`
рядом.

## Зона ответственности

Слой делает три группы работ.

1. **Жизнь реестра.** `RuntimeParser` — stateless runtime-класс: единственный
   сервис пакета, который знает, как собрать `SessionFactory`; его общий инстанс
   `runtime` не кэширует releases и безопасен для всех entry points.
   `AuthoringParser` — контроллер исследования с инъекцией agent runner/factory;
   deterministic replay делегирует обратно `RuntimeParser`. `publication` —
   единственный путь, по которому снапшот становится релизом; `research` —
   сохранение отчётов исследования с пересчётом семантики; `pack` — вынос куска
   реестра в YAML.
2. **Поиск и обзор.** `semantic` — embedding-индекс реестра с лексическим
   фолбэком; `dream` — read-only обзор реестра (находки, recovery,
   подготовка локализации); `workbench*` — интерактивная доводка парсеров
   (анализ строки, preview кандидата, предложения продолжения).
3. **Границы наружу.** `feedback` — почтовый ящик между агентами (кто о чём
   жалуется и что разрешилось); `websearch` — обезличенный web-поиск через
   SearXNG с privacy-гардами.

### Кто зовёт services

| Кто | Чем |
|---|---|
| `agent/tools.py` | `runtime` (руки агента), `semantic.search`, `websearch.searxng_search` |
| `agent/loop`, `agent/observation` | `feedback` (runner-проблемы fallback-путём), `runtime` case-операции (`start_case`, `attach_case_research`) и `save_research` |
| `entrypoints/dream` | `runtime` + `dream.*` (LLM-циклы живут здесь, не в services) |
| `entrypoints/corpus` | `runtime`, `feedback`, `semantic.preflight`, `DreamRequest` |
| `entrypoints/visualize` | `runtime.load_active` (HTML-дерево реестра) |
| `entrypoints/api` | `runtime` для `/v1/parse` и read models; `authoring` для `/v1/research` и requirement research |
| `normalization_agent` | общий `RuntimeParser`-инстанс `runtime` (алиасы `registry_storage`/`parser_runtime`), `semantic`, `workbench.component_items` |

`normalization_agent` импортирует общий инстанс `runtime` под алиасами
`registry_storage`/`parser_runtime`: методы `RuntimeParser` — межпакетный
контракт не слабее кодов ошибок.

## Карта файлов

| Файл | Что в нём |
|---|---|
| `runtime.py` | `RuntimeParser` + общий stateless-инстанс `runtime`: соединение, synchronous `parse`, draft/release/research/feedback/localization/case операции, requirement replay, `run_dream`, `apply_compaction`, `counts` |
| `authoring.py` | `AuthoringParser`: bounded research и requirement research с injected agent runner/factory, typed failure и обязательный replay через runtime |
| `cases.py` | case и слоты, active/base derive verdict, `workspace_summary`, рабочий и опубликованный draft/release, submit-гейт |
| `publication.py` | `publish_draft` (путь релиза), `with_evidence_history`, контракт `SemanticIndexer` |
| `research.py` | сохранение исследования + пересчёт семантики в одной транзакции |
| `semantic.py` | тексты документов, embedding-индекс, поиск, preflight, лексический фолбэк (механизм encode/lexical — `agent_core.embedding`, конфиг и сетевой клиент — здесь) |
| `dream.py` | consolidation-находки, recovery, слияние внешних предложений, локализационная обвязка |
| `feedback.py` | форматы жалоб (capability / normalizer→parser / runner) и разрешение |
| `pack.py` | YAML-pack `parser-pack-v1`: замыкание выбора, research/feedback при парсере, `pack_hash` |
| `websearch.py` | SearXNG-клиент с privacy-гардами (гарды и HTTP — `agent_core.websearch`, ENV-разрешение — здесь) |
| `workbench.py` | `analyze` (строка → статус/подсказки), `search_components`, `probe_components` |
| `workbench_components.py` | `component_usage`: кем используются кирпичики (замыкание) |
| `workbench_preview.py` | candidate-snapshot и прогон по нему; заглушки полей для preview |
| `workbench_suggestions.py` | `next_components`: чем продолжить остаток строки |

## Путь публикации

`publish_draft` — единственная точка, где черновик становится релизом; все
ветки возвращают словарь с `ok`, единственное исключение — `RuntimeError` при
отсутствующем metadata `active_release` (сломанный инвариант БД, не данные):

```mermaid
flowchart TD
    D[draft] --> S{"base_release == active?"}
    S -->|"нет (и под FOR UPDATE повторно)"| ST[stale → status=stale]
    S --> H["evidence history<br/>из всех релизов + near-miss"]
    H --> V{validate_snapshot}
    V -->|не ok| R[rejected → status=rejected]
    V -->|ok| CH{content_hash уже опубликован?}
    CH -->|да| U[unchanged: переиндекс + published]
    CH -->|нет| P[version+1, ReleaseRecord, active_release++]
    U --> I[semantic re-index в той же транзакции]
    P --> I
    I -->|fail| RB[rollback — релиза без индекса не бывает]
```

Staleness проверяется дважды — не паранойя: первая проверка даёт дружный
ответ, вторая под `FOR UPDATE` закрывает гонку двух publish одновременно.
Merge истории — это `merge_parser_evidence` через все прошлые релизы:
evidence парсера переживает перезапись черновиком. Ошибки веток — каталожные:
`draft_not_found`, `stale_draft`, `registry_validation_failed`,
`semantic_index_failed`.

`apply_compaction` (в runtime) — тот же путь, просто начатый с другого конца:
compact (движок доказывает эквивалентность) → save_draft → `publish_draft`;
stale/hash/индексные гейты общие.

## semantic: индекс с лестницей деградации

Индекс строится над «документами» реестра: family, parser, field, layer,
evidence ±, literal, atom, composite, research — у каждого текста свой
`content_hash`. `index_snapshot` инкрементален (переносятся только
изменившиеся документы, пачками по 64) и имеет state-хэш: второй вызов над
неизменившимся снапшотом не дёргает провайдера вообще.

Три честных режима, видны в каждом ответе: `semantic` (endpoint жив),
`lexical` (нет ключей/модели или `PARSER_SEMANTIC_MODE=lexical` — совпадение
токенов вместо векторов), `lexical_fallback:<ExceptionName>` (endpoint
попытался и упал; индекс откатан). Поиск никогда не отказывает — он
деградирует, и `preflight` позволяет entrypoints узнать заранее, в каком
режиме система.

## Dream: обзор, который ничего не применяет

`run_dream` собирает кандидатов трёх происхождения: собственные находки
consolidation (дубли кирпичиков по сигнатуре, недостижимые компоненты,
пустые описания, конфликты типов поля между парсерами, **capture-mutation**
— замена наблюдаемого значения на другое из evidence должна сохранять
capture; бюджеты: 100 probe всего, ≤10 на парсер), recovery-кандидаты
(dispatch списка raw, всё не-covered) и внешние `DreamProposal` (ручные и от
нормализатора). Отчёт всегда `read_only: true, can_apply: false` плюс
`DREAM_NOTE`: это сигналы для review, не разрешение менять реестр.
Применение — отдельный LLM-цикл в `entrypoints/dream.py`, ему сюда нельзя.

Локализация — обвязка того же цикла: `*_targets` говорят, какие тексты
англоязычные и стоят перевода (технические идентификаторы не переводятся),
LLM отвечает снаружи, `english_description_entries` / `localized_research`
раскладывают ответ по местам.

## Workbench: три взгляда на строку

- **`analyze`** — что система думает о RAW: dispatch-статус, семантически
  близкие families/parsers, прогон всех composite в `search`-режиме (deadline
  3 s, доминирующие вхождения выбрасываются) и текстовая рекомендация из трёх
  заготовок («уже подходит X» / «переиспользуй композиты» / «нужна новая
  ветка»).
- **`preview`** — черновик против живого реестра: неполные поля добираются
  сборочными заглушками (`preview_model`; комментарии в коде маркируют их как
  preview-контракт, не валидацию), из них строится candidate-snapshot поверх
  активного снапшота, и на нём честно исполняются dispatch / парсер /
  компонент (`prefix`-режим); `matched` доезжает из trace.
- **`next_components`** — чем продолжить остаток: candidate-компоненты за
  вычетом предков текущей цепочки, приоритет composite → literal → atom,
  внутри — по числу потребителей и длине совпадения; те же 3 s.

## Границы наружу

`feedback` — ящик: `report/list/resolve` c фильтрами; три форматтера задают
форму сообщений (проблема возможности у нормализатора, претензия
нормализатора к конкретному парсеру, сбой раннера). `pack` — YAML
`parser-pack-v1`: выбирается parser или family, к нему замыкаются зависимости
кирпичиков, прикладываются research/feedback, упомянутые по parser_id или
evidence-raw; `pack_hash` — canonical-хэш тела (created_at вне хэша), чтобы
пак был адресуем. `websearch` — SearXNG: запрос обязан быть коротким
обезличенным идентификатором (без IP, переводов строк, ≤300 символов) —
RAW-строк и наблюдаемых значений web search не видит никогда.

## Ошибки и транзакции

Каталог строковых кодов слоя (`draft_not_found`, `stale_draft`,
`registry_validation_failed`, `semantic_index_failed`, `unsafe_query`,
`searxng_unavailable`, case-группа `case_not_found`/`case_form_incomplete`/
`report_section_without_report`, …) живёт в `ERROR_CATALOG` домена и закрыт тестами
(`just error-codes`). Дисциплина одна: публичные операции возвращают словарь
с `ok`, исключение из движка/хранилища наружу не выпускается там, где его
можно выразить кодом; запись релиза и индекс атомарны (fail индекса —
rollback, черновик остаётся unpublished).

## Тесты слоя

Пути — от `src/parser_agent`: `test_semantic.py`, `test_dream.py`,
`test_feedback_agents.py`, `test_registry_pack.py`, `test_error_codes.py`
(коды services), `test_registry.py` (жизненный цикл drafts→release),
тесты `normalization_agent` гоняют `runtime` как своё хранилище — он тоже
их контракт.
