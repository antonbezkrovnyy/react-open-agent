from collections import Counter

import pytest
from taxonomy_agent.domain.models.mapping import MappingDefinition
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.taxonomy import build_taxonomy_documents
from taxonomy_agent.reference import load_taxonomy


pytestmark = pytest.mark.reference_mp_siem_8_0


EXPECTED_HASH = "8f182a08c7ef4d8e7acdbaba87be6fbbf177a8f35db9daaa278cf27292b8efef"


def test_complete_seed_counts_hash_and_required_fields(taxonomy: TaxonomySnapshot):
    assert len(taxonomy.fields) == 212
    assert len(taxonomy.values) == 232
    assert len(taxonomy.categories) == 222
    assert taxonomy.mappings == []
    assert len(build_taxonomy_documents(taxonomy)) == 666
    assert taxonomy.content_hash == EXPECTED_HASH
    assert taxonomy.compute_content_hash() == EXPECTED_HASH
    assert {field.name for field in taxonomy.fields if field.required} == {
        "time",
        "id",
        "event_src.vendor",
        "event_src.title",
        "event_src.category",
        "action",
        "object",
        "status",
        "importance",
    }
    assert load_taxonomy() == taxonomy
    assert load_taxonomy("mp_siem_8.0") == taxonomy


def test_snapshot_hash_is_deterministic_and_collection_order_independent(taxonomy: TaxonomySnapshot):
    reordered = TaxonomySnapshot(
        version=99,
        taxonomy=taxonomy.taxonomy,
        fields=list(reversed(taxonomy.fields)),
        values=list(reversed(taxonomy.values)),
        categories=list(reversed(taxonomy.categories)),
        mappings=list(reversed(taxonomy.mappings)),
        content_hash=taxonomy.content_hash,
    )
    assert reordered.compute_content_hash() == EXPECTED_HASH
    assert reordered.identified().content_hash == EXPECTED_HASH


def test_snapshot_hash_consumes_mappings_but_not_release_version(
    taxonomy: TaxonomySnapshot,
    definition: MappingDefinition,
):
    mapped = taxonomy.model_copy(update={"mappings": [definition], "content_hash": ""}).identified()
    assert mapped.content_hash != EXPECTED_HASH
    assert mapped.model_copy(update={"version": 99}).compute_content_hash() == mapped.content_hash
    reordered_fields = mapped.model_copy(update={"fields": list(reversed(mapped.fields))})
    assert reordered_fields.compute_content_hash() == mapped.content_hash


def test_snapshot_rejects_stale_content_hash(taxonomy: TaxonomySnapshot):
    with pytest.raises(ValueError, match="taxonomy_content_hash_mismatch"):
        TaxonomySnapshot(
            version=1,
            taxonomy=taxonomy.taxonomy,
            fields=taxonomy.fields,
            values=taxonomy.values,
            categories=taxonomy.categories,
            content_hash="0" * 64,
        )


def test_search_corpus_contains_every_registry_entity(taxonomy: TaxonomySnapshot):
    documents = build_taxonomy_documents(taxonomy)
    assert len(documents) == 666
    assert Counter(document.kind for document in documents) == {"field": 212, "value": 232, "category": 222}
    assert len({document.id for document in documents}) == 666
    assert [document.id for document in documents] == sorted(document.id for document in documents)
    assert all(document.description is not None and document.metadata and document.text for document in documents)
    assert all(document.description_en and document.aliases for document in documents)
    src_port = next(document for document in documents if document.id == "field:src.port")
    assert src_port.description_en == "Source network port"
    assert "source port" in src_port.aliases
    assert src_port.metadata == {
        "name": "src.port",
        "field_type": "Number",
        "required": False,
        "automatic": False,
    }
    status = next(document for document in documents if document.id == "field:status")
    importance = next(document for document in documents if document.id == "field:importance")
    category = next(document for document in documents if document.id == "field:category.generic")
    assert status.description_en == "Outcome of the described action, not the fate of its object"
    assert importance.description_en == "Security importance derived from event meaning and severity"
    assert category.description_en == "Top level of the event category hierarchy"
