"""HTTP-only source for the latest validated XP formulas owned by Taxonomy."""

from collections.abc import Sequence
from typing import Protocol

import httpx

from logicore_export.domain import XpFormula
from logicore_export.errors import FormulaSourceError, FormulaSourceModeError


class FormulaSource(Protocol):
    """Read-side source contract consumed by the HTTP export entrypoint."""

    def latest_formulas(self) -> Sequence[XpFormula]:
        """Return one latest formula for each available parser identity."""
        ...

    def check_readiness(self) -> None:
        """Verify that the owning runtime is healthy and supports full MP export."""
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

    def check_readiness(self) -> None:
        """Use the lightweight owning readiness contract without downloading formula payloads."""
        headers = {"Authorization": f"Bearer {self._bearer_token}"} if self._bearer_token else None
        try:
            with httpx.Client(
                headers=headers,
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.get(f"{self._base_url}/health/ready")
                response.raise_for_status()
                payload = response.json()
            if not isinstance(payload, dict) or payload.get("ok") is not True:
                raise ValueError("source readiness is not successful")
            if payload.get("mode") != "mp" or payload.get("target_mode") != "mp":
                raise FormulaSourceModeError("SourceMode")
        except FormulaSourceModeError:
            raise
        except (httpx.HTTPError, TypeError, ValueError) as error:
            raise FormulaSourceError(type(error).__name__) from error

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
