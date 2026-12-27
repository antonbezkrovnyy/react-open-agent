"""Process-wide bounded SDK/reference instances shared by all agent wrappers."""

import hashlib
import os
from pathlib import Path
import threading

from mp_siem_sdk.services.client import LocalMpSiemSdk, MpSdkClient
from mp_siem_sdk.services.reference import MpReferenceSearch
from mp_siem_sdk.services.remote import RemoteMpSiemSdk
from mp_siem_sdk.services.semantic import EmbeddingClient
from mp_siem_sdk.services.validate import MpSiemSdk

_lock = threading.RLock()
_sdk: MpSdkClient | None = None
_reference_searches: dict[tuple[Path, str, str], MpReferenceSearch] = {}


def _provider_identity(client: EmbeddingClient | None) -> str:
    if client is None:
        return ""
    key = str(getattr(client, "api_key", ""))
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest() if key else ""
    client_type = f"{type(client).__module__}.{type(client).__qualname__}"
    base_url = str(getattr(client, "base_url", ""))
    if not base_url:
        # Protocol-only custom clients have no safe portable identity: share only the same instance.
        return f"{client_type}:instance:{id(client)}"
    return f"{client_type}:{base_url}:{key_hash}"


def get_mp_siem_sdk() -> MpSdkClient:
    """Reuse one explicit local or remote SDK client across all agent wrappers."""
    global _sdk
    with _lock:
        if _sdk is None:
            _sdk = RemoteMpSiemSdk.from_env() if os.getenv("MP_SIEM_SDK_URL") else LocalMpSiemSdk(MpSiemSdk())
        return _sdk


def get_reference_search(
    docs_root: str | Path | None = None,
    *,
    embedding_client: EmbeddingClient | None = None,
    embedding_model: str = "",
) -> MpReferenceSearch:
    """Reuse immutable lexical and optional semantic indexes across all agent calls."""
    global _reference_searches
    root = Path(docs_root or os.getenv("MP_SIEM_DOCS_DIR", "docs/mp_siem_28.0")).resolve()
    model = embedding_model if embedding_client is not None else ""
    key = (root, model, _provider_identity(embedding_client))
    with _lock:
        instance = _reference_searches.get(key)
        if instance is None:
            instance = MpReferenceSearch(
                root,
                embedding_client=embedding_client,
                embedding_model=embedding_model,
            )
            _reference_searches[key] = instance
        return instance


def reset_shared_instances() -> None:
    """Clear process-wide instances and their caches for isolated tests."""
    global _sdk, _reference_searches
    with _lock:
        if _sdk is not None:
            _sdk.clear_cache()
        _sdk = None
        _reference_searches = {}
