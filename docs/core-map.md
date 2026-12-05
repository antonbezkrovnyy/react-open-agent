# Ядро Parser Registry — карта для чтения

Документ отделяет deterministic parser core от LLM-обвязки. Детали слоёв находятся в
`docs/architecture-map.md`, архитектурное решение — в `docs/adr/0001-onion-architecture.md`.

## 1. Два вложенных ядра

```text
AGENT CORE (LLM, только research)
  agent/loop.py · agent/observation.py · agent/tools.py · agent/prompts/

  PARSER CORE (детерминированный, работает и без модели)
    domain/ · engine/ · storage/ · services/publication.py
```

- **Parser core** собирает `RegistrySnapshot`, исполняет Layers, делает dispatch,
  проверяет Evidence и публикует immutable releases.
- **Agent core** получает `unknown` и diagnosis, предлагает минимальные изменения через
  семь tools и возвращает `ParserResponse`.
- **Replay** использует только parser core, поэтому покрытый corpus не вызывает модель
  и не расходует tokens.

Главный инвариант: **LLM предлагает изменения, а deterministic runtime доказывает их.**

## 2. Ответственность модулей

| Слой | Ответственность | Основные файлы |
|---|---|---|
| `domain/` | Модели, primitives, Issue/Result и tool contracts | `models.py`, `issues.py`, `tool_results.py` |
| `engine/` | Build, execute, dispatch, validation и caches | `build.py`, `execute.py`, `dispatch.py`, `validate.py` |
| `engine/matchers/` | Адаптеры к Grok/tree/codecs | `grok.py`, `tree.py`, `codecs.py` |
| `storage/` | ORM, CRUD, `SessionFactory`, транзакции | `db.py`, `drafts.py`, `releases.py`, `feedback.py` |
| `services/` | Application orchestration | `publication.py`, `research.py`, `semantic.py` |
| `agent/` | ReAct, model/limits/metrics, tools, prompts, traces | `loop.py`, `observation.py`, `tools.py` |
| `entrypoints/` | CLI и corpus replay | `cli.py`, `corpus.py` |
| `legacy/` | Исторические `registry_base` и `schemas`, не runtime | `registry_base.py`, `schemas.py` |

Корневые `registry_*.py`, `agent.py` и `corpus.py` оставлены как compatibility shim-ы.
Их не нужно читать для понимания новой архитектуры: они лишь экспортируют пакетный API.

## 3. Research цикл

1. `dispatch(active_snapshot, raw)` возвращает `covered`, `ambiguous` или `unknown`.
2. При `unknown` агент получает `failed_stage`, `failed_layer`, residual и layer trace.
3. Модель использует:
   - `inspect` — состояние active release и diagnosis;
   - `web_search` — обезличенную vendor/field документацию;
   - `execute` — deterministic проверку component/parser;
   - `save_draft` — только необходимые изменения;
   - `validate_draft` — components, затем release;
   - `publish_draft` — атомарную публикацию;
   - `feedback` — ограничения и recovery.
4. `validation.check_response` проверяет финальный `ParserResponse`.
5. Research сохраняется, trajectory записывается в ignored `research/`.
6. Replay повторяет `execute_observation` без LLM.

## 4. Ключевые инварианты

1. **Один active release.** Версии принадлежат Registry целиком, не отдельным кирпичикам.
2. **Draft mutable, release immutable.** Финальный переход использует `with_for_update`.
3. **Evidence append-only.** Старые positive/negative cases нельзя потерять при расширении.
4. **Dispatch однозначный.** Несколько matches означают `ambiguous`, а не first-match.
5. **Content hash — идентичность.** Одинаковый snapshot даёт `unchanged`, а не новый release.
6. **Storage не публикует сам.** Оркестрация находится в `services/publication.py`.
7. **Domain независим.** Engine не знает о БД; import contracts проверяют границы.
8. **LLM contract стабилен.** `ParserResponse`, tool names и prompt text не изменяются
   без отдельного согласования. Tool responses добавили только `schema_version`.

## 5. Порядок чтения

1. `README.md` — запуск и проверка.
2. `src/parser_registry/domain/models.py` — Literal/Atom/Composite/Layer/ParserDefinition.
3. `src/parser_registry/engine/build.py` — сборка snapshot и near-miss.
4. `src/parser_registry/engine/execute.py` — execution.
5. `src/parser_registry/engine/dispatch.py` — выбор parser и bounded cache.
6. `src/parser_registry/engine/validate.py` — quality gates.
7. `src/parser_registry/services/publication.py` — lifecycle публикации.
8. `src/parser_registry/agent/loop.py` и `observation.py` — research и recovery.
9. `src/parser_registry/agent/tools.py` — мост LLM ↔ parser core.
10. `CONTRIBUTING.md` — проверки и правила изменений.

## 6. Что не входит в parser core

- `normalization_*` — отдельная подсистема поверх parser output.
- `webui/` — операторская витрина и отдельное FastAPI-окружение.
- `registry_dream.py`, `registry_pack.py`, `registry_visualize.py` — дополнительные
  read-only адаптеры.
- `rust/` и исторические research-артефакты — вне runtime; крупные архивы находятся в
  `C:\Users\aa.bezkrovnyy\Downloads\test_agent_artifacts`.
