"""Taxonomy-specific environment wrapper around the existing agent_core LLM factory."""

import os

from dotenv import load_dotenv
from langchain_deepseek import ChatDeepSeek

from agent_core.llm import make_chat_model


def make_model() -> ChatDeepSeek:
    load_dotenv()
    timeout = float(os.getenv("PARSER_AI_TIMEOUT_SECONDS", "120"))
    return make_chat_model(
        model=os.getenv("PARSER_AI_MODEL", "deepseek-chat"),
        base_url=os.getenv("PARSER_AI_BASE_URL", "https://api.deepseek.com"),
        api_key=os.getenv("PARSER_AI_API_KEY"),
        timeout_seconds=timeout,
    )
