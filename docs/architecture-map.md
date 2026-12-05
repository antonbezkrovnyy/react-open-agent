# Архитектурная карта Parser Registry 1.0.0

Документ описывает фактическую структуру после рефакторинга. Источник истины —
`src/parser_registry/`, `tests/` и ADR `docs/adr/0001-onion-architecture.md`.

## 1. Система

Агент исследует RAW-строки и собирает из Literal/Atom/Composite детерминированные
парсеры. Публикация создаёт один immutable Registry Release в PostgreSQL; replay
работает без LLM.

```text
Literal + Atom → Composite (grok/tree) → ParserDefinition (Layer DAG) → Registry Release
```

Основное разделение:

- **Research (LLM)** — только для непокрытых форм, ограничен calls/deadline.
- **Runtime** — детерминированные build/execute/dispatch/validate без модели и БД.
- **Persistence** — mutable drafts, immutable releases и один `active_release` pointer.
- **Application services** — publication, research, semantic и workbench.

## 2. Луковичная архитектура

```mermaid
flowchart TB
    subgraph ENTRY["Внешние адаптеры"]
        CLI["entrypoints/cli.py"]
        CORPUS["entrypoints/corpus.py"]
        UI["Web UI + compatibility shims"]
    end

    subgraph AGENT["agent/"]
        LOOP["loop.py / observation.py"]
        TOOLS["tools.py: семь operations"]
        PROMPTS["prompts/*.md"]
        OBS["checkpoint.py / trajectory.py"]
    end

    subgraph SERVICES["services/"]
        PUB["publication.py"]
        RESEARCH["research.py"]
        SEM["semantic.py / websearch.py"]
        WORK["workbench*.py"]
    end

    subgraph ENGINE["engine/ — без БД"]
        BUILD["build.py"]
        EXEC["execute.py / fields.py / layers.py"]
        DISP["dispatch.py + bounded cache"]
        VALID["validate.py"]
        MATCH["matchers/"]
    end

    subgraph STORAGE["storage/"]
        DB["db.py: SessionFactory"]
        REPO["drafts / releases / feedback / research / semantic_index"]
        MIG["migrations/: Alembic"]
    end

    subgraph DOMAIN["domain/"]
        MODELS["models.py / primitives.py"]
        ISSUES["issues.py / tool_results.py"]
        LEGACY["legacy.py: старые типы matchers"]
    end

    PG[("PostgreSQL")]
    FILES[("research/: generated JSONL/HTML/SVG, ignored")]
    ARTIFACTS[("Внешний artifact archive")]

    CLI --> LOOP
    CORPUS --> DISP
    CORPUS --> LOOP
    UI --> WORK
    UI --> REPO
    LOOP --> TOOLS
    LOOP --> OBS
    TOOLS --> BUILD
    TOOLS --> DISP
    TOOLS --> PUB
    TOOLS --> SEM
    PUB --> BUILD
    PUB --> VALID
    PUB --> REPO
    PUB --> SEM
    RESEARCH --> REPO
    RESEARCH --> SEM
    SEM --> REPO
    WORK --> BUILD
    WORK --> DISP
    WORK --> SEM
    BUILD --> MODELS
    EXEC --> MODELS
    DISP --> EXEC
    VALID --> BUILD
    VALID --> DISP
    REPO --> MODELS
    DB --> PG
    MIG --> PG
    OBS --> FILES
    FILES -. "перемещение, не удаление" .-> ARTIFACTS
```

Корневые `registry_*.py`, `agent.py`, `corpus.py` — compatibility shim-ы для старых
импортов. `registry_base.py` и `schemas.py` сохранены в `legacy/` и не используются
runtime.

## 3. Границы зависимостей

`import-linter` закрепляет четыре правила:

1. `domain` не импортирует другие слои проекта.
2. `engine` не зависит от storage/services/agent/entrypoints.
3. `storage` не зависит от engine/services/agent/entrypoints.
4. `services` не зависит от agent/entrypoints.

`pyright` покрывает `domain` и `engine`. Fast tests работают без PostgreSQL;
интеграционные тесты помечены `db` и используют только `parser_test`.

## 4. Research flow

1. `entrypoints/corpus.py` или CLI вызывает `dispatch(active_snapshot, raw)`.
2. При `covered` возвращаются captures/residual без модели; при `ambiguous` — failure
   и feedback; при `unknown` агент получает diagnosis.
3. Модель вызывает `inspect`, `web_search`, `execute`, `save_draft`,
   `validate_draft`, `publish_draft`, `feedback`.
4. `validate_draft` сначала проверяет components, затем release.
5. `services.publication` создаёт release и semantic index атомарно.
6. Runner проверяет `ParserResponse`, сохраняет research и пишет buffered JSONL trace.
7. Следующий replay снова использует только deterministic engine.

## 5. Publication flow

```mermaid
flowchart TD
    A["get_draft + status"] --> B{"base_release == active_release?"}
    B -->|нет| S["stale + report"]
    B -->|да| H["with_evidence_history"]
    H --> N["compute/apply near-miss evidence"]
    N --> V["validate_snapshot"]
    V -->|issues| R["rejected + validation report"]
    V -->|ok| C{"content_hash существует?"}
    C -->|да| U["unchanged + refresh semantic index"]
    C -->|нет| L["with_for_update: draft + active_release"]
    U --> L
    L --> I["release + active_release + semantic index"]
    I -->|index error| X["rollback"]
    I -->|ok| P["published"]
```

`with_for_update` защищает финальный переход. Ошибка semantic index откатывает
транзакцию. Повторная публикация одинакового content hash возвращает `unchanged`.

## 6. Модель данных

- `Layer.source`: ровно один `$raw` root или `SourceRef(layer, path)` с JSON Pointer.
- `mode`: `fullmatch` или `probe`; probe codec поддерживает JSON.
- `kind`: `grok` или `codec` (`cef/csv/kv/json`).
- `dispatch`: один match → `covered`, несколько → `ambiguous`, ноль → `unknown` с
  diagnosis лучшего failed stage/layer.
- `RegistrySnapshot.content_hash()` — идентичность содержимого, release version не
  входит в hash.
- Tool responses содержат `schema_version: "1.0"`; `ParserResponse` и prompt text не
  изменились.

## 7. Артефакты и документация

`research/*` игнорируется, кроме `research/README.md`. Historical research,
Rust target, `.tmp_logicore*` и проектный `.kimi-code` перемещены без удаления в
`C:\Users\aa.bezkrovnyy\Downloads\test_agent_artifacts`. Входные replay-фикстуры
хранятся в `fixtures/replay/`.

Практические правила находятся в `CONTRIBUTING.md`, контракт tools — в
`docs/parser-tools-contract.md`, onboarding — в `docs/core-map.md`.
