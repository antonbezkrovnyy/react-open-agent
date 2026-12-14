"""Метрики LLM-вызовов: механизм переехал в `agent_core.metrics` (2026-12, seam closed).

Модуль сохранён как ре-экспорт: внутренние импорты парсера и тесты-пины
импортируют эти имена отсюда.
"""

from agent_core.metrics import make_model_metrics, record_model_metrics

__all__ = ["make_model_metrics", "record_model_metrics"]
