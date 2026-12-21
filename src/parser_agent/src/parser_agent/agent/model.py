"""Сборка модели: конфигурационная обвязка парсера + механизм из `agent_core.llm` (seam closed).

Env-ключи и `.env` — дело агента; конструирование ChatDeepSeek (temperature,
retries, streaming, SecretStr) — общее ядро.
"""

from langchain_deepseek import ChatDeepSeek

from agent_core.llm import make_chat_model
from parser_agent.config import Settings


def make_model() -> ChatDeepSeek:
    settings = Settings.from_env(require_database=False)
    timeout = settings.ai_timeout_seconds
    return make_chat_model(
        model=settings.ai_model,
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key,
        timeout_seconds=timeout,
        temperature=settings.ai_temperature,
        max_retries=settings.ai_max_retries,
        streaming=settings.ai_streaming,
    )
