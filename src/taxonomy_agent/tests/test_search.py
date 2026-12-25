from types import SimpleNamespace

import pytest

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.search import TaxonomySearchService


pytestmark = pytest.mark.reference_mp_siem_8_0


class FakeEmbeddings:
    def __init__(self, *, fail: bool = False):
        self.embeddings = self
        self.fail = fail
        self.query_calls = 0
        self.batch_calls = 0

    @staticmethod
    def vector(text: str) -> list[float]:
        if text == "peer endpoint" or '"id":"field:src.port"' in text:
            return [1.0, 0.0]
        return [0.0, 1.0]

    def create(self, model, input):
        if self.fail:
            raise RuntimeError("provider unavailable")
        texts = input if isinstance(input, list) else [input]
        if isinstance(input, list):
            self.batch_calls += 1
        else:
            self.query_calls += 1
        return SimpleNamespace(data=[SimpleNamespace(embedding=self.vector(text)) for text in texts])


class IncompleteBatchEmbeddings(FakeEmbeddings):
    def create(self, model, input):
        response = super().create(model, input)
        if isinstance(input, list):
            response.data.pop()
        return response


class MalformedQueryEmbeddings(FakeEmbeddings):
    def __init__(self, vector: list[float]):
        super().__init__()
        self.vector_override = vector

    def create(self, model, input):
        if not isinstance(input, list):
            self.query_calls += 1
            return SimpleNamespace(data=[SimpleNamespace(embedding=self.vector_override)])
        return super().create(model, input)


def test_full_index_and_ordinary_search_cover_fields_values_categories(taxonomy: TaxonomySnapshot):
    service = TaxonomySearchService(taxonomy, semantic_mode="lexical")
    listed = service.search_taxonomy("", limit=1000, detail="full")
    assert listed["ok"] is True
    assert listed["mode"] == "list"
    assert listed["indexed"] == 666
    assert len(listed["items"]) == 666
    assert all({"text", "content_hash", "metadata"} <= item.keys() for item in listed["items"])
    assert all(item["description_en"] and item["aliases"] for item in listed["items"])
    assert all(item["description_en"] in item["text"] for item in listed["items"])
    assert all(all(alias in item["text"] for alias in item["aliases"]) for item in listed["items"])
    summary = service.search_taxonomy("", limit=1000)
    assert summary["indexed"] == 666
    assert len(summary["items"]) == 666
    assert all(set(item) == {
        "id", "kind", "name", "description", "description_en", "aliases", "metadata", "score", "exact_score", "semantic_score",
    } for item in summary["items"])
    src_port = service.search_taxonomy("src.port", kind="field", mode="exact", detail="full")
    assert src_port["provider_mode"] == "lexical"
    assert src_port["items"][0]["id"] == "field:src.port"
    assert src_port["items"][0]["metadata"]["required"] is False
    src_port_summary = service.search_taxonomy("src.port", kind="field", mode="exact")
    assert src_port_summary["items"] == [{
        key: item[key]
        for key in (
            "id", "kind", "name", "description", "description_en", "aliases", "metadata", "score", "exact_score", "semantic_score",
        )
    } for item in src_port["items"]]
    msgid = service.search_taxonomy("msgid", kind="field", mode="exact")
    assert msgid["items"][0]["id"] == "field:msgid"
    description = service.search_taxonomy("Порт источника", kind="field", mode="exact")
    assert description["items"][0]["id"] == "field:src.port"
    english = service.search_taxonomy("source network port", kind="field", mode="exact")
    assert english["items"][0]["id"] == "field:src.port"
    assert english["items"][0]["description_en"] == "Source network port"
    assert "source port" in english["items"][0]["aliases"]
    timestamp = service.search_taxonomy("event timestamp in UTC", kind="field", mode="exact")
    assert timestamp["items"][0]["id"] == "field:time"
    deny = service.search_taxonomy("deny", kind="value", mode="exact", limit=20, detail="full")
    assert any(item["metadata"] == {"field": "action", "value": "deny"} for item in deny["items"])
    category = service.search_taxonomy("Firewall Rules Usage", kind="category", mode="exact", detail="full")
    assert category["items"][0]["metadata"] == {
        "generic": "Accounting",
        "high": "Network Accounting",
        "low": "Firewall Rules Usage",
    }


def test_optional_datafields_numfields_getters_and_hierarchy_filters(taxonomy: TaxonomySnapshot):
    service = TaxonomySearchService(taxonomy, semantic_mode="lexical")
    for name in ("datafield1", "datafield10", "numfield1", "numfield5"):
        field = service.get_taxonomy_field(name)
        assert field is not None
        assert field.required is False
        assert field.automatic is False
        assert service.search_taxonomy(name, mode="exact")["items"][0]["id"] == f"field:{name}"
    assert service.get_taxonomy_field("does.not.exist") is None
    assert len(service.get_taxonomy_values()) == 232
    actions = service.get_taxonomy_values("action")
    assert actions and all(item.field == "action" for item in actions)
    assert "deny" in {item.value for item in actions}
    assert len(service.get_taxonomy_categories()) == 222
    accounting = service.get_taxonomy_categories(generic="Accounting")
    assert accounting and all(item.generic == "Accounting" for item in accounting)
    network = service.get_taxonomy_categories(generic="Accounting", high="Network Accounting")
    assert {item.low for item in network} == {
        "Address Translation",
        "Connections & Sessions",
        "Firewall Rules Usage",
        "Traffic",
    }
    firewall = service.get_taxonomy_categories(generic="Accounting", high="Network Accounting", low="Firewall Rules Usage")
    assert len(firewall) == 1
    compact = service.get_mapping_guidelines()
    assert compact["required_fields"] == [field.name for field in taxonomy.fields if field.required]
    assert len(compact["stages"]) == 10
    assert set(compact["rules"]) == {
        "automatic", "action_status", "importance", "categories", "actors", "dedicated_targets", "identity",
        "utc", "coverage", "lineage", "fallback", "semantic_review",
    }
    assert "deny of a connection has status=success" in compact["rules"]["action_status"]
    assert "warning=medium" in compact["rules"]["importance"]
    assert "tcp_flag" in compact["rules"]["dedicated_targets"]
    assert "datafield1..10" in compact["rules"]["fallback"]
    assert "numfield1..5" in compact["rules"]["fallback"]
    guidelines = service.get_mapping_guidelines(detail="full")
    assert "Шаг 1. Заполнить обязательный каркас" in guidelines
    assert "Шаг 10. Проверить итоговое событие" in guidelines


