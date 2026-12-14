"""Сборка chat-модели (переехало из parser_agent.agent.model без изменений поведения).

Ядро не читает конфигурацию: значения приходят параметрами, env-ключи и
`.env` — дело каждого агента (обвязка `make_model()` живёт у потребителя).
"""

import httpx2
from langchain_deepseek import ChatDeepSeek
from pydantic import SecretStr


def make_chat_model(*, model: str, base_url: str, api_key: str | None, timeout_seconds: float) -> ChatDeepSeek:
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    return ChatDeepSeek(
        model=model,
        base_url=base_url,
        api_key=SecretStr(api_key) if api_key else None,
        temperature=0,
        timeout=httpx2.Timeout(timeout_seconds),
        max_retries=5,
        streaming=True,
    )
