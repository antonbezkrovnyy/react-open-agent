# agent_core

Общее ядро **механизмов** агентов экосистемы (`DESIGN_agent-parity.md`,
раздел «Что общее (факторизуем сразу), что нет»). Правило трёх уже сыграло:
один и тот же код жил дословно в двух агентах — он здесь.

Что переехало (без изменения поведения):

| Модуль | Что | Откуда |
|---|---|---|
| `trajectory.py` | `TrajectoryRecorder` — append-only JSONL-трасса прогона, дедуп tool-вызовов по fingerprint, `summary()` | `parser_agent.agent.trajectory` (нормализатор уже читал её через seam — seam удалён) |
| `prompting.py` | `prompt_hash`, `escape_log_markers` (`<log>`-граница) | `agent/prompts` обоих агентов (копии были идентичны) |
| `checks.py` | движки `main_error_codes` / `main_domain_docs` | `scripts/check_*.py` обоих агентов (скрипты остались тонкими конфиг-обёртками: каталог/модули/ALLOW_MISSING — у агента) |

Компакция (`compaction.py`): `compaction_middleware(keep_rounds, preview_chars,
on_fold)` — middleware для `create_agent`, сворачивает tool-результаты старше
`keep_rounds` раундов в дайджест на уровне model-запроса (`request.override`);
персистентная история, checkpoint-ledger и трасса остаются полными. Конфиг —
у потребителя env-таблицей (`*_AGENT_COMPACT_KEEP_ROUNDS` / `..._PREVIEW`),
факт свёртки — в трассу через `on_fold`.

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
