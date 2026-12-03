import os
import re
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values


IP_ADDRESS = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def config_value(name: str) -> str | None:
    return dotenv_values(".env").get(name) or os.getenv(name)


def valid_http_url(value: str) -> bool:
    parsed = urlsplit(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def searxng_search(query: str, limit: int = 5) -> dict:
    query = query.strip()
    if not query:
        return {"ok": False, "error": "empty_query"}
    if len(query) > 300 or "\n" in query or "\r" in query:
        return {"ok": False, "error": "unsafe_query", "message": "Передай только короткие обезличенные идентификаторы, не RAW."}
    if IP_ADDRESS.search(query):
        return {"ok": False, "error": "unsafe_query", "message": "IP-адреса и наблюдаемые значения не отправляются в web search."}
    if not 1 <= limit <= 10:
        return {"ok": False, "error": "invalid_limit", "message": "limit должен быть от 1 до 10."}
    base_url = (config_value("SEARXNG_BASE_URL") or "http://127.0.0.1:58080").rstrip("/")
    timeout = float(config_value("SEARXNG_TIMEOUT_SECONDS") or "15")
    headers = {}
    api_key = config_value("SEARXNG_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        response = httpx.get(
            f"{base_url}/search",
            params={"q": query, "format": "json", "language": "all", "safesearch": 0},
            headers=headers,
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as error:
        return {"ok": False, "error": "searxng_unavailable", "message": type(error).__name__}
    results = [{
        "title": item.get("title", ""),
        "url": item.get("url", ""),
        "snippet": item.get("content", ""),
        "engine": item.get("engine", ""),
        "score": item.get("score"),
    } for item in payload.get("results", []) if valid_http_url(item.get("url", ""))][:limit]
    return {"ok": True, "query": query, "count": len(results), "results": results}
