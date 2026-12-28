from collections.abc import Callable

from sqlalchemy.orm import Session

from parser_agent.domain.models import RegistrySnapshot
from parser_agent.storage import drafts, releases
from parser_agent.storage.db import SessionFactory, utc_datetime
from parser_agent.storage.models import DraftRecord, MetadataRecord, ReleaseRecord
from parser_agent.engine import ensure_near_miss_evidence, merge_parser_evidence, validate_snapshot


SemanticIndexer = Callable[[Session, RegistrySnapshot], dict]


def with_evidence_history(factory: SessionFactory, snapshot: RegistrySnapshot) -> RegistrySnapshot:
    with factory.session() as session:
        history = releases.release_history(session)
    parsers = []
    for parser in snapshot.parsers:
        merged = parser
        for release in history:
            previous = RegistrySnapshot.model_validate(release.payload)
            old = next((item for item in previous.parsers if item.parser_id == parser.parser_id), None)
            if old is not None:
                merged = merge_parser_evidence(old, merged)
        parsers.append(merged)
    return snapshot.model_copy(update={"parsers": parsers})


_COMPONENT_KINDS = ("literals", "atoms", "composites", "parsers")


def _component_key(kind: str, item) -> str:
    return item.parser_id if kind == "parsers" else item.name


def _diff_against_base(base: RegistrySnapshot, candidate: RegistrySnapshot, kind: str) -> list:
    """Candidate components added or modified relative to the draft's own base release."""
    base_items = {_component_key(kind, item): item for item in getattr(base, kind)}
    changed = []
    for item in getattr(candidate, kind):
        base_item = base_items.get(_component_key(kind, item))
        if base_item is None or base_item != item:
            changed.append(item)
    return changed


def rebase_draft(factory: SessionFactory, draft_id: str) -> dict:
    """Rebase a stale draft onto the current active release.

    The candidate's own changes (components added or modified relative to the
    draft's base release) are applied on top of the active snapshot. A component
    modified independently by both lines is a ``rebase_conflict`` and must be
    resolved by the authoring flow; clean rebases are saved as a new draft pinned
    to the current active version.
    """
    with factory.session() as session:
        candidate = drafts.get_draft(session, draft_id)
    if candidate is None:
        return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
    if candidate["status"] == "published":
        return {"ok": False, "error": "published_draft_is_immutable", "draft_id": draft_id}
    factory.ensure_schema()
    with factory.session() as session:
        current_version = releases.active_version(session)
        candidate_wins = candidate["base_release"] == 0
        if candidate_wins:
            # Draft saved against the empty registry: there is no base to diff
            # against, so the candidate is the author's full intent — its
            # components win, active-only components are preserved.
            base = RegistrySnapshot(version=0, literals=[], atoms=[], composites=[], parsers=[], family_descriptions={})
        else:
            base = releases.load_release(session, candidate["base_release"])
        active = releases.load_active(session)
    if base is None:
        return {"ok": False, "error": "base_release_missing", "base_release": candidate["base_release"]}
    if candidate["base_release"] == current_version:
        return {"ok": True, "draft_id": draft_id, "status": "current", "base_release": current_version}
    if active is None:
        return {"ok": False, "error": "active_release_missing"}

    applied: list[str] = []
    conflicts: list[str] = []
    merged_lists: dict[str, list] = {}
    merged_descriptions = dict(active.family_descriptions)
    if candidate_wins:
        merged_descriptions.update(candidate["snapshot"].family_descriptions)
    else:
        for key, candidate_value in candidate["snapshot"].family_descriptions.items():
            base_value = base.family_descriptions.get(key)
            active_value = active.family_descriptions.get(key)
            if base_value is not None and base_value == candidate_value:
                continue
            if active_value is not None and active_value != base_value and active_value != candidate_value:
                conflicts.append(f"family_description:{key}")
                continue
            merged_descriptions[key] = candidate_value
            applied.append(f"family_description:{key}")
    for kind in _COMPONENT_KINDS:
        active_items = {_component_key(kind, item): item for item in getattr(active, kind)}
        merged = list(getattr(active, kind))
        for item in _diff_against_base(base, candidate["snapshot"], kind):
            key = _component_key(kind, item)
            active_item = active_items.get(key)
            if not candidate_wins:
                base_item = {_component_key(kind, base_item): base_item for base_item in getattr(base, kind)}.get(key)
                if active_item is not None and active_item != base_item and active_item != item:
                    conflicts.append(f"{kind}:{key}")
                    continue
            if active_item is not None:
                merged = [item if _component_key(kind, existing) == key else existing for existing in merged]
            else:
                merged.append(item)
            applied.append(f"{kind}:{key}")
        merged_lists[kind] = merged
    if conflicts:
        return {
            "ok": False,
            "error": "rebase_conflict",
            "conflicts": conflicts,
            "base_release": candidate["base_release"],
            "active_release": current_version,
        }
    merged_snapshot = active.model_copy(update={
        "version": 0,
        "family_descriptions": merged_descriptions,
        **merged_lists,
    })
    validation = validate_snapshot(merged_snapshot)
    if not validation["ok"]:
        return {"ok": False, "error": "registry_validation_failed", **validation}
    with factory.session_scope() as session:
        saved = drafts.save_draft(session, merged_snapshot, base_release=current_version)
    return {
        "ok": True,
        "draft_id": saved["draft_id"],
        "rebased_from": draft_id,
        "base_release": current_version,
        "applied": applied,
        "status": saved["status"],
    }


