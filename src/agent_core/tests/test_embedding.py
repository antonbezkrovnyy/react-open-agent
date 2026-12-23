import pytest

from agent_core.embedding import DEFAULT_EMBEDDING_MODEL, encode, encode_many, lexical_score, normalize_vector


class FakeEmbeddings:
    def __init__(self, vectors):
        self.vectors = vectors
        self.seen = []

    class _Item:
        def __init__(self, embedding):
            self.embedding = embedding

    class _Client:
        def __init__(self, outer):
            self.outer = outer

        def create(self, model, input):
            self.outer.seen.append((model, input))
            texts = input if isinstance(input, list) else [input]
            return type("R", (), {"data": [FakeEmbeddings._Item(self.outer.vectors[i]) for i in range(len(texts))]})()

    @property
    def embeddings(self):
        return FakeEmbeddings._Client(self)


def test_encode_uses_given_model_and_normalizes():
    client = FakeEmbeddings([[3.0, 4.0]])
    assert encode(client, "text", "embed-model") == [0.6, 0.8]
    assert client.seen == [("embed-model", "text")]


def test_encode_many_empty_short_circuits_and_batch_encodes():
    client = FakeEmbeddings([[1.0, 0.0], [0.0, 2.0]])
    assert encode_many(client, [], "m") == []
    assert client.seen == []
    assert encode_many(client, ["a", "b"], "m") == [[1.0, 0.0], [0.0, 1.0]]


def test_qwen_embedding_accepts_exact_2560_dimensions():
    vector = [1.0, *([0.0] * 2559)]
    client = FakeEmbeddings([vector, vector])
    assert encode(client, "text", DEFAULT_EMBEDDING_MODEL) == [1.0, *([0.0] * 2559)]
    assert encode_many(client, ["a", "b"], DEFAULT_EMBEDDING_MODEL) == [vector, vector]


def test_qwen_embedding_rejects_dimension_mismatch_before_indexing():
    client = FakeEmbeddings([[1.0, 0.0]])
    with pytest.raises(ValueError, match="embedding_provider_dimension_mismatch"):
        encode(client, "text", DEFAULT_EMBEDDING_MODEL)


def test_normalize_vector_rejects_zero_vector():
    with pytest.raises(ValueError, match="embedding_provider_returned_zero_vector"):
        normalize_vector([0.0, 0.0])


@pytest.mark.parametrize("vector", [[], [float("nan")], [float("inf")], [float("-inf")], [True], ["1"]])
def test_normalize_vector_rejects_non_finite_or_non_numeric_vectors(vector):
    with pytest.raises(ValueError, match="embedding_provider_invalid_vector"):
        normalize_vector(vector)


def test_normalize_vector_handles_large_finite_components_without_overflow():
    result = normalize_vector([1e308, 1e308])
    assert result == pytest.approx([2**-0.5, 2**-0.5])
    assert all(component != 0 and abs(component) < 1 for component in result)


def test_lexical_score_bounds_and_stopword_behaviour():
    assert lexical_score("", "anything", "name") == 0.0
    assert lexical_score("source_port", "Field: source_port ...", "source_port") == 1.0
    # полное пересечение токенов + совпадение в имени ограничено 1.0
    assert lexical_score("source port", "source port text", "source_port") <= 1.0
    assert lexical_score("zzz", "source port text", "source_port") == 0.0
