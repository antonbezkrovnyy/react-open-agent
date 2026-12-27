"""MP-only Taxonomy tools: official SDK proof and reference search.

Factory (`mode=factory`) build never imports this module; the tools carry no
Factory Core state and only reach the official MP SDK surface.
"""

import hashlib
import json

from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk, get_reference_search

from taxonomy_agent.services.semantic import embedding_client, model_name

from .tools import _with_recovery, registry_tool


@registry_tool()
def search_mp_siem_reference(query: str, limit: int = 8, snippet_chars: int = 500) -> dict:
    """Searches official MP docs: exact AND terms first, then a ranked OR fallback."""
    return get_reference_search(
        embedding_client=embedding_client(),
        embedding_model=model_name(),
    ).search(query, limit=limit, snippet_chars=snippet_chars)


@registry_tool()
def get_mp_siem_reference_page(page: str, offset: int = 0, limit_chars: int = 6000) -> dict:
    """Reads one official reference page with exact offsets and pagination metadata."""
    return get_reference_search().get_page(page, offset=offset, limit_chars=limit_chars)


def mp_validation_tool(failed_validations: set[str]):
    """Validation tool bounded by the build-local set of already failed formula proofs."""

    @registry_tool()
    def validate_mp_formula(formula: str, evidence: list[MpEvidenceCase]) -> dict:
        """Builds/replays XP; on failure use exact rcc diagnostics, never blind formula bisection."""
        signature = hashlib.sha256(json.dumps({
            "formula": formula,
            "evidence": [case.model_dump(mode="json") for case in evidence],
        }, sort_keys=True).encode("utf-8")).hexdigest()
        if signature in failed_validations:
            return _with_recovery("taxonomy_mp_repeated_validation", stop_required=True)
        report = get_mp_siem_sdk().validate(formula, evidence, config_from_env())
        if not report.ok:
            failed_validations.add(signature)
        return report.model_dump(mode="json")

    return validate_mp_formula
