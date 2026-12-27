"""HTTP clients for the three agent public APIs; retry/backoff and honest errors.

Runner использует только публичные контракты: parser ``/v1/parse``/``/v1/research``,
normalization ``/v1/normalize``/``/v1/research``, taxonomy ``/v1/map``/``/v1/research``
и ``/v1/feedback?status=open``. Никаких импортов агентов.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any, Protocol, cast

import httpx


class Retrier(Protocol):
    """Backoff policy seam; the default is exponential with jitter."""

    async def wait(self, attempt: int) -> None: ...


class ExponentialBackoff:
    """429/таймауты провайдера — backoff, не дожим (GOAL)."""

    def __init__(self, base_seconds: float, max_seconds: float):
        self.base_seconds = base_seconds
        self.max_seconds = max_seconds

    async def wait(self, attempt: int) -> None:
        delay = min(self.max_seconds, self.base_seconds * (2 ** max(attempt - 1, 0)))
        await asyncio.sleep(delay * (0.5 + random.random() / 2))


class AgentClient:
    """One agent base URL with bearer auth, retries and typed result dicts."""

    def __init__(
        self,
        name: str,
        base_url: str,
        bearer_token: str | None,
        call_timeout: float,
        research_timeout: float,
        backoff: ExponentialBackoff,
        max_call_retries: int,
    ):
        self.name = name
        headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
        self._client = httpx.AsyncClient(base_url=base_url, headers=headers, timeout=call_timeout)
        self._research_timeout = research_timeout
        self._backoff = backoff
        self._max_call_retries = max_call_retries

    async def aclose(self) -> None:
        await self._client.aclose()

    async def post(self, path: str, payload: dict[str, Any], *, research: bool = False) -> dict[str, Any]:
        timeout = self._research_timeout if research else self._client.timeout
        last_error: Exception | None = None
        for attempt in range(1, self._max_call_retries + 2):
            try:
                response = await self._client.post(path, json=payload, timeout=timeout)
                if response.status_code == 429:
                    last_error = RuntimeError(f"{self.name}{path}: provider rate limited (429)")
                elif response.status_code >= 500:
                    last_error = RuntimeError(f"{self.name}{path}: http {response.status_code}")
                elif response.status_code >= 400:
                    return {
                        "ok": False,
                        "error": "http_client_error",
                        "status_code": response.status_code,
                        "detail": _safe_json(response),
                    }
                else:
                    return _safe_json(response)
            except httpx.TimeoutException as error:
                last_error = error
            except httpx.HTTPError as error:
                last_error = error
            if attempt <= self._max_call_retries:
                await self._backoff.wait(attempt)
        return {"ok": False, "error": "runner_call_failed", "detail": repr(last_error)}

    async def open_feedback(self) -> list[dict[str, Any]]:
        response = await self._client.get("/v1/feedback", params={"status": "open"})
        if response.status_code >= 400:
            return [{"error": "feedback_list_failed", "status_code": response.status_code}]
        payload = _safe_json(response)
        raw_items: Any = payload.get("items", payload.get("feedback", []))
        if not isinstance(raw_items, list):
            return []
        typed_items = cast(list[Any], raw_items)
        return [cast(dict[str, Any], item) for item in typed_items if isinstance(item, dict)]


def _safe_json(response: httpx.Response) -> dict[str, Any]:
    try:
        value: Any = response.json()
    except ValueError:
        return {"ok": False, "error": "non_json_response", "text": response.text[:2000]}
    if isinstance(value, dict):
        return cast(dict[str, Any], value)
    return {"ok": True, "items": value}
