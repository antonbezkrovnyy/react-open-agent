"""Validated, monotonic and atomically reindexed taxonomy publication."""

from collections.abc import Callable
import threading

from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.mp_artifact import MpXpArtifact
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mapping import validate_mapping
from taxonomy_agent.services.mp.artifacts import store_mp_artifact
from taxonomy_agent.services.reference import load_taxonomy
from taxonomy_agent.services.semantic import index_snapshot, model_name
from taxonomy_agent.storage import drafts, releases
from taxonomy_agent.storage import mp_artifacts as artifact_repository
from taxonomy_agent.storage.db import ensure_schema, session_scope, utcnow
from taxonomy_agent.storage.models import TaxonomyDraftRecord, TaxonomyMetadataRecord, TaxonomyReleaseRecord
from taxonomy_agent.storage.scope import require_registry_mode


PUBLICATION_LOCK = threading.RLock()


def _validation_issues(snapshot: TaxonomySnapshot, normalization_release: int) -> list[str]:
    issues: list[str] = []
    for definition in snapshot.mappings:
        if definition.normalization_release != normalization_release:
            issues.append(
                "stale_normalization_release:"
                f"expected={normalization_release}:actual={definition.normalization_release}"
            )
        normalized_fields = {
            field.name
            for case in definition.evidence
            for field in case.input.normalized
        }
        issues.extend(validate_mapping(definition, snapshot, normalized_fields))
    return list(dict.fromkeys(issues))


def _active_in_session(session: Session, taxonomy: str) -> TaxonomySnapshot:
    require_registry_mode(session, "mp")
    return releases.load_active(session, load_taxonomy(taxonomy))


def _report(snapshot: TaxonomySnapshot, version: int, status: str, semantic_index: dict) -> dict:
    return {
        "ok": True,
        "version": version,
        "status": status,
        "issues": [],
        "mappings": len(snapshot.mappings),
        "evidence": sum(len(item.evidence) for item in snapshot.mappings),
        "semantic_index": semantic_index,
    }


def _store_or_reuse_artifact(session: Session, artifact: MpXpArtifact, *, taxonomy_release: int) -> dict:
    """Keep the active artifact authoritative when mapping content is unchanged."""
    existing = artifact_repository.get_artifact_for_release(session, artifact.parser_id, taxonomy_release)
    if existing is not None:
        return existing.public_dict()
    return store_mp_artifact(session, artifact, taxonomy_release=taxonomy_release)


def _rebind_unchanged_parser_artifacts(
    session: Session,
    previous: TaxonomySnapshot,
    published: TaxonomySnapshot,
    *,
    version: int,
) -> None:
    """Keep carried-over parser mappings resolvable at the new active release.

    A publication writes the full snapshot; mappings of other parsers carry over
    byte-identical. Their validated XP artifacts must stay authoritative at the
    active release instead of going stale at the release where they were first
    published, exactly like the unchanged-artifact reuse of `ingestion`.
    """
    previous_by_parser = {item.parser_id: item for item in previous.mappings}
    for definition in published.mappings:
        if previous_by_parser.get(definition.parser_id) != definition:
            continue
        if artifact_repository.get_artifact_for_release(session, definition.parser_id, version) is not None:
            continue
        for artifact in artifact_repository.list_artifacts(session, parser_id=definition.parser_id, limit=100):
            if artifact.taxonomy != published.taxonomy or artifact.taxonomy_release >= version:
                continue
            rebound = artifact.identified(taxonomy_release=version, created_at=utcnow())
            store_mp_artifact(session, rebound, taxonomy_release=version)
            break


