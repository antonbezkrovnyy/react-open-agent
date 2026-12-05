# Parser Registry 1.0.0

Агент собирает parsers из общих Grok-кирпичиков, безопасно расширяет их через draft и исполняет опубликованный Registry без модели.

**Runtime:** Python 3.14, PostgreSQL, SQLAlchemy ORM + Alembic, psycopg, LangChain ReAct.

## Главная идея

```text
Атомы → составные конструкции → parser-группы → один Registry Release
```

Нет публичных `GrokRevision r2`, `ParserRevision r5` или `Family@53`. Стабильные имена относятся к кирпичикам. Версия `1, 2, 3…` принадлежит только опубликованному Registry целиком.

Для текущего Cisco:

- **3 смысловые группы:** `cisco.106023`, `cisco.106100`, `ipssi`;
- **11 semantic executable variants**, сгруппированных по message ID, grammar и app/host;
- **один active release** в PostgreSQL.

Фактический agent-created Cisco Registry: **release 14**, 18 atoms / 9 composites / 8 ParserDefinitions / 2 runtime Families и **11 semantic leaves**. Исследование и recovery стоили 217 calls / 3 342 273 tokens; replay 1763/1763 — 0 calls / 0 tokens за 26,141 s. Regression hostless была обнаружена и исправлена агентом, поэтому это не uninterrupted cold baseline. Release 14 добавляет строгий PRI/IPv4, полные FieldSpec и expected captures без нового model research.

- Derived Semantic Search по описаниям Families, fields, атомов и composites; embeddings обновляются при публикации, provider failure переходит в lexical fallback. Score не является acceptance.

## Документация

- [Архитектурная карта](docs/architecture-map.md) — фактические слои, зависимости и publication flow.
- [Карта ядра](docs/core-map.md) — краткий onboarding и порядок чтения кода.
- [ADR: луковичная архитектура](docs/adr/0001-onion-architecture.md) — решение и последствия.
- [CONTRIBUTING](CONTRIBUTING.md) — проверки и правила изменений.
- [Документация и генераторы](docs/documentation-toolchain.md) — источники истины и обновление.
- [Выполненный план рефакторинга](docs/refactoring-plan.md) — Фазы 0–5.
- [Операторский Web UI](webui/README.md) — конструктор с live preview, поиск и reuse, Evidence, drafts, releases, Research, качество и offline запуск.
- [Parser Pack YAML](docs/parser-pack-yaml.md) — экспорт конкретного парсера или Family с dependency closure и Evidence.
- [Простое руководство](docs/dag-v1-guide.md) — запуск, дерево и разбор кирпичиков.
- [Что и когда меняется](docs/dag-v1-changes.md) — safe extension, новые ветки и Evidence.
- [Нормативная спецификация](docs/dag-v1-spec.md) — contracts, persistence, gates и семь tools.
- [Literal, Atom, Composite](docs/parser-bricks-spec.md) — целевой контракт кирпичиков, tree diagnosis и publication gates; ещё не описание реализованного runtime.
- [Interpretation и Registry DAG](docs/parser-research-and-registry-dag.md) — исследование RAW, semantic context и минимальная траектория изменения знаний.
- [Implementation contract](docs/parser-implementation-contract.md) — минимальный runtime, tree executor, agent stop rules, security и vertical-slice acceptance.
- [Tools и возвращаемые контракты](docs/parser-tools-contract.md) — аргументы, результаты, ошибки, side effects и ограничения текущего API.
- [План стабилизации и проверки](docs/dag-v1-simplification-plan.md).
- [История исследований](research/README.md) — не текущий API.

## Запуск на Windows

```powershell
docker compose up -d postgres
Copy-Item .env.example .env
uv sync
docker exec dag-v1-postgres psql -U parser -d parser -c "CREATE DATABASE parser_agent"
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_agent"
uv run python corpus.py data/artifact_cisco_firewall.log --run-name agent-cisco-cold
uv run python registry_visualize.py --name agent-cisco-cold
```

Cold corpus запускает agent на пустой Registry: он сам создаёт кирпичики и parsers на незнакомых строках. Для этого нужны `PARSER_AI_API_KEY`, `PARSER_AI_BASE_URL` и `PARSER_AI_MODEL`. Готовый replay затем должен покрыть **1763/1763** уже с `model_calls=0` и `total_tokens=0`.

`examples/cisco_registry.py` — только deterministic regression fixture для tests, а не результат исследования агента.

Ранее сгенерированные деревья и traces перемещены вне репозитория: `C:\Users\aa.bezkrovnyy\Downloads\test_agent_artifacts\research`. Новые запуски пишут в `research/`; эти артефакты игнорируются git и не должны коммититься.

Для model research на новых строках задайте `PARSER_AI_API_KEY`, `PARSER_AI_BASE_URL`, `PARSER_AI_MODEL`, затем:

```powershell
uv run python agent.py "<RAW-строка>"
```

## Проверка

Быстрые unit- и characterization-тесты не требуют PostgreSQL:

```powershell
uv sync
uv run pytest -q -m "not db"
```

Интеграционные тесты с marker `db` работают только с изолированной базой `parser_test`:

```powershell
docker exec dag-v1-postgres psql -U parser -d parser -c "CREATE DATABASE parser_test"
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
$env:PARSER_SEMANTIC_MODE="lexical"
uv run alembic upgrade head
uv run pytest -q -m db
uv run pytest -q
```

Создание test DB выполняется один раз. Не направляйте тесты на рабочие данные. Storage также применяет миграции автоматически при инициализации. Корневой pytest запускает только `tests/`; backend Web UI проверяется отдельной командой из [webui/README.md](webui/README.md).

## Структура

| Путь | Назначение |
|---|---|
| `src/parser_registry/domain/` | Независимые Pydantic-модели, primitives, Issue/Result и tool contracts |
| `src/parser_registry/engine/` | Dependency resolution, execution, dispatch cache и Evidence gates без БД |
| `src/parser_registry/storage/` | PostgreSQL repositories, ORM и `SessionFactory`; `src/parser_registry/migrations/` — Alembic |
| `src/parser_registry/services/` | Publication, research, semantic index/search, websearch и workbench |
| `src/parser_registry/agent/` | ReAct loop, model/limits/metrics, tools, prompts, checkpoints и JSONL trajectory |
| `src/parser_registry/entrypoints/` | CLI и corpus replay |
| `registry_*.py`, `agent.py`, `corpus.py` | Backward-compatible shim-ы для старых импортов |
| `legacy/` | Отключённые от runtime `registry_base` и `schemas`, сохранённые как исторические compatibility-модули |
| `validation.py` | Проверка финального Response |
| `examples/cisco_registry.py` | Model-free Cisco builder |
| `registry_visualize.py`, `registry_visualize.html` | Дерево и offline HTML |
| `grok.py`, `pipeline.py`, `tree_grok.py` | Низкоуровневый matcher substrate: regex, tree DSL и CEF/CSV/KV/JSON codecs |
| `tests/`, `fixtures/characterization/` | Unit/PostgreSQL integration, golden contracts и full-corpus regression |

## Границы

Покрытие corpus не является независимым golden proof каждого capture и не доказывает минимум всех возможных parsers. Старые Registries, Web UI, normalization/mapping, Rust, coordinator/workers и post-hoc dedup не входят в runtime.

Лицензия: [LICENSE](LICENSE).
