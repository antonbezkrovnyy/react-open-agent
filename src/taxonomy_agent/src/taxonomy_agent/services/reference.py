"""Read-only loading of the complete bundled MP SIEM reference."""

from functools import lru_cache
from importlib.resources import files

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot


@lru_cache(maxsize=1)
def _reference_content() -> str:
    return files("taxonomy_agent.reference").joinpath("mp_siem_8.0.json").read_text(encoding="utf-8")


def load_taxonomy() -> TaxonomySnapshot:
    """Return a fresh identified 666-entity seed; mappings are intentionally empty."""
    return TaxonomySnapshot.model_validate_json(_reference_content()).identified()
