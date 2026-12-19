from types import SimpleNamespace

from mp_siem_sdk import get_mp_siem_sdk, get_reference_search, reset_shared_instances


def test_process_wide_instances_are_shared_and_resettable(tmp_path):
    reset_shared_instances()
    sdk = get_mp_siem_sdk()
    reference = get_reference_search(tmp_path)
    assert get_mp_siem_sdk() is sdk
    assert get_reference_search(tmp_path) is reference
    reset_shared_instances()
    assert get_mp_siem_sdk() is not sdk
    assert get_reference_search(tmp_path) is not reference
    reset_shared_instances()


def test_reference_cache_separates_provider_endpoint_and_credential_identity(tmp_path):
    reset_shared_instances()
    first = SimpleNamespace(embeddings=object(), base_url="https://one.example/v1", api_key="first-secret")
    same = SimpleNamespace(embeddings=object(), base_url="https://one.example/v1", api_key="first-secret")
    other_endpoint = SimpleNamespace(embeddings=object(), base_url="https://two.example/v1", api_key="first-secret")
    other_key = SimpleNamespace(embeddings=object(), base_url="https://one.example/v1", api_key="second-secret")
    reference = get_reference_search(tmp_path, embedding_client=first, embedding_model="model")
    assert get_reference_search(tmp_path, embedding_client=same, embedding_model="model") is reference
    assert get_reference_search(tmp_path, embedding_client=other_endpoint, embedding_model="model") is not reference
    assert get_reference_search(tmp_path, embedding_client=other_key, embedding_model="model") is not reference
    custom = SimpleNamespace(embeddings=object())
    custom_reference = get_reference_search(tmp_path, embedding_client=custom, embedding_model="custom")
    assert get_reference_search(tmp_path, embedding_client=custom, embedding_model="custom") is custom_reference
    assert get_reference_search(
        tmp_path, embedding_client=SimpleNamespace(embeddings=object()), embedding_model="custom",
    ) is not custom_reference
    reset_shared_instances()
