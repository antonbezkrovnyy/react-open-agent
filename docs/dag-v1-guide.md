# Parser Registry 1.0.0 — простое руководство

## 1. Что это теперь

Система состоит из кирпичиков. Она не требует от инженера разбираться в десятках revisions.

```text
Literals и Атомы → составные Grok → parser-группы → один активный Registry Release
```

**Literal** — точная фиксированная лексема или перечисление лексем без regex.

**Атом** — маленькая деталь, например IP, число или timestamp.

**Composite** — конструкция из literals и атомов: envelope, endpoint или полный payload.

**Parser** — стабильная ветка для конкретной формы сообщения.

**Family** — смысловая группа таких веток, например `cisco.106023`.

**Release** — версия всего Registry. Отдельных версий каждого кирпичика в публичной модели нет.

## 2. Что находится в текущем Cisco

```text
RAW
├── IPSSI
│   └── KV payload · 4 строки
└── Cisco ASA / PIX
    ├── 106100
    │   ├── first hit · 24 строки
    │   └── interval · 6 строк
    │       ├── ASA с host · 2
    │       └── ASA без host · 4
    └── 106023
        ├── TCP / UDP + порты · 1657 строк
        │   ├── ASA без host · 903
        │   ├── ASA с host · 10
        │   └── PIX с host · 744
        ├── ICMP без портов · 70 строк
        │   ├── ASA без host · 40
        │   ├── ASA с host · 8
        │   └── PIX с host · 22
        └── protocol 47 без портов · 2 строки
            └── ASA без host
```

Это **три смысловые группы и 11 конечных executable variants**. Общие кирпичики не отменяют смысловые листья: `app`, наличие `host` и hit-mode задаются через `CaptureCondition`.

Для них используются **14 atoms и 7 composites**. Это не 21 версия: все они существуют одновременно в одном Registry Release.

## 3. Как разбирается строка

```text
RAW
  ↓
Envelope: pri, дата, optional host, тело
  ↓
Payload: Grok или KV codec
  ↓
Captures + пустой residual
```

Один `SYSLOG_RFC3164` принимает оба варианта:

```text
<132>Feb 12 2023 13:21:55: %ASA-...
<132>Feb 12 2023 13:00:30 10.11.200.67 : %ASA-...
```

Поэтому `host` и `без host` не требуют двух parser-групп.

`ASA_106023_PORTS` одновременно принимает TCP и UDP, ASA и PIX, наличие или отсутствие hit-stamps. Это пример расширения через общие кирпичики, а не размножения parsers.

## 4. Запуск

Нужны Docker Desktop, Python 3.14 и `uv`.

```powershell
docker compose up -d postgres
Copy-Item .env.example .env
uv sync
uv run python -m examples.cisco_registry
```

### Autonomous cold research

Основной режим — agent на пустой БД. Builder здесь не используется:

```powershell
docker exec dag-v1-postgres psql -U parser -d parser -c "CREATE DATABASE parser_agent"
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_agent"
uv run python corpus.py data/artifact_cisco_firewall.log --run-name agent-cisco-cold
```

Агент сам создаёт атомы, composites, parser-ветки и Evidence. Его имена и их количество не задаются заранее. Для model research нужны `PARSER_AI_API_KEY`, `PARSER_AI_BASE_URL`, `PARSER_AI_MODEL`.

Для внешней проверки vendor/message IDs доступен `web_search` через локальный SearXNG: `docker compose up -d searxng`, endpoint `http://127.0.0.1:58080`. Переменные `SEARXNG_BASE_URL` и `SEARXNG_TIMEOUT_SECONDS` задаются при необходимости. Полная RAW и наблюдаемые IP в web query не отправляются.

`examples/cisco_registry.py` нужен только как deterministic regression fixture: он проверяет, что система способна исполнить 3 groups / 11 semantic variants и 1763 Evidence. Это не результат исследования агента.

### Replay

```powershell
uv run python corpus.py data/artifact_cisco_firewall.log --run-name bricks-cisco
```

Проверяется новый процесс и PostgreSQL persistence. Ожидается:

```text
1763/1763 covered
model_calls=0
total_tokens=0
uncovered=[]
ambiguous=[]
```

Фактический agent-created run сохранён в `research/agent-cisco-cold-v2.replay.summary.json`:

- release 14, 18 atoms, 9 composites, 8 ParserDefinitions, 2 runtime Families;
- 11 semantic leaves, включая общий parser для host/без host;
- cold research + recovery: 217 calls, 3 342 273 tokens;
- replay: 1763/1763, 0 calls, 0 tokens, 0 ambiguity, 26,141 s.

Это не uninterrupted cold baseline: hostless regression была найдена при acceptance и затем исправлена самим агентом с append-only Evidence.

### Дерево

```powershell
uv run python registry_visualize.py --name agent-cisco-cold-v2
```

Откройте `research/agent-cisco-cold-v2.html` двойным кликом. Веб-сервер и PostgreSQL для просмотра файла не нужны. SVG: `research/visualizations/agent-cisco-cold-v2-tree.svg`.

## 5. Как расширять систему

### Изменилось только значение

