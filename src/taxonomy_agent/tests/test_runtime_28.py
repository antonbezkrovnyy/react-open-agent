"""Explicit MP SIEM 28.0 runtime selection with unchanged legacy default."""

import pytest

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.runtime import RuntimeMpTaxonomy
from test_runtime import real_normalization_service
from conftest import PARSER_ID, expected_cisco_event


def candidate_28(candidate: TaxonomySnapshot) -> TaxonomySnapshot:
    return candidate.model_copy(update={
        "taxonomy": "mp_siem_28.0",
        "mappings": [candidate.mappings[0].model_copy(update={"taxonomy": "mp_siem_28.0"})],
        "content_hash": "",
    }).identified()


def test_selected_28_runtime_searches_publishes_and_maps_full_reference(
    replay_data,
    field_metadata,
    candidate,
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{tmp_path / 'runtime28.db'}")
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_28.0", semantic_mode="lexical")

    seed = service.load_active()
    assert seed.taxonomy == "mp_siem_28.0"
    assert seed.version == 0
    assert len(seed.fields) == 301
    assert len(seed.values) == 311
    assert len(seed.categories) == 311
    assert service.document_count == 923
    found = service.search_ordinary("datafield20", kind="field", limit=1000)
    assert any(item["id"] == "field:datafield20" for item in found["items"])
    assert len(service.search_taxonomy("", limit=1000)["items"]) == 923
    inspection = service.inspect_normalization(PARSER_ID, replay_data["raw"])
    assert inspection["ok"] is True
    assert inspection["taxonomy"] == "mp_siem_28.0"
    assert inspection["negative_evidence"] == ["not a cisco event"]

    saved = service.save_draft(candidate_28(candidate), normalization_release=1)
    published = service.publish_draft(saved["draft_id"])
    assert published["ok"] is True, published
    result = service.map_raw(PARSER_ID, replay_data["raw"])
    assert result.ok is True, result.errors
    assert result.event == expected_cisco_event()
    assert service.load_active().taxonomy == "mp_siem_28.0"

    legacy = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    with pytest.raises(ValueError, match="taxonomy_reference_scope_mismatch"):
        legacy.load_active()


def test_explicit_legacy_reference_and_required_mp_selection(tmp_path, monkeypatch, normalization_service):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{tmp_path / 'legacy-default.db'}")
    with pytest.raises(TypeError):
        RuntimeMpTaxonomy(normalization_service, semantic_mode="lexical")
    service = RuntimeMpTaxonomy(normalization_service, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    assert service.taxonomy == "mp_siem_8.0"
    assert service.document_count == 666
    assert service.load_active().taxonomy == "mp_siem_8.0"
    with pytest.raises(ValueError, match="taxonomy_reference_scope_mismatch"):
        RuntimeMpTaxonomy(normalization_service, taxonomy="mp_siem_27.0")
