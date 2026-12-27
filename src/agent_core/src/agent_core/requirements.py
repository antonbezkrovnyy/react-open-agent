"""Domain-neutral durable requirement envelopes, CAS and transition validation."""

from collections.abc import Iterable, Sequence
from typing import Protocol


class RequirementEvent(Protocol):
    """Minimal transition shape shared by all durable requirement envelopes."""

    from_status: str
    to_status: str


class RequirementEnvelope(Protocol):
    """Structural typed boundary implemented by each agent's independent domain model."""

    @property
    def requirement_id(self) -> str: ...

    @property
    def revision(self) -> int: ...

    @property
    def status(self) -> str: ...

    @property
    def history(self) -> Sequence[RequirementEvent]: ...

    @property
    def checkpoint(self) -> dict[str, object]: ...

    def model_dump(self, *, mode: str) -> dict[str, object]: ...


def expected_revision_error(current: RequirementEnvelope, expected_revision: int | None) -> dict[str, object] | None:
    """Return the stable optimistic-concurrency failure expected by every controller."""
    if expected_revision is None or current.revision == expected_revision:
        return None
    return {
        "ok": False,
        "error": "requirement_revision_conflict",
        "expected_revision": expected_revision,
        "actual_revision": current.revision,
    }


def merge_checkpoint(
    current: dict[str, object],
    update: dict[str, object] | None,
    *,
    nested_keys: Iterable[str] = (),
) -> dict[str, object]:
    """Merge durable checkpoints, optionally merging named per-capability maps recursively."""
    merged = dict(current)
    nested = set(nested_keys)
    for key, value in (update or {}).items():
        if key in nested and isinstance(value, dict):
            children = dict(merged.get(key, {}))
            for child, state in value.items():
                children[child] = {**children.get(child, {}), **state}
            merged[key] = children
        else:
            merged[key] = value
    return merged


def validate_requirement_update(
    previous: RequirementEnvelope,
    updated: RequirementEnvelope,
    *,
    transitions: set[tuple[str, str]],
    immutable_fields: Iterable[str],
    release_fields: Iterable[str],
    protected_links: Iterable[str] = (),
) -> dict[str, object] | None:
    """Validate the shared CAS/transition/payload/history contract before persistence.

    Domain-specific closing gates remain in the owning repository after this check.
    """
    if updated.revision != previous.revision + 1:
        return {"ok": False, "error": "requirement_revision_conflict"}
    if (previous.status, updated.status) not in transitions:
        return {
            "ok": False,
            "error": "invalid_requirement_transition",
            "status": previous.status,
            "target": updated.status,
        }
    previous_payload = previous.model_dump(mode="json")
    next_payload = updated.model_dump(mode="json")
    if any(previous_payload[name] != next_payload[name] for name in immutable_fields):
        return {"ok": False, "error": "requirement_payload_mutation_forbidden"}
    if any(
        getattr(previous, name) is not None and getattr(previous, name) != getattr(updated, name)
        for name in protected_links
    ):
        return {"ok": False, "error": "requirement_payload_mutation_forbidden"}
    if len(updated.history) != len(previous.history) + 1 or updated.history[:-1] != previous.history:
        return {"ok": False, "error": "requirement_history_mismatch"}
    event = updated.history[-1]
    if event.from_status != previous.status or event.to_status != updated.status:
        return {"ok": False, "error": "requirement_history_mismatch"}
    if any(getattr(event, name) != getattr(updated, name) for name in release_fields):
        return {"ok": False, "error": "requirement_history_mismatch"}
    return None
