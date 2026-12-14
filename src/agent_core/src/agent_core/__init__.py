"""Общее ядро механизмов агентэкосистемы (DESIGN_agent-parity, «Что общее»).

Только то, что уже обкатано у обоих агентов и не несёт агентской семантики:
JSONL-трасса, хэш/экранирование промпта и снятие JSON-фенса, движки
репозиторных проверок, compaction, метрики LLM-вызовов, сборка chat-модели,
SearXNG-гарды и механизм эмбеддингов (конфиг и сетевые клиенты — у агентов).
Смысловое ядро (loop/limits/cases/проверки гейта) сюда НЕ переезжает.
"""

from .compaction import compaction_middleware, fold_tool_messages
from .prompting import escape_log_markers, prompt_hash
from .trajectory import TrajectoryRecorder

__all__ = [
    "TrajectoryRecorder",
    "compaction_middleware",
    "escape_log_markers",
    "fold_tool_messages",
    "prompt_hash",
]
