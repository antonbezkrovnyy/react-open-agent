import os

from dotenv import load_dotenv
import httpx2
from langchain_deepseek import ChatDeepSeek


def make_model() -> ChatDeepSeek:
    load_dotenv()
    timeout = float(os.getenv("PARSER_AI_TIMEOUT_SECONDS", "120"))
    if timeout <= 0:
        raise ValueError("PARSER_AI_TIMEOUT_SECONDS must be positive")
    return ChatDeepSeek(
        model=os.getenv("PARSER_AI_MODEL", "gpt-jet"),
        base_url=os.getenv("PARSER_AI_BASE_URL", "https://api.neuraldeep.ru/v1"),
        api_key=os.getenv("PARSER_AI_API_KEY"),
        temperature=0,
        timeout=httpx2.Timeout(timeout),
        max_retries=5,
        streaming=True,
    )
