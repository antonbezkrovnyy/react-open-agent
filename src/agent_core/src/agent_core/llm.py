"""Сборка chat-модели (переехало из parser_agent.agent.model без изменений поведения).

Ядро не читает конфигурацию: значения приходят параметрами, env-ключи и
`.env` — дело каждого агента (обвязка `make_model()` живёт у потребителя).
"""

import httpx2
from langchain_deepseek import ChatDeepSeek
from pydantic import SecretStr


DEFAULT_MODEL = "qwen4-unlim-xl"
DEFAULT_BASE_URL = "https://api.neuraldeep.ru/v1"
MODEL_CONTEXT_TOKENS = 138_000
DEFAULT_MAX_OUTPUT_TOKENS = 16_384


def make_chat_model(
    *,
    model: str,
    base_url: str,
    api_key: str | None,
    timeout_seconds: float,
    temperature: float = 0,
    max_retries: int = 5,
    streaming: bool = True,
    max_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
) -> ChatDeepSeek:
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if max_tokens > MODEL_CONTEXT_TOKENS:
        raise ValueError("max_tokens exceeds model context")
    return ChatDeepSeek(
        model=model,
        base_url=base_url,
        api_key=SecretStr(api_key) if api_key else None,
        temperature=temperature,
        timeout=httpx2.Timeout(timeout_seconds),
        max_retries=max_retries,
        streaming=streaming,
        max_tokens=max_tokens,
    )
