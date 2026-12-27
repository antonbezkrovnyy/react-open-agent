"""MP-only Normalization tools: official SDK proof, formula reuse and reference search.

Native (`target_mode=native`) build never imports this module; the tools carry
no Normalization Registry state and only reach Parser-owned XP contracts.
"""

from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk, get_reference_search

from normalization_agent.services.mp import cases as mp_cases
from normalization_agent.services.mp.parser_formulas import get_parser_formula
from normalization_agent.services.semantic import embedding_client, model_name

from .tools import _ensure_recovery, _with_recovery, registry_tool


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


@registry_tool()
def validate_mp_formula(formula: str, evidence: list[MpEvidenceCase]) -> dict:
    """Builds/replays XP; on failure use exact rcc diagnostics, never blind formula bisection."""
    report = get_mp_siem_sdk().validate(formula, evidence, config_from_env())
    return report.model_dump(mode="json")


@registry_tool()
def search_mp_formula_cases(parser_id: str = "", family: str = "", limit: int = 3) -> dict:
    """Find bounded same-profile submitted formula candidates before designing a new one."""
    return mp_cases.search_mp_cases(parser_id=parser_id, family=family, limit=limit)


@registry_tool()
def get_mp_formula_case(case_id: str, parser_id: str = "", family: str = "") -> dict:
    """Read one scoped formula candidate; every reuse still needs fresh official replay."""
    return mp_cases.get_mp_case(case_id, parser_id=parser_id, family=family)


def mp_parser_formula_tool(session):
    """Session-bound reader of the exact Parser-owned formula revision."""

    @registry_tool()
    def get_mp_parser_formula() -> dict:
        """Read the exact Parser-owned formula revision for Normalization-owned composition."""
        formula_sha256 = getattr(getattr(session, "target_parser", None), "formula_sha256", "")
        if not formula_sha256:
            return _with_recovery("mp_parser_formula_mismatch", parser_id=session.parser_id)
        return _ensure_recovery(get_parser_formula(session.parser_id, formula_sha256))

    return get_mp_parser_formula
