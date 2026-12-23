# AGENTS.md — services/

Инструкции для тех, кто правит оркестрирующий слой. README.md рядом — что
services такое и зачем; этот файл — как здесь менять.

## Жёсткие правила

| Правило | Чем форсируется |
|---|---|
| Services импортируют только domain, engine, storage, config; ничего про agent/entrypoints | import-linter («Services do not depend on adapters above them») |
| Сетевые вызовы (embedding-endpoint, SearXNG) живут только здесь; к БД — через storage, своих подключений нет. Движок не знает ни о чём из этого | ревью; контракт слоёв |
| `publish_draft` — единственный путь снапшота в релиз. Прямых записей `ReleaseRecord` мимо него нет ни у кого (entrypoints/normalization идут через `RuntimeParser`) | ревью; `test_registry.py` |
| Публикация и исследование атомарны: семантический индекс пересчитывается в той же транзакции, fail индекса — rollback; черновик остаётся unpublished | `test_semantic.py` |
| Деградация семантики — не отказ: поиск отвечает всегда, честный `mode` в каждом ответе (`semantic` / `lexical` / `lexical_fallback:<диагноз>`); падение провайдера выражается mode-строкой, не исключением | `test_semantic.py` |
| `RuntimeParser` — stateless runtime-класс; общий инстанс `runtime` — межпакетный контракт. `normalization_agent` импортирует его под алиасами `registry_storage`/`parser_runtime`. Модульного function-фасада больше нет: вызовы идут через методы инстанса. `AuthoringParser` получает agent runner/factory инъекцией и не импортирует agent-слой. Изменение публичных методов — breaking change; перед правкой — grep по parser/normalization/runtime consumers | grep-ревью; аудит |
| Публичные операции возвращают словарь с `ok`; исключение наружу — только сломанный инвариант хранилища (например, отсутствующий metadata `active_release`), никогда — данные | ревью; тесты |
| Новый код ошибки — вместе с закрытием каталога (запись в `ERROR_CATALOG` + bare-литерал в тестах) | `just error-codes` |
| Dream строго read-only: отчёты несут `read_only: true`, `can_apply: false`, `DREAM_NOTE`; применение — право LLM-цикла в `entrypoints/dream.py`, в services его быть не может | `test_dream.py`, ревью |
| Перебор реестра (probe, suggestions, capture-mutation) всегда с бюджетом (deadline, лимит probe) и честным флагом полноты (`complete`); частичный результат лучше зависшего | ревью |
| В web search разрешены только технические идентификаторы: guards блокируют известные RAW/IPv4/IPv6/мультистроки до HTTP; это conservative filter, не доказательство полного обезличивания | тесты guards; ревью |
| Preview-заглушки (`preview_model`) конструируются только для candidate-snapshot внутри preview-пути и не покидают его; настоящая валидация — `validate_snapshot` на публикации | ревью |
| Домен не знает про services; общая логика с нормализатором переиспользуется импортом модулей services, а не копированием (копия категорий фидбека нормализатора — осознанная независимость, её тесты пины у неё) | ревью |

## Следствия изменений

| Правка | Влечёт | Что проверить |
|---|---|---|
| Имя/сигнатура в `RuntimeParser` | Parser entrypoints/agent, `normalization_agent`, runtime smoke scripts, фикстуры обоих пакетов | grep по consumers, тесты Parser/Normalization и baseline |
| Метод `AuthoringParser` или форма его результата | `/v1/research`, requirement execution, injected research runners | `test_api.py`, `test_requirements.py` |
| Форма `publish_draft`-ответа, статусы draft (`stale/rejected/published`) | web UI, `agent/tools.py`, черновики в БД | `test_registry.py`, тесты web |
| `documents()` / формат индекса | все эмбеддинги в БД: state-хэш изменится, полная переиндексация (дорого, но корректно) | `test_semantic.py` |
| Mode-строки semantic | диагностика web и тесты, пинящие `lexical_fallback:<diag>` | `test_semantic.py` |
| Форма сообщений `feedback` | ящик обоих агентов | `test_feedback_agents.py`, `test_normalization_agent.py` |
| Pack-формат | выпущенные паки и их читатели | `test_registry_pack.py` |
| Формат отчёта `run_dream` | `entrypoints/dream.py` (apply-цикл), web, нормализатор | `test_dream.py` |
| Провал гейта (stale, validate, индекс) | только честный `ok:false`; не «чинить» ослаблением гейта — чинить данные/черновик | — |

## Проверки

Из `src/parser_agent`:

```powershell
just lint          # ruff
just contract      # import-linter (слои)
just error-codes   # закрытость каталога кодов
just test          # полностью; тесты слоя перечислены в конце README.md
```
