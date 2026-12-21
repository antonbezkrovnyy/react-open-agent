"""Read-only loading of bundled MP SIEM taxonomy references."""

from functools import lru_cache
from importlib.resources import files

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot


DEFAULT_TAXONOMY = "mp_siem_8.0"
SUPPORTED_TAXONOMIES = (DEFAULT_TAXONOMY, "mp_siem_28.0")


@lru_cache(maxsize=2)
def _reference_content(taxonomy: str) -> str:
    if taxonomy not in SUPPORTED_TAXONOMIES:
        raise ValueError(f"taxonomy_reference_scope_mismatch:expected={SUPPORTED_TAXONOMIES}:actual={taxonomy}")
    return files("taxonomy_agent.reference").joinpath(f"{taxonomy}.json").read_text(encoding="utf-8")


def load_taxonomy(taxonomy: str = DEFAULT_TAXONOMY) -> TaxonomySnapshot:
    """Return a fresh identified seed for the requested bundled taxonomy version."""
    snapshot = TaxonomySnapshot.model_validate_json(_reference_content(taxonomy))
    if snapshot.taxonomy != taxonomy:
        raise ValueError(f"Bundled taxonomy identifier mismatch: {snapshot.taxonomy} != {taxonomy}")
    return snapshot.identified()


def require_taxonomy_scope(snapshot: TaxonomySnapshot, taxonomy: str) -> TaxonomySnapshot:
    """Reject accidental cross-reference use without altering either taxonomy release."""
    if snapshot.taxonomy != taxonomy:
        raise ValueError(
            f"taxonomy_reference_scope_mismatch:expected={taxonomy}:actual={snapshot.taxonomy}",
        )
    return snapshot
