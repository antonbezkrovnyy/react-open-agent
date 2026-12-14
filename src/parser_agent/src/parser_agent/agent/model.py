"""Сборка модели: конфигурационная обвязка парсера + механизм из `agent_core.llm` (seam closed).

Env-ключи и `.env` — дело агента; конструирование ChatDeepSeek (temperature,
retries, streaming, SecretStr) — общее ядро.
"""

from dotenv import load_dotenv
from langchain_deepseek import ChatDeepSeek

from agent_core.llm import make_chat_model
from parser_agent.config import Settings


def make_model() -> ChatDeepSeek:
    load_dotenv()
    settings = Settings()
    timeout = settings.ai_timeout_seconds
    if timeout <= 0:
        raise ValueError("PARSER_AI_TIMEOUT_SECONDS must be positive")
    return make_chat_model(
        model=settings.ai_model,
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key,
        timeout_seconds=timeout,
    )
