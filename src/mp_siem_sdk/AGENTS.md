# AGENTS.md — mp_siem_sdk

Независимый адаптер официального MP SIEM SDK. Не является LLM-агентом и не реализует XP.

## Граница

- `rcc` — единственный compiler/linker формул; `normalizer-cli` — единственный MP runtime.
- Не писать собственный XP parser/interpreter и не проверять формулу через узкий custom AST.
- Пакет только передаёт formula/evidence, запускает процессы безопасно и возвращает typed reports.
- `MpGraphArtifact` передаёт graph bytes только контроллеру; `compile_formula`/`replay`/`compare`
  отделяют официальную компиляцию от expectation comparison и кэшируют observations.
- Reference search имеет exact/lexical и опциональный injected-provider hybrid mode с честным
  `lexical_fallback:<диагноз>`; `get_page` обязателен для полных таблиц/секций и pagination.
- Process-wide factories переиспользуют bounded compile/replay/reference caches между агентами;
  `reset_shared_instances` только для изолированных тестов.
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
