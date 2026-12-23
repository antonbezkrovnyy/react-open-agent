# agent_core

Общее ядро **механизмов** агентов экосистемы. Критерий отбора: один и тот же
механизм нужен нескольким агентам — он здесь; появляется только в одном агенте —
живёт в агенте. Плановый док паритет-прохода удалён по завершении
(2026-12), решения — в git-истории и `AGENTS.md` потребителей.

Что переехало (без изменения поведения):

| Модуль | Что | Откуда |
|---|---|---|
| `trajectory.py` | `TrajectoryRecorder` — append-only JSONL-трасса прогона, дедуп tool-вызовов по fingerprint, `summary()` | `parser_agent.agent.trajectory` (нормализатор уже читал её через seam — seam удалён) |
| `prompting.py` | `prompt_hash`, `escape_log_markers` (`<log>`-граница), `unwrap_json_fence` (снятие markdown-обёртки ответа) | `agent/prompts` parser/normalization; taxonomy использует тот же механизм, циклы ре-импортируют фенс |
| `checks.py` | движки `main_error_codes` / `main_domain_docs` | `scripts/check_*.py` parser/normalization; taxonomy использует те же тонкие конфиг-обёртки (каталог/модули/ALLOW_MISSING — у агента) |
| `llm.py` | `make_chat_model` — сборка ChatDeepSeek; общий Neuraldeep profile `qwen4-unlim-xl` (138k context), max output 16384, temperature/retries/streaming controls | `parser_agent.agent.model` (typed env-обвязка общая для всех агентов) |
| `metrics.py` | `make_model_metrics` / `record_model_metrics` — бюджет вызовов/токенов из `usage_metadata` | `parser_agent.agent.metrics` (у парсера модуль — ре-экспорт) |
| `websearch.py` | `searxng_search(query, limit, *, config_value, http)` — SearXNG с гардами обезличивания (RAW/IP/мультистрока не уходят в сеть) | `parser_agent.services.websearch` (сервисы parser/normalization — ENV-обвязки с точками инъекции) |
| `embedding.py` | `normalize_vector` / `encode` / `encode_many` / `lexical_score`; `qwen3-embedding-4b` profile с обязательным 2560-dimension guard | `parser_agent.services.semantic` (OpenAI-клиент остаётся у агентов) |

Переезд второй группы (llm/metrics/фенс/websearch/embedding, 2026-12-14) закрыл
TODO(shared-kernel) в seam-контракте нормализатора: 16 `ignore_imports` стало 4,
оставшиеся — осознанные межпакетные интерфейсы, не отложенное ядро. Ядро не
читает конфигурацию и не строит сетевые клиенты: значения и клиенты приходят
параметрами — ENV-ключи и патч-точки тестов живут у потребителей.

Компакция (`compaction.py`): `compaction_middleware(keep_rounds, preview_chars,
on_fold)` — middleware для `create_agent`, сворачивает tool-результаты старше
`keep_rounds` раундов в дайджест на уровне model-запроса (`request.override`);
персистентная история, checkpoint-ledger и трасса остаются полными. Конфиг —
у потребителя env-таблицей (`*_AGENT_COMPACT_KEEP_ROUNDS` / `..._PREVIEW`),
факт свёртки — в трассу через `on_fold`.

Обмен требованиями (`exchange.py`, добавлен как общий механизм):
`ExchangeRequest` / `ExchangeResponse` — конверт «кто кому шлёт требование и
чем закрывает чужое»: адресант != адресат, timezoned-время, `extra=forbid`,
`signature()` — идемпотентный отпечаток (без created_at) для дедупа на
storage; `payload` открыт — каталоги категорий и статус-машины остаются у
потребителей, закрытого списка агентов в ядре нет (новый агент не должен
ломать ядро).

Триггер сна (`dream_trigger.py`): `DreamTrigger(max_age_seconds,
min_new_inputs).due(last_run_at, inputs_since_last_run, now)` — арифметика
зрелости сна по времени или объёму входа. Инвариант сна у потребителей:
**работа (recovery/кандидаты) → детерминированная компактификация после
работы под equivalence-гейтом → верификация/публикация только при всём
зелёном → закрытие почты (требований/фидбеков) последним шагом** — так
устроены `run_dream` нормализатора и `apply_dream` парсера.

Taxonomy использует trajectory/prompting/checks, llm/metrics/compaction и embedding;
её case/research/feedback, loop и mapping validation остаются в `taxonomy_agent`.
Web подключён транзитивно; exchange и Dream используются только parser/normalization.

Чего здесь **нет** и не будет без явного решения: loop/limits/cases/validation,
проверки гейта, промпт-шаблоны и доменные модели — это смысловое ядро агента.
Домен агентов (`domain/`) ядро не импортирует: форма и идентичность — внутри
агента, ядро — только механика исполнения/наблюдения.

## Проверки

```powershell
cd src/agent_core
uv run ruff check .
uv run pytest -q
```
