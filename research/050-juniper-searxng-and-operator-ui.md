# R050 — Juniper, SearXNG и операторский UI Parser Registry

> Практическая проверка нового формата на текущей PostgreSQL-базе показала полное execution coverage, но ошибочную vendor/field семантику. Для внешней проверки добавлен локальный SearXNG и model-facing `web_search`. Отдельно реализован React + FastAPI интерфейс оператора для просмотра и изменения Registry.

## Executive summary

- Junos `RT_FLOW_SESSION_DENY`, 26 RAW: **26/26 covered**, 4 model research, 22 строки покрыты без нового research. Replay: **26/26 без модели**, failures/uncovered/ambiguous отсутствуют.
- Active release вырос **15 → 19**: добавлены 4 ParserDefinition. Стоимость — **51 model call, 2 203 702 tokens, 729,231 s**.
- Coverage не совпал с качеством смысла: все новые ветки ошибочно названы `cisco.asa.rt_flow_*`; source/destination zones интерпретированы как VRF и `UNKNOWN`.
- Контекстное якорение подтверждено фактическим `inspect`: 12 из 14 parsers были Cisco, все 6 semantic candidates — `cisco.asa.*`; prompt также содержал пример `%ASA-`.
- Добавлены локальный SearXNG и седьмой agent tool `web_search`. Реальный запрос возвращает Juniper Support и Juniper Syslog Explorer. Полная RAW и наблюдаемые IP в query запрещены.
- Полный parser suite: **98 passed**. После финального URL-filter: **8 targeted tests passed**. Web UI: **11 API tests passed**, production build успешен.
- Повторный Juniper-прогон с SearXNG **не выполнялся**: исправление vendor/captures новым tool ещё не доказано. Текущий release 19 сохраняет описанные семантические дефекты.

## 1. Исходные условия и воспроизводимость

Использована существующая БД `parser_quality_cold_20261203`, а не новый Registry:

| Параметр | Значение |
|---|---|
| До прогона | release 15, 14 parsers, 3 Families, 84 Evidence, 479 embeddings |
| Вход | `artifact_juniper.log`, 26 RAW Junos |
| Run | `agent-juniper-current-20261203` |
| LLM | `deepseek-flash`, smoke call успешен |
| Embeddings | `embedding`, preflight успешен, 2560 dimensions |
| Прошлые Juniper-артефакты | Не перезаписывались |

Команда исследования:

```bash
PYTHONPATH='.venv/Lib/site-packages' \
PARSER_DATABASE_URL='postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_quality_cold_20261203' \
PARSER_TRACE_PATH='research/agent-juniper-current-20261203.traces.jsonl' \
webui/.venv/Scripts/python.exe corpus.py \
  'C:/Users/aa.bezkrovnyy/Downloads/opensecuritydatalake/parser-react/data/artifact_juniper.log' \
  --run-name agent-juniper-current-20261203
```

Повтор выполнен той же командой без изменения Registry или входа.

## 2. Результат Junos

| Метрика | Initial | Replay |
|---|---:|---:|
| Всего RAW | 26 | 26 |
| Covered | 26 | **26** |
| Model research | 4 | **0** |
| Covered без нового research | 22 | 26 |
| Uncovered / ambiguous / failures | 0 / 0 / 0 | 0 / 0 / 0 |
| Model calls | 51 | **0** |
| Total tokens | 2 203 702 | **0** |
| Duration | 729,231 s | 10,299 s |

Итоговый release 19:

- 37 Literal, 20 Atom, 49 Composite;
- 18 ParserDefinition, 3 Families;
- 110 Evidence, из них 28 положительных;
- 634 semantic embeddings;
- 20 Feedback, все resolved; open/blocking — 0;
- 0 issues детерминированной проверки положительных Evidence.

Usage по 26 RAW:

| ParserDefinition | RAW |
|---|---:|
| `cisco.asa.rt_flow_session_deny_hostname` | 12 |
| `cisco.asa.rt_flow_session_deny_all_hostname` | 8 |
| `cisco.asa.rt_flow_session_deny_app_hostname` | 5 |
| `cisco.asa.rt_flow_session_deny_all_app_hostname` | 1 |

