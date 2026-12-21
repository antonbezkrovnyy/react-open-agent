"""SearXNG-сервис парсера: конфигурация + HTTP-клиент поверх механизма `agent_core.websearch`.

Гарды обезличивания (известные RAW/IPv4/IPv6/≤300/без переводов строк) — общее
ядро. Они conservative, не доказывают полное обезличивание произвольной строки.
Здесь ENV-разрешение (`SEARXNG_*`) и точечная инъекция `httpx` (тесты-пины
патчат `registry_web.httpx`/`registry_web.config_value`).
"""

import httpx

from agent_core.websearch import searxng_search as _searxng_search
from parser_agent.config import Settings


config_value = Settings.config_value


def searxng_search(query: str, limit: int = 5) -> dict:
    return _searxng_search(query, limit, config_value=config_value, http=httpx)