Новый IP, username, port или timestamp ничего не создаёт. Parser просто исполняется.

### Изменилась grammar того же события

Изменяется только нужная ветка той же Family. Family не дублируется.

### Нужно расширить атом

1. В draft меняется один Atom.
2. Код пересобирает все composites и их dependency pins.
3. Проверяются examples и Evidence всех зависимых parsers.
4. После успеха публикуется **один следующий release**.

Пример в regression test: `IP_TOKEN` расширяется IPv6-зоной, все 1763 прежних строк продолжают проходить, release меняется 1→2, parsers остаётся одиннадцать.

### Изменение несовместимо

Нельзя молча заменить атом для всех. Создаётся новый атом или отдельная ветка только там, где это нужно. Старый active release не меняется до успешной публикации.

### Формат неизвестен

Результат `unknown`, parser=null и blocking Feedback. Общий `.*` parser запрещён.

Подробнее: [Что и когда меняется](dag-v1-changes.md).

## 6. RecordSchema и ограничения

Каждый parser возвращает не только captures, но и описание выходных полей:

- `required` или `optional`;
- `static` — фиксированное значение, например `msg_id=106023`, или `dynamic`;
- `source`, `type` и `description`.

Positive Evidence содержит точные значения всех required fields. Parser без nonempty captures, с collision полей, catch-all grammar или отсутствующей near-miss Evidence не публикуется.

PRI ограничен прямо в Grok:

```regex
^<(19[01]|1[0-8]\d|[1-9]?\d)>$
```

Проверено: `<0>` и `<191>` принимаются, `<192>` и `<999>` отклоняются. IPv4 octets тоже ограничены 0..255. Типы и последующая semantic normalization остаются отдельным этапом.

## 7. Agent

Для новой RAW без подходящего parser:

```powershell
uv run python agent.py "<RAW-строка>"
```

Для model research нужны `PARSER_AI_API_KEY`, `PARSER_AI_BASE_URL`, `PARSER_AI_MODEL`. Готовый replay модель не создаёт.

Agent имеет семь operations:

```text
inspect → web_search → execute → save_draft → validate_draft → publish_draft → execute
                               ↘ feedback при ограничении
```

Response содержит `decision`, `parser_id`, `log_description`, `reason` и optional `research_report`. Для `extend/new_branch` ResearchReport обязателен; его RecordSchema совпадает с executable parser. Модель не возвращает parser JSON и не назначает revisions.

## 8. Tests

```powershell
docker exec dag-v1-postgres psql -U parser -d parser -c "CREATE DATABASE parser_test"
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
uv run pytest -q
```

База создаётся один раз. Tests намеренно очищают только `parser_test`.

Проверяются:

- 3 groups / 11 semantic variants и все 1763 строки;
- PostgreSQL reload и idempotent publication;
- safe extension release 1→2;
- запрет incompatible atom change, cycles, ambiguity и invalid Evidence;
- KV codec и required captures;
- семь tools, Response и unknown Feedback;
- fresh-process replay и дерево.

## 9. Файлы

| Что нужно | Где находится |
|---|---|
| Кирпичики и contracts | `registry_schemas.py` |
| Execution и gates | `registry_runtime.py` |
| PostgreSQL | `registry_storage.py` |
| Cisco builder | `examples/cisco_registry.py` |
| Agent tools | `registry_tools.py` |
| Replay | `corpus.py` |
| Дерево | `registry_visualize.py`, `registry_visualize.html` |

## 10. Juniper и Semantic search

Juniper был запущен на той же Registry, не на отдельной fixture. Агент создал `juniper_srx` и две ветки: `rt_flow_session_deny` и `rt_flow_session_deny_all`, поскольку у них разный verdict contract. При этом базовые атомы и composites переиспользуются.

Semantic search ранжирует candidates по описаниям и embeddings. Индексируются Family, ParserDefinition, Layers, FieldSpec, Literal, Atom, Composite, Evidence и ResearchReport; доступен фильтр `kinds`. Это derived index, а не второй источник истины. Перед первым research выполняется embedding preflight; ошибка обязательной индексации блокирует publish с `semantic_index_failed`, а search явно сообщает lexical fallback. Score сам по себе ничего не доказывает: execute и Evidence обязательны. Replay его не вызывает. Если настоящего reranker API нет, rerank-стадия просто пропускается, без LLM-имитации.

Фактический результат:

- Juniper: 26/26, 0 calls, 0 tokens, 0 ambiguity, 1,169 s;
- Cisco: 1763/1763, 0 calls, 0 tokens, 0 ambiguity;
- release 17: 18 atoms, 11 composites, 10 parsers, 3 runtime Families, 39 embeddings;
- semantic upsert повторной публикации того же parser_id проверен отдельным regression test.

Дерево Juniper: [HTML](../research/agent-juniper.html) и [SVG](../research/visualizations/agent-juniper-tree.svg).

## 11. Ограничения

- Полное coverage доказывает исполнение и однозначность на этом corpus, не независимую правильность каждого поля.
- Пять variants не заявлены как математический минимум.
- Старые исследования не являются текущим runtime.
- Model research cost новой системы отдельно не оценивался и не должен выдаваться за доказанную экономию.