Первая ветка потребовала 19 model calls и 962 316 tokens. Во всех четырёх research `duplicate_tool_calls=0`: рост стоимости нельзя объяснить простыми повторами tools.

## 3. Почему execution success не означает качество

### 3.1. Vendor и Family

Все четыре ParserDefinition ошибочно отнесены к `cisco.asa`, а описания называют формат Cisco ASA NSEL. В действительности вход содержит Juniper Junos `RT_FLOW_SESSION_DENY`.

Фактический первый `inspect` показал сильный контекстный перекос:

- 12 из 14 существующих parsers — Cisco;
- содержательные Family descriptions — `cisco.asa` и `cisco.firepower`;
- top-6 semantic candidates — только `cisco.asa.*`, лучший score `0,628168`;
- diagnosis также относилась к ближайшему Cisco parser, хотя доказывала лишь structural mismatch;
- в prompt присутствовал пример Literal `%ASA-`.

Это доказывает наличие якорящего контекста, но не позволяет объявить его единственной причиной ошибки.

### 3.2. Поля zones/application

Модель создала `src_vrf/dst_vrf` из токенов `vrf-*`, а `src_zone/dst_zone` заполнила статическим `UNKNOWN`. По формату Junos эти позиции являются source/destination zone; `UNKNOWN` относится к application/nested-application. Дополнительный ориентир: [Juniper NGFW format, Sekoia](https://docs.sekoia.com/integration/categories/network_security/juniper_ngfw/).

Следовательно, нулевые structural quality issues не подтверждают правильность captures. Они доказывают только согласованность ParserDefinition, RecordSchema и собственных Evidence модели.

### 3.3. Taxonomy

Созданы 4 ветки, тогда как прежний эксперимент R021 использовал 2. Это отмечено как вопрос для review, а не автоматически как ошибка: целесообразность разделения app-вариантов требует отдельного сравнения dispatch contract и Evidence.

### 3.4. Feedback

Текущий прогон добавил #19 и #20 `research_schema_mismatch`; обе записи resolved после прохождения ParserResponse/execution/persistence checks. Модель **не сообщила** в Feedback о неверном vendor или zones. Feedback поэтому нельзя считать журналом всех смысловых сомнений.

## 4. SearXNG и `web_search`

### 4.1. Реализация

Добавлены:

- `registry_web.py` — HTTP client SearXNG;
- `web_search(query, limit=5)` в `registry_tools.py`;
- локальный service `searxng` в `compose.yaml`;
- `deploy/searxng/settings.yml` с JSON API;
- `SEARXNG_BASE_URL` и `SEARXNG_TIMEOUT_SECONDS` в `.env.example`;
- контракт в `docs/parser-tools-contract.md` и правила исследования в `registry_prompts.py`.

Agent operations теперь:

```text
inspect → web_search → execute → save_draft → validate_draft → publish_draft → feedback
```

`web_search` используется только при необходимости внешнего контекста и не участвует в replay.

### 4.2. Security и ошибки

- query ограничен 300 символами;
- newline и IP-адреса отклоняются как `unsafe_query`;
- prompt запрещает RAW, hostname, username и наблюдаемые capture values;
- timeout по умолчанию 15 s;
- limit — 1..10;
- опциональный `SEARXNG_API_KEY` передаётся только как Bearer token;
- malformed/non-HTTP(S) URLs отбрасываются;
- сбой возвращается как `searxng_unavailable`, а не как отсутствие документации.

Endpoint доступен только на `127.0.0.1:58080`.

### 4.3. Prompt против якорения

Пример `%ASA-` заменён на нейтральный `%APP-`. Добавлены явные правила:

- diagnosis и semantic candidates доказывают только структурное сходство, не vendor/Family;
- новая message/product grammar требует обезличенный search;
- приоритет — официальная документация;
- URL сохраняется в `FieldSpec.sources` или `Uncertainty.sources`;
- неподтверждённая семантика фиксируется как uncertainty.

### 4.4. Реальный search

Запрос `Juniper Junos RT_FLOW_SESSION_DENY` успешно вернул официальные Juniper Support pages и:

```text
https://apps.juniper.net/syslog-explorer/?msg=RT_FLOW_SESSION_DENY&sw=Junos+OS&rel=22.4R2
```

Это подтверждает доступность внешнего контекста, которого не было в исходном прогоне. Full-text source fetching пока не реализован: snippet является навигационным контекстом, а не самостоятельным доказательством полной grammar.

## 5. Операторский React + FastAPI UI

Добавлен `webui/` — рабочее место автора парсеров, а не runtime/incident dashboard.

Реализовано:

- выбор PostgreSQL-базы и маскирование пароля;
- выполнение произвольной RAW с `covered/unknown/ambiguous`, captures и diagnosis;
- универсальные positive/negative Evidence без Cisco-specific presentation contract;
- дерево `Family → ParserDefinition → Layer`;
- вкладки Composite/Atom/Literal с количеством;
- дерево Composite до Atom/Literal и подсчёт зависимостей;
- списки композитов и parsers, где участвует Atom/Literal, включая вложенные зависимости и deep links;
- drafts, diff added/removed/changed, validation, execute и publish;
- release diff с before/after;
- читаемые ResearchReport, Feedback и конкретные Quality issues;
- встроенная документация оператора.

Исправлены найденные при browser acceptance дефекты:

- `#editor/{parser_id}` ранее не разбирался из-за проверки hash без `#`, поэтому открывался шаблон;
- stale Evidence сохранялся после смены БД;
- negative Evidence ошибочно учитывались как failures качества;
- dependency usage сначала считался по hash-значениям вместо имён в ключах;
- длинные Research summaries и лишние колонки ломали компактность таблиц;
- overview брал число embeddings из старого replay summary, а не из текущей БД.

UI запущен на release 19 в semantic mode. Production build проходит; **11 API tests passed**. Основные переходы проверены в браузере, включая `WORD → WORD_EVENT → custom.event` и редактирование выбранного `cisco.asa.access_list_deny_106023`.

## 6. Проверки

| Проверка | Результат |
|---|---|
| Полный parser suite | **98 passed, 17 warnings** |
| SearXNG + registration после финального URL-filter | **8 passed** |
| Реальный `web_search.invoke()` | Успешно, официальные Juniper URLs |
| Web UI API | **11 passed** |
| Frontend production build | Успешно |
| Junos replay | **26/26**, 0 model calls, 0 failures |
| `docker compose config --quiet` | Успешно |

Полный suite запускался на изолированной `parser_test`, а не на рабочей БД.

## 7. Ограничения результата

1. SearXNG добавлен **после** Juniper-прогона; улучшение vendor/captures новым tool ещё не проверено end-to-end.
2. Release 19 содержит неверные Cisco names и zone/application semantics и не должен считаться эталонным Junos Registry.
3. Нет independent golden dataset для всех captures и доказанной оптимальной taxonomy.
4. Нет full-text source fetching и привязки цитат полного документа к каждому claim.
5. Безопасного `rename_parser`/`rename_component` с каскадным обновлением ссылок пока нет; family и descriptions редактируются проще, чем идентификаторы.
6. Стоимость остаётся высокой: 2,2 млн tokens на 26 строк, несмотря на отсутствие duplicate tool calls.

Следующая проверка должна выполняться на копии или новой тестовой БД: одна Junos RAW → `web_search` → подтверждённый vendor → корректные zones/application → deterministic replay. Только после этого стоит исправлять production-like release и сравнивать стоимость траектории.

## 8. Артефакты

- `research/agent-juniper-current-20261203.initial.summary.json`;
- `research/agent-juniper-current-20261203.replay.summary.json`;
- `research/agent-juniper-current-20261203.progress.jsonl`;
- `research/agent-juniper-current-20261203.traces.jsonl`;
- `registry_web.py`, `registry_tools.py`, `registry_prompts.py`;
- `compose.yaml`, `deploy/searxng/settings.yml`;
- `webui/README.md`;
- `tests/test_web_search.py`, `tests/test_agent_registry.py`.

[← R049](049-quality-remediation.md) · [Все исследования](README.md)
