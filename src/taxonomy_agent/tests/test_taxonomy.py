from collections import Counter

import pytest
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.taxonomy import build_taxonomy_documents
from taxonomy_agent.reference import load_taxonomy


EXPECTED_HASH = "9a8374ca9d1fc7e9c254047462ccd39a72d8432a3ba38006d8577541ba04ff22"


def test_complete_seed_counts_hash_and_required_fields(taxonomy: TaxonomySnapshot):
    assert len(taxonomy.fields) == 212
    assert len(taxonomy.values) == 232
    assert len(taxonomy.categories) == 222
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


def test_snapshot_hash_is_deterministic_and_collection_order_independent(taxonomy: TaxonomySnapshot):
    reordered = TaxonomySnapshot(
        version=99,
        taxonomy=taxonomy.taxonomy,
        fields=list(reversed(taxonomy.fields)),
        values=list(reversed(taxonomy.values)),
        categories=list(reversed(taxonomy.categories)),
        content_hash=taxonomy.content_hash,
    )
    assert reordered.compute_content_hash() == EXPECTED_HASH
    assert reordered.identified().content_hash == EXPECTED_HASH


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
    src_port = next(document for document in documents if document.id == "field:src.port")
    assert src_port.metadata == {
        "name": "src.port",
        "field_type": "Number",
        "required": False,
        "automatic": False,
    }