def test_semantic_search_uses_agent_core_and_reuses_in_memory_vectors(taxonomy: TaxonomySnapshot):
    client = FakeEmbeddings()
    service = TaxonomySearchService(
        taxonomy,
        embedding_client=client,
        embedding_model="fake-embeddings",
        semantic_mode="auto",
    )
    found = service.search_taxonomy("peer endpoint", kind="field", mode="semantic")
    assert found["provider_mode"] == "semantic"
    assert found["items"][0]["id"] == "field:src.port"
    assert client.query_calls == 1
    assert client.batch_calls == 11  # ceil(666 / 64), including values and categories
    repeated = service.search_taxonomy("peer endpoint", kind="field", mode="semantic")
    assert repeated["items"][0]["id"] == "field:src.port"
    assert client.query_calls == 2
    assert client.batch_calls == 11
    hybrid = service.search_taxonomy("src.port", kind="field", mode="hybrid", limit=1000)
    assert hybrid["provider_mode"] == "semantic"
    src_port = next(item for item in hybrid["items"] if item["id"] == "field:src.port")
    assert src_port["exact_score"] == 1.0
    assert client.batch_calls == 11


def test_semantic_and_hybrid_fallbacks_are_honest_and_do_not_disable_configuration(taxonomy: TaxonomySnapshot):
    failing = FakeEmbeddings(fail=True)
    service = TaxonomySearchService(
        taxonomy,
        embedding_client=failing,
        embedding_model="fake-embeddings",
        semantic_mode="auto",
    )
    semantic = service.search_taxonomy("src.port", kind="field", mode="semantic")
    assert semantic["provider_mode"] == "lexical_fallback:RuntimeError"
    assert semantic["items"][0]["id"] == "field:src.port"
    hybrid = service.search_taxonomy("src.port", kind="field", mode="hybrid")
    assert hybrid["provider_mode"] == "lexical_fallback:RuntimeError"
    assert hybrid["items"][0]["id"] == "field:src.port"
    exact_calls = failing.query_calls
    exact = service.search_taxonomy("src.port", mode="exact")
    assert exact["provider_mode"] == "lexical"
    assert failing.query_calls == exact_calls

    configured_but_isolated = FakeEmbeddings()
    lexical = TaxonomySearchService(
        taxonomy,
        embedding_client=configured_but_isolated,
        embedding_model="fake-embeddings",
        semantic_mode="lexical",
    )
    assert lexical.search_taxonomy("src.port", mode="semantic")["provider_mode"] == "lexical"
    assert configured_but_isolated.query_calls == 0
    unavailable = TaxonomySearchService(taxonomy, semantic_mode="semantic")
    fallback = unavailable.search_taxonomy("src.port", mode="semantic")
    assert fallback["provider_mode"] == "lexical_fallback:embedding_client_unavailable"
    automatic = TaxonomySearchService(taxonomy, semantic_mode="auto")
    assert automatic.search_taxonomy("src.port", mode="hybrid")["provider_mode"] == "lexical"


def test_embedding_provider_codes_reach_behavioral_search_diagnostics(taxonomy: TaxonomySnapshot):
    incomplete = TaxonomySearchService(
        taxonomy,
        embedding_client=IncompleteBatchEmbeddings(),
        embedding_model="fake-embeddings",
        semantic_mode="auto",
    )
    assert incomplete.search_taxonomy("src.port", mode="semantic")["provider_mode"] == (
        "lexical_fallback:embedding_provider_batch_size_mismatch"
    )

    mismatched = TaxonomySearchService(
        taxonomy,
        embedding_client=FakeEmbeddings(),
        embedding_model="fake-embeddings",
        semantic_mode="auto",
        preloaded_vectors={"field:src.port": [1.0]},
    )
    assert mismatched.search_taxonomy("src.port", mode="semantic")["provider_mode"] == (
        "lexical_fallback:embedding_provider_dimension_mismatch"
    )

    for vector, code in [
        ([], "embedding_provider_invalid_vector"),
        ([0.0, 0.0], "embedding_provider_returned_zero_vector"),
    ]:
        malformed = TaxonomySearchService(
            taxonomy,
            embedding_client=MalformedQueryEmbeddings(vector),
            embedding_model="fake-embeddings",
            semantic_mode="auto",
        )
        assert malformed.search_taxonomy("src.port", mode="semantic")["provider_mode"] == f"lexical_fallback:{code}"


def test_search_argument_errors_are_catalogued(taxonomy: TaxonomySnapshot):
    service = TaxonomySearchService(taxonomy, semantic_mode="lexical")
    assert service.search_taxonomy("x", kind="unknown")["error"] == "invalid_taxonomy_kind:unknown"
    assert service.search_taxonomy("x", mode="other")["error"] == "invalid_search_mode"
    assert service.search_taxonomy("x", limit=0)["error"] == "invalid_search_limit:0"