def publish_draft(factory: SessionFactory, draft_id: str, index_snapshot: SemanticIndexer) -> dict:
    with factory.session() as session:
        candidate = drafts.get_draft(session, draft_id)
    if candidate is None:
        return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
    if candidate["status"] == "published":
        return {"ok": True, "draft_id": draft_id, **candidate["report"]}

    factory.ensure_schema()
    with factory.session() as session:
        current_version = releases.active_version(session)
    if candidate["base_release"] != current_version:
        rebased = rebase_draft(factory, draft_id)
        if rebased.get("ok") and rebased.get("draft_id") != draft_id:
            return publish_draft(factory, rebased["draft_id"], index_snapshot)
        report = {
            "error": "stale_draft",
            "base_release": candidate["base_release"],
            "active_release": current_version,
            "rebase": rebased,
        }
        with factory.session_scope() as session:
            drafts.update_draft(session, draft_id, "stale", report)
        return {"ok": False, "draft_id": draft_id, **report}

    snapshot = ensure_near_miss_evidence(with_evidence_history(factory, candidate["snapshot"]))
    validation = validate_snapshot(snapshot)
    if not validation["ok"]:
        with factory.session_scope() as session:
            drafts.update_draft(session, draft_id, "rejected", validation)
        return {"ok": False, "error": "registry_validation_failed", **validation}

    with factory.session_scope() as session:
        draft = session.get(DraftRecord, draft_id, with_for_update=True)
        metadata = session.get(MetadataRecord, "active_release", with_for_update=True)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        if metadata is None:
            raise RuntimeError("active_release_metadata_missing")
        current_version = int(metadata.value)
        if draft.base_release != current_version:
            report = {
                "error": "stale_draft",
                "base_release": draft.base_release,
                "active_release": current_version,
            }
            draft.status = "stale"
            draft.report = report
            draft.updated_at = utc_datetime()
            return {"ok": False, "draft_id": draft_id, **report}

        content_hash = snapshot.content_hash()
        existing = releases.find_by_content_hash(session, content_hash)
        if existing is not None:
            report = {"version": existing.version, "status": "unchanged", **validation}
            report["semantic_index"] = index_snapshot(session, snapshot)
            if not report["semantic_index"].get("ok", False):
                session.rollback()
                return {
                    "ok": False,
                    "error": "semantic_index_failed",
                    "draft_id": draft_id,
                    "semantic_index": report["semantic_index"],
                }
            draft.status = "published"
            draft.report = report
            draft.updated_at = utc_datetime()
            return {"ok": True, "draft_id": draft_id, **report}

        version = int(metadata.value) + 1
        snapshot = snapshot.model_copy(update={"version": version})
        session.add(ReleaseRecord(
            version=version,
            content_hash=content_hash,
            payload=snapshot.model_dump(mode="json"),
            created_at=utc_datetime(),
        ))
        metadata.value = str(version)
        report = {"version": version, "status": "published", **validation}
        report["semantic_index"] = index_snapshot(session, snapshot)
        if not report["semantic_index"].get("ok", False):
            session.rollback()
            return {
                "ok": False,
                "error": "semantic_index_failed",
                "draft_id": draft_id,
                "semantic_index": report["semantic_index"],
            }
        draft.status = "published"
        draft.report = report
        draft.updated_at = utc_datetime()
        return {"ok": True, "draft_id": draft_id, **report}
