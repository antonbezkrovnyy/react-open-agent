"""Immutable canonical JSON+gzip Factory archive blobs with independent read-back."""

import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from taxonomy_agent.domain.models.factory import FactoryArchiveEnvelope


_HASH = re.compile(r"[0-9a-f]{64}")


class FactoryArchiveError(Exception):
    """A sanitized archive failure suitable for retry orchestration."""


def canonical_envelope_json(envelope: FactoryArchiveEnvelope) -> bytes:
    """Serialize one identified envelope as deterministic UTF-8 canonical JSON."""
    identified = envelope.identified()
    return json.dumps(
        identified.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_identity_json(envelope: FactoryArchiveEnvelope) -> bytes:
    """Serialize the identity-bearing payload without the hash field itself."""
    return json.dumps(
        envelope.model_dump(mode="json", exclude={"content_hash"}),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


class FactoryArchiveStore:
    """Store immutable content-addressed blobs below a configured archive root."""

    def __init__(self, root: str | Path):
        self._root = Path(root)

    def _path(self, content_hash: str) -> Path:
        if _HASH.fullmatch(content_hash) is None:
            raise FactoryArchiveError("factory_archive_not_found")
        return self._root / f"{content_hash}.json.gz"

    def put(self, envelope: FactoryArchiveEnvelope) -> str:
        """Atomically link a complete new blob without overwriting, then verify exact read-back."""
        identified = envelope.identified()
        canonical = canonical_envelope_json(identified)
        content_hash = identified.content_hash
        if hashlib.sha256(canonical_identity_json(identified)).hexdigest() != content_hash:
            raise FactoryArchiveError("factory_content_hash_mismatch")
        compressed = gzip.compress(canonical, compresslevel=9, mtime=0)
        target = self._path(content_hash)
        temporary: str | None = None
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(prefix=".factory-archive-", dir=self._root)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(compressed)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, target)
            except FileExistsError:
                pass
        except (OSError, ValueError) as error:
            raise FactoryArchiveError("factory_archive_write_failed") from error
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
        read_back, raw = self.read(content_hash)
        if read_back.model_dump(mode="json") != identified.model_dump(mode="json") or raw != compressed:
            raise FactoryArchiveError("factory_archive_corrupt")
        return content_hash

    def content_hashes(self) -> list[str]:
        """List archived logical IDs only; raw references and tenant strings are never discovered from paths."""
        if not self._root.exists():
            return []
        return sorted(path.name.removesuffix(".json.gz") for path in self._root.glob("*.json.gz"))

    def read(self, content_hash: str) -> tuple[FactoryArchiveEnvelope, bytes]:
        """Read and validate exact canonical content independently of catalog and Core state."""
        path = self._path(content_hash)
        try:
            compressed = path.read_bytes()
            canonical = gzip.decompress(compressed)
            envelope = FactoryArchiveEnvelope.model_validate_json(canonical)
            if hashlib.sha256(canonical_identity_json(envelope)).hexdigest() != content_hash:
                raise FactoryArchiveError("factory_archive_corrupt")
            if envelope.content_hash != content_hash or canonical_envelope_json(envelope) != canonical:
                raise FactoryArchiveError("factory_archive_corrupt")
            return envelope, compressed
        except FactoryArchiveError:
            raise
        except FileNotFoundError as error:
            raise FactoryArchiveError("factory_archive_not_found") from error
        except (OSError, ValueError) as error:
            raise FactoryArchiveError("factory_archive_corrupt") from error
