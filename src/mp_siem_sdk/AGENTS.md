# AGENTS.md — mp_siem_sdk

Независимый адаптер официального MP SIEM SDK. Не является LLM-агентом и не реализует XP.

## Граница

- `rcc` — единственный compiler/linker формул; `normalizer-cli` — единственный MP runtime.
- Не писать собственный XP parser/interpreter и не проверять формулу через узкий custom AST.
- Пакет только передаёт formula/evidence, запускает процессы безопасно и возвращает typed reports.
- `MpGraphArtifact` передаёт graph bytes только контроллеру; `compile_formula`/`replay`/`compare`
  отделяют официальную компиляцию от expectation comparison и кэшируют observations.
- Multi-case replay использует official streaming stdin/JSONL с exact `body`/statistics/trace-section mapping.
  Любое несоответствие batch-output вызывает fallback к изолированным per-case processes, а не частичный verdict.
- Transient process/transport failures имеют bounded retry внутри общего deadline (`process_retries`,
  `retry_backoff_seconds`). Retry только `mp_sdk_process_failed|mp_sdk_timeout`; compiler/evidence/semantic/
  malformed-output verdicts не повторяются. Reports раскрывают attempts после фактического retry.
- Reference search имеет exact/lexical и опциональный injected-provider hybrid mode с честным
  `lexical_fallback:<диагноз>`; `get_page` обязателен для полных таблиц/секций и pagination.
  Batch ограничен 32 documents/100k символов. Persistent dump по `MP_SIEM_EMBEDDINGS_PATH` атомарен,
  проверяет model/content hashes и не вызывает provider для неизменных документов.
- Process-wide factories переиспользуют bounded compile/replay/reference caches между агентами;
  `reset_shared_instances` только для изолированных тестов.
- Единый optional sidecar запускается одним profile `mp_siem_8.0|mp_siem_28.0` на instance и
  предоставляет только typed validate/compile/replay/compare. Caller не передаёт executable/KB paths;
  sidecar не имеет canonical formula storage и не становится источником для Logicore.
- Домен не импортирует parser/normalization/taxonomy/rule_orchestration/agent_core.
- Ошибки процессов/данных — стабильные коды в typed report, не traceback вместо результата.
- Успешный `rcc` не является доказательством semantics. Replay обязателен.
- Успешный replay не является MP import acceptance или vendor-confirmed coverage.
- Никаких таблиц, миграций, prompts, LLM loops или скрытых defaults кроме пустых schema/appendix,
  которые уже проверены на текущем SDK subset. Сложные правила требуют явных файлов.

## Проверки

```powershell
uv sync
uv run ruff check .
uv run pyright
uv run pytest -q
```
