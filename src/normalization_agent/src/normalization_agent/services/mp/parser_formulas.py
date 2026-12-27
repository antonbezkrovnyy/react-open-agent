"""Read exact Parser-owned MP formula revisions through the Parser HTTP contract."""

import hashlib

import httpx

from normalization_agent.config import Settings


def get_parser_formula(parser_id: str, formula_sha256: str) -> dict:
    """Fetch and authenticate one exact formula revision without trusting caller-provided formula bytes."""
    settings = Settings.from_env()
    try:
        with httpx.Client(
            timeout=30,
            headers={"Authorization": f"Bearer {settings.bearer_token}"} if settings.bearer_token else {},
        ) as client:
            response = client.get(
                f"{settings.parser_url.rstrip('/')}/v1/formulas/{formula_sha256}",
                params={"parser_id": parser_id},
            )
            payload = response.json()
    except (httpx.HTTPError, ValueError) as error:
        return {
            "ok": False,
            "error": "mp_parser_formula_unavailable",
            "exception_type": type(error).__name__,
        }
    if response.status_code == 404:
        return {
            "ok": False,
            "error": "mp_parser_formula_not_found",
            "parser_id": parser_id,
            "formula_sha256": formula_sha256,
        }
    if response.is_error or not payload.get("ok"):
        return {
            "ok": False,
            "error": "mp_parser_formula_unavailable",
            "status_code": response.status_code,
        }
    formula = payload.get("formula")
    if (
        payload.get("parser_id") != parser_id
        or payload.get("formula_sha256") != formula_sha256
        or not isinstance(formula, str)
        or not formula.strip()
        or hashlib.sha256(formula.encode("utf-8")).hexdigest() != formula_sha256
    ):
        return {
            "ok": False,
            "error": "mp_parser_formula_mismatch",
            "parser_id": parser_id,
            "formula_sha256": formula_sha256,
        }
    return payload
