# План перехода к простой Parser Registry 1.0.0

## Цель

Собрать систему из переиспользуемых кирпичиков. Убрать публичные numeric revisions отдельных Grok, ParserNodes и Bundles. Один активный Registry, одна версия release на публикацию.

## Границы

- PostgreSQL + SQLAlchemy ORM остаются.
- Старые Registries не мигрируются и не импортируются.
- Model/API research, coordinator и новые эксперименты не запускаются.
- История `research/` сохраняется как история, не как runtime.

## Работы

| Шаг | Файлы | Проверяемый результат |
|---|---|---|
| 1. Typed contracts | `registry_schemas.py` | Atom, Composite, Stage, ParserDefinition, RegistrySnapshot и ParserResponse не имеют numeric revisions. |
| 2. Execution и сборка | `registry_runtime.py` | Зависимости собираются по именам, content hashes вычисляет код, циклы и неизвестные ссылки запрещены. |
| 3. Persistence | `registry_storage.py` | PostgreSQL хранит drafts, immutable releases и один `active_release`; повторная загрузка не меняет release. |
| 4. Publication gates | `registry_runtime.py`, `registry_storage.py` | Positive/negative examples, parser Evidence, required captures и глобальная однозначность обязательны. |
| 5. Cisco из кирпичиков | `examples/cisco_registry.py` | 3 смысловые группы, 11 semantic variants, полное Evidence для 1763 строк. |
| 6. Agent и corpus | `registry_tools.py`, `registry_prompts.py`, `agent.py`, `corpus.py`, `validation.py` | Шесть operations, Response только с `parser_id`; replay не создаёт model client. |
| 7. Дерево | `registry_visualize.py`, `registry_visualize.html` | SVG и offline HTML показывают `RAW → IPSSI/Cisco → message ID → grammar → app/host`, 11 конечных листьев. |
| 8. Удаление старого контура | Удалённые `dag_*.py`, старые agent tests, `semantic.py`, `registry_quality.py`, `examples/lifecycle.py` | Нет второго runtime и независимого source of truth. |
| 9. Документация | `README.md`, `docs/dag-v1-*.md` | Quickstart и before/after примеры соответствуют коду. |

## Проверка

- [x] Cisco in-memory validation: 1763/1763, 0 issues.
- [x] PostgreSQL publication и fresh-process reload: release 1, 14 atoms / 7 composites / 11 semantic parsers / 3 groups.
- [x] Replay нового runtime: 1763/1763, 0 calls, 0 tokens, 0 ambiguity.
- [x] Полный suite: **29 passed**, включая safe atom extension, empty-capture rejection, append-only Evidence, anti-catch-all, capture collisions, near-miss Evidence, schema migration и strict PRI/IPv4.
- [x] Live unknown smoke: agent сам создал parser и безопасно расширил его до release 2; trace `08c834f41cc241f0bad73d3c857397f1`.
- [x] Cold Cisco через agent без builder, затем deterministic constraints migration: release 14, 18 atoms / 9 composites / 8 ParserDefinitions / 2 runtime Families; research + recovery 217 calls / 3 342 273 tokens. Hostless regression обнаружена и исправлена агентом с append-only Evidence.
- [x] RecordSchema: required/optional, static/dynamic, source/type/description, полные expected required captures, layer roles, identity и JSON object stages.
- [x] Финальный replay: **1763/1763**, 0 calls, 0 tokens, 0 ambiguity, 0 blocking Feedback, 26,141 s.
- [x] SVG/HTML проверены в браузере: `IPSSI → KV`, `Cisco → message ID → grammar → app/host`, 11 semantic leaves и RecordSchema.

- [x] Semantic search: derived embeddings, lexical fallback, upsert того же ID, provider failure handling и replay без embedding client.
- [x] Juniper на текущей Registry: новые `juniper_srx.rt_flow_session_deny` и `rt_flow_session_deny_all`; 26/26 без модели, 0 ambiguity, 1,169 s.
- [x] Совместный release 17: 18 atoms / 11 composites / 10 parsers / 3 runtime Families / 39 embeddings. Cisco replay 1763/1763 сохраняется.

Все проверки выполнены. Это не uninterrupted cold baseline и не доказательство минимальной стоимости исследования.
