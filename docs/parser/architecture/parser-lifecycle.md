# Жизненный цикл

## Зачем эта страница

Увидеть всю систему на одной схеме: от сырой строки до опубликованного
Registry и детерминированного replay. Это карта, по которой дальше можно
спускаться в отдельные этапы.

## Основной цикл

```mermaid
flowchart TD
  RAW[RAW] --> D[dispatch]
  D -->|один match| C[covered]
  D -->|несколько| A[ambiguous]
  D -->|ни одного| U[unknown]
  C --> E[execute_parser]
  E --> CAP[captures / residual / trace]
  U --> DIAG[diagnosis]
  DIAG --> R[agent research]
  R --> DR[draft]
  DR --> V[validate]
  V --> P[publication]
  P --> REG[immutable release]
  REG --> D
  A --> REJ[reject + matches]
  P --> REP[deterministic replay]
```

Главная идея: **версия принадлежит только опубликованному Registry целиком**.
У кирпичиков и парсеров нет публичных numeric revisions — есть стабильные
имена и content hash.

## Sequence: один цикл исследования

```mermaid
sequenceDiagram
  participant U as Пользователь / corpus
  participant AG as agent
  participant T as tools
  participant EN as engine
  participant DB as PostgreSQL
  participant IDX as semantic index

  U->>AG: RAW
  AG->>T: inspect(raw)
  T->>EN: dispatch(snapshot, raw)
  EN-->>T: covered / unknown / ambiguous
  T-->>AG: результат + diagnosis
  AG->>T: execute / web_search
  AG->>T: save_draft(atoms, composites, parsers)
  T->>DB: save_draft
  AG->>T: validate_draft(release)
  T->>EN: validate_snapshot
  AG->>T: publish_draft
  T->>DB: publish_draft
  DB->>IDX: index_snapshot
  AG-->>U: ParserResponse
```

## Этапы

1. **Dispatch** (`engine/dispatch.py`) исполняет каждый parser и выбирает:
   ровно один match → `covered`, больше одного → `ambiguous`, ни одного →
   `unknown` с диагностикой самой продвинутой неудачи. Подробно:
   `parser/workflows/dispatch-execute.md`.
2. **Execute** (`engine/execute.py`) проходит Layer DAG, собирает captures,
   проверяет applicability, типы и обязательные поля.
3. **Research** (`agent/`) исследует непокрытую RAW и предлагает
   `ParserResponse`. Подробно: `parser/workflows/agent-research.md`.
4. **Build** (`engine/build.py`) собирает snapshot: мержит кирпичики,
   разрешает зависимости, проверяет циклы, обогащает Evidence.
   Подробно: `parser/workflows/build-and-validate.md`.
5. **Validate** (`engine/validate.py`) проверяет архитектуру, контракты,
   Evidence и глобальную однозначность dispatch.
6. **Publish** (`services/publication.py`) создаёт неизменяемый release:
   stale-проверка, валидация, content hash, `FOR UPDATE`, semantic index.
   Подробно: `parser/workflows/publication-replay.md`.
7. **Replay** (`entrypoints/corpus.py`) повторно прогоняет корпус без модели
   по опубликованному Registry.
8. **Dream** (`entrypoints/dream.py`) повторно обрабатывает оставшиеся
   unknown/ambiguous и typed extraction feedback, выполняет metamorphic
   capture probes, локализует описания и Research в обе стороны, безопасно
   компактизирует Literal/Atom/Composite и очищает published drafts через обычный release lifecycle.

## Три исхода dispatch

```text
covered   → ровно один parser разобрал RAW
ambiguous → несколько parser'ов разобрали RAW; нужен явный отказ, не first-match
unknown   → ни один; возвращается diagnosis лучшей попытки
```

## Куда дальше

- Устройство слоёв: [луковичные слои](onion-layers.md).
- Что где лежит: [карта пакета](package-map.md).
- Детали одного этапа: workflows-разделы документации.
