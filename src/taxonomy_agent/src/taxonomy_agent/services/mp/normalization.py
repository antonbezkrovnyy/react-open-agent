"""Compose the MP Normalization runtime from exact Parser evidence for Taxonomy requests."""

import httpx

from normalization_agent.services.mp.snapshot import build_mp_parser_snapshot
from normalization_agent.services.runtime import runtime_class_for_mode

from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy


class MpNormalizationError(Exception):
    """Carry a sanitized upstream contract failure to the HTTP boundary."""

    def __init__(self, payload: dict):
        super().__init__(payload.get("error", "taxonomy_observation_failed"))
        self.payload = payload


def build_mp_taxonomy_service(
    *,
    parser_url: str,
    parser_id: str,
    raw: str,
    formula_sha256: str,
    taxonomy: str,
    client: httpx.Client,
    current_observation: dict | None = None,
) -> tuple[RuntimeMpTaxonomy | None, dict | None]:
    """Build the sole MP runtime used by map/research, preserving active Normalization release metadata."""
    normalization = runtime_class_for_mode("mp")()
    snapshot, error = build_mp_parser_snapshot(
        parser_url=parser_url,
        parser_id=parser_id,
        raw=raw,
        formula_sha256=formula_sha256,
        normalization_snapshot=normalization.snapshot,
        client=client,
        current_observation=current_observation,
    )
    if error is not None:
        return None, {
            "ok": False,
            "error": "taxonomy_observation_failed",
            "errors": [error.get("error", "normalization_maintenance_failed")],
            "upstream": error,
        }
    assert snapshot is not None
    return RuntimeMpTaxonomy(runtime_class_for_mode("mp")(snapshot), taxonomy=taxonomy), None
