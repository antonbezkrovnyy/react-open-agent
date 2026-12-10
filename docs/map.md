# Документация Parser Registry

Документация двух самостоятельных агентов: parser agent
(`src/parser_registry/`) и normalization agent (`normalization/src/normalization/`).
Порядок чтения: сначала parser, затем normalization.

## Зачем эта страница

Это карта документации. Она нужна, чтобы понять, какие разделы есть и что
читать под конкретный вопрос, не просматривая весь репозиторий.

## Карта

```text
docs/
  README.md                  # эта карта
  quickstart.md              # что это и с чего начать
  parser/                    # часть I: parser agent
    architecture/            # lifecycle, слои, карта пакета
    concepts/                # доменная модель, issues/results
    workflows/               # сценарии: execute, build, publish, agent
    integrations/            # services и адаптеры
    operations/              # конфигурация, storage, entrypoints, сбои
    guides/                  # как расширять и как поддерживать
  normalization/             # часть II: normalization agent
```

## Что читать в зависимости от вопроса

| Вопрос | Страница |
|---|---|
| «Что это вообще такое?» | `quickstart.md` |
| «Как проходит строка через систему?» | `parser/architecture/parser-lifecycle.md` |
| «Где что лежит в пакете?» | `parser/architecture/package-map.md` |
| «Из чего состоит Registry?» | `parser/concepts/data-model.md` |
| «Почему parser не сработал?» | `parser/workflows/dispatch-execute.md`, `parser/operations/troubleshooting.md` |
| «Как публикуется release?» | `parser/workflows/publication-replay.md` |
| «Как работает агент?» | `parser/workflows/agent-research.md` |
| «Как добавить новый кирпичик/tool/codec?» | `parser/guides/extend.md` |
| «Что нельзя ломать?» | `parser/guides/maintain.md` |
| «Как работает нормализатор?» | `normalization/` (часть II) |

## Статус

- Часть I, parser agent: пишется.
- Часть II, normalization agent: самостоятельный сервис с собственными Evidence, Research, Feedback, drafts/releases и Dream; см. `reference/normalization.md`.
