# AGENTS.md — mp_siem_sdk

Независимый адаптер официального MP SIEM SDK. Не является LLM-агентом и не реализует XP.

## Граница

- `rcc` — единственный compiler/linker формул; `normalizer-cli` — единственный MP runtime.
- Не писать собственный XP parser/interpreter и не проверять формулу через узкий custom AST.
- Пакет только передаёт formula/evidence, запускает процессы безопасно и возвращает typed reports.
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
