"""Load the bundled read-only MP SIEM taxonomy snapshot."""

from importlib.resources import files

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot


def load_taxonomy() -> TaxonomySnapshot:
    """Validate and return the complete MP SIEM 8.0 reference snapshot."""
    content = files("taxonomy_agent.reference").joinpath("mp_siem_8.0.json").read_text(encoding="utf-8")
    return TaxonomySnapshot.model_validate_json(content)
