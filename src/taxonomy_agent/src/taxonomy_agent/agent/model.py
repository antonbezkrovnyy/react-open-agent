"""Shared Qwen model configuration through the typed parser/agent settings."""

from langchain_deepseek import ChatDeepSeek

from agent_core.llm import make_chat_model
from parser_agent.config import Settings


def make_model() -> ChatDeepSeek:
    settings = Settings.from_env(require_database=False)
    return make_chat_model(
        model=settings.ai_model,
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key,
        timeout_seconds=settings.ai_timeout_seconds,
        temperature=settings.ai_temperature,
        max_retries=settings.ai_max_retries,
        streaming=settings.ai_streaming,
    )
