"""HTTP-only source for the latest validated XP formulas owned by Taxonomy."""

from collections.abc import Sequence
from typing import Protocol

import httpx

from logicore_export.domain import XpFormula
from logicore_export.errors import FormulaSourceError


class FormulaSource(Protocol):
    """Read-side source contract consumed by the HTTP export entrypoint."""

    def latest_formulas(self) -> Sequence[XpFormula]:
        """Return one latest formula for each available parser identity."""
        ...


class TaxonomyFormulaSource:
    """Retrieve complete latest formulas without importing Taxonomy code or schema."""

    def __init__(
        self,
        base_url: str,
        *,
        bearer_token: str | None = None,
        timeout_seconds: float = 30,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._bearer_token = bearer_token
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    def latest_formulas(self) -> list[XpFormula]:
        headers = {"Authorization": f"Bearer {self._bearer_token}"} if self._bearer_token else None
        try:
            with httpx.Client(
                headers=headers,
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.get(f"{self._base_url}/v1/mp-artifacts/latest-formulas")
                response.raise_for_status()
                payload = response.json()
            if not isinstance(payload, dict) or payload.get("ok") is not True:
                raise ValueError("source response is not a successful envelope")
            items = payload.get("items")
            if not isinstance(items, list):
                raise ValueError("source response items are not a list")
            return [XpFormula.model_validate(item) for item in items]
        except (httpx.HTTPError, TypeError, ValueError) as error:
            raise FormulaSourceError(type(error).__name__) from error
