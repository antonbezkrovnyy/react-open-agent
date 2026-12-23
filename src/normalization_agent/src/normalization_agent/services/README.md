# services/ — оркестрация нормализатора

Здесь живут решения без LLM: как собрать work-копию, что значит вердикт, когда
публикация допустима, какой переход требования разрешён. Сетевые вызовы
(embedding-endpoint) только здесь; к БД — через storage.

## Файлы

| Файл | Поверхность |
|---|---|
| `runtime.py` | `RuntimeNormalization` — deterministic runtime: status/ingest/evidence/normalize (с опциональной сверкой captures/trace) + case/read-model фасад |
| `authoring.py` | `AuthoringNormalization` — research-контроллер с injected LLM researcher, durable research/case и save/publish gates |
| `workbench.py` | `normalization_work` (рабочая копия под scoped parser_id), `validate_work`, `save_work`, `publish_work`; inspect/search-фасады кирпичей |
| `publication.py` | `publish_draft` — единственный путь снапшота в релиз: stale-проверки, обе валидации, семантический индекс в той же транзакции (fail → rollback, черновик остаётся) |
| `cases.py` | Форма наблюдения: `start_case`, `fill_form`, **`build_result` — деривация вердикта кодом** (прогон normalize на active release + черновик относительно base_release), `mark_submitted`, `attach_draft/research`, `case_was_submitted`, `cleanup_stale_cases` (GC open-кейсов → `stale`) |
| `research.py` | Сбор evidence: без успешного `execute_parser` доказательства нет — research не запускается; контекст захвата канонизируется |
| `transformations.py` | Единый transformation requirement controller: capabilities, Parser escalation, durable resume, bundled research/replay |
| `semantic.py` | Индекс и hybrid-поиск: честный `mode` в каждом ответе (`semantic`/`lexical`/`lexical_fallback:<диагноз>`), `INDEX_LOCK`, атомарная пересборка при publish |
| `batch.py` | Детерминированная очередь покрытия: профиль отсутствует/устарел — парсер в очереди (прогон агентом — agent.batch) |
| `dream.py` | Read-only dream-отчёты и компакты (`read_only: true`, `can_apply: false`) |
| `maintenance.py` | Обслуживание реестра: дрейфы значений, кандидатов-находки для Dream |
| `parser_registry.py` | Единый greppable-шов чтения active release парсеров через общий stateless-инстанс `RuntimeParser` (осознанный интерфейс, не долг) |

## Принципы

- **Вердикт выводит код, не модель.** `build_result` считает: active release уже
  даёт ожидаемый выход → `reuse`; есть черновик поверх → `extend`/`new_profile`;
  не доказано → `blocked`. Модель заполняет только reason/limitations.
- **Publish — единственный путь в релиз.** Прямых записей release-таблиц ни у
  кого нет; публикация тянет переиндексацию индекса в той же транзакции.
- **Публичные операции возвращают `ok`-словарь**, отказ — честный `ok:false`
  с кодом, не ослабление гейта.
