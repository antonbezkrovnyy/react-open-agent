from dotenv import load_dotenv
import httpx2
from langchain_deepseek import ChatDeepSeek

from parser_registry.config import Settings


def make_model() -> ChatDeepSeek:
    load_dotenv()
    settings = Settings()
    timeout = settings.ai_timeout_seconds
    if timeout <= 0:
        raise ValueError("PARSER_AI_TIMEOUT_SECONDS must be positive")
    return ChatDeepSeek(
        model=settings.ai_model,
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key,
        temperature=0,
        timeout=httpx2.Timeout(timeout),
        max_retries=5,
        streaming=True,
    )