def publish_draft(
    draft_id: str,
    *,
    normalization_release: int | Callable[[], int],
    taxonomy: str,
    embedding_client=None,
    embedding_model: str | None = None,
    resolve_embedding_client: bool = True,
    mp_artifact: MpXpArtifact | None = None,
) -> dict:
    """Publish every mapping and evidence case, or leave the release untouched."""
    current_normalization_release = (
        normalization_release() if callable(normalization_release) else normalization_release
    )
    with PUBLICATION_LOCK:
        ensure_schema()
        with session_scope() as session:
            require_registry_mode(session, "mp")
            candidate = drafts.get_draft(session, draft_id)
            if candidate is None:
                return {"ok": False, "error": "taxonomy_draft_not_found", "draft_id": draft_id}
            snapshot: TaxonomySnapshot = candidate["snapshot"]
            if snapshot.taxonomy != taxonomy:
                return {
                    "ok": False,
                    "error": f"taxonomy_reference_scope_mismatch:expected={taxonomy}:actual={snapshot.taxonomy}",
                    "draft_id": draft_id,
                }
            if candidate["status"] == "published":
                report = {"ok": True, "draft_id": draft_id, **candidate["report"]}
                if mp_artifact is not None:
                    report["mp_artifact"] = _store_or_reuse_artifact(
                        session,
                        mp_artifact,
                        taxonomy_release=int(candidate["report"]["version"]),
                    )
                return report
            active = releases.load_active(session, load_taxonomy(taxonomy))
            if active.taxonomy != taxonomy:
                return {
                    "ok": False,
                    "error": f"taxonomy_reference_scope_mismatch:expected={taxonomy}:actual={active.taxonomy}",
                    "draft_id": draft_id,
                }
        if candidate["base_release"] != active.version:
            report = {
                "error": "stale_taxonomy_draft",
                "base_release": candidate["base_release"],
                "active_release": active.version,
            }
            with session_scope() as session:
                require_registry_mode(session, "mp")
                return drafts.reject_draft(session, draft_id, "stale", report)
        if candidate["normalization_release"] != current_normalization_release:
            report = {
                "error": "stale_normalization_release",
                "expected_normalization_release": candidate["normalization_release"],
                "actual_normalization_release": current_normalization_release,
            }
            with session_scope() as session:
                require_registry_mode(session, "mp")
                return drafts.reject_draft(session, draft_id, "stale", report)
        issues = _validation_issues(snapshot, candidate["normalization_release"])
        if issues:
            report = {"error": "taxonomy_validation_failed", "issues": issues}
            with session_scope() as session:
                require_registry_mode(session, "mp")
                return drafts.reject_draft(session, draft_id, "rejected", report)

        with session_scope() as session:
            require_registry_mode(session, "mp")
            draft = session.get(TaxonomyDraftRecord, draft_id, with_for_update=True)
            metadata = session.get(TaxonomyMetadataRecord, "active_release", with_for_update=True)
            if draft is None:
                return {"ok": False, "error": "taxonomy_draft_not_found", "draft_id": draft_id}
            if metadata is None:
                raise RuntimeError("taxonomy_active_release_metadata_missing")
            # Another process may have published this exact draft while we waited
            # for its row lock. Return its committed report instead of overwriting
            # the terminal state as stale because active_version has advanced.
            if draft.status == "published":
                report = {"ok": True, "draft_id": draft_id, **draft.report}
                if mp_artifact is not None:
                    report["mp_artifact"] = _store_or_reuse_artifact(
                        session,
                        mp_artifact,
                        taxonomy_release=int(draft.report["version"]),
                    )
                return report
            active_version = int(metadata.value)
            if draft.base_release != active_version:
                report = {
                    "error": "stale_taxonomy_draft",
                    "base_release": draft.base_release,
                    "active_release": active_version,
                }
                draft.status = "stale"
                draft.report = report
                draft.updated_at = utcnow()
                return {"ok": False, "draft_id": draft_id, **report}
            fresh_normalization_release = (
                normalization_release() if callable(normalization_release) else normalization_release
            )
            if draft.normalization_release != fresh_normalization_release:
                report = {
                    "error": "stale_normalization_release",
                    "expected_normalization_release": draft.normalization_release,
                    "actual_normalization_release": fresh_normalization_release,
                }
                draft.status = "stale"
                draft.report = report
                draft.updated_at = utcnow()
                return {"ok": False, "draft_id": draft_id, **report}
            active = _active_in_session(session, taxonomy)
            if active.taxonomy != taxonomy:
                return {
                    "ok": False,
                    "error": f"taxonomy_reference_scope_mismatch:expected={taxonomy}:actual={active.taxonomy}",
                    "draft_id": draft_id,
                }
            content_hash = snapshot.compute_content_hash()
            if content_hash == active.content_hash:
                semantic_index = index_snapshot(
                    session,
                    active,
                    client=embedding_client,
                    embedding_model=embedding_model,
                    resolve_client=resolve_embedding_client,
                )
                if not semantic_index.get("ok"):
                    session.rollback()
                    return {
                        "ok": False,
                        "error": "semantic_index_failed",
                        "draft_id": draft_id,
                        "semantic_index": semantic_index,
                    }
                report = _report(active, active.version, "unchanged", semantic_index)
                if mp_artifact is not None:
                    report["mp_artifact"] = _store_or_reuse_artifact(
                        session,
                        mp_artifact,
                        taxonomy_release=active.version,
                    )
                draft.status = "published"
                draft.report = report
                draft.updated_at = utcnow()
                return {"draft_id": draft_id, **report}

            version = active_version + 1
            published = snapshot.model_copy(update={"version": version}).identified()
            session.add(TaxonomyReleaseRecord(
                version=version,
                content_hash=content_hash,
                normalization_release=draft.normalization_release,
                payload=published.model_dump(mode="json"),
                created_at=utcnow(),
            ))
            metadata.value = str(version)
            semantic_index = index_snapshot(
                session,
                published,
                client=embedding_client,
                embedding_model=embedding_model or model_name(),
                resolve_client=resolve_embedding_client,
            )
            if not semantic_index.get("ok"):
                session.rollback()
                return {
                    "ok": False,
                    "error": "semantic_index_failed",
                    "draft_id": draft_id,
                    "semantic_index": semantic_index,
                }
            report = _report(published, version, "published", semantic_index)
            if mp_artifact is not None:
                report["mp_artifact"] = store_mp_artifact(session, mp_artifact, taxonomy_release=version)
            _rebind_unchanged_parser_artifacts(session, active, published, version=version)
            draft.status = "published"
            draft.report = report
            draft.updated_at = utcnow()
            return {"draft_id": draft_id, **report}
