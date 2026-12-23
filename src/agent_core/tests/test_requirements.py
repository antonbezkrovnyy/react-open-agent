from types import SimpleNamespace

from agent_core.requirements import expected_revision_error, merge_checkpoint, validate_requirement_update


class Requirement:
    def __init__(self, *, status="running", revision=2, history=None, release=1, payload=None, link=None):
        self.requirement_id = "req"
        self.status = status
        self.revision = revision
        self.history = list(history or [])
        self.parser_release = release
        self.checkpoint = {}
        self.parser_requirement_id = link
        self.payload = {"field": "message"} if payload is None else payload

    def model_dump(self, *, mode):
        assert mode == "json"
        return self.payload


def valid_pair():
    previous = Requirement()
    event = SimpleNamespace(from_status="running", to_status="succeeded", parser_release=2)
    updated = Requirement(status="succeeded", revision=3, history=[event], release=2)
    return previous, updated


def validate(previous, updated, **overrides):
    options = {
        "transitions": {("running", "succeeded")},
        "immutable_fields": ("field",),
        "release_fields": ("parser_release",),
        "protected_links": (),
    }
    return validate_requirement_update(previous, updated, **(options | overrides))


def test_valid_update_preserves_cas_transition_payload_and_history():
    previous, updated = valid_pair()
    assert validate(previous, updated) is None


def test_update_guards_return_stable_public_codes():
    previous, updated = valid_pair()
    updated.revision = 2
    assert validate(previous, updated)["error"] == "requirement_revision_conflict"

    previous, updated = valid_pair()
    updated.status = "blocked"
    updated.history[0].to_status = "blocked"
    assert validate(previous, updated)["error"] == "invalid_requirement_transition"

    previous, updated = valid_pair()
    updated.payload = {"field": "other"}
    assert validate(previous, updated)["error"] == "requirement_payload_mutation_forbidden"

    previous, updated = valid_pair()
    updated.history[0].parser_release = 1
    assert validate(previous, updated)["error"] == "requirement_history_mismatch"


def test_existing_upstream_link_cannot_be_replaced():
    previous, updated = valid_pair()
    previous.parser_requirement_id = "upstream-1"
    updated.parser_requirement_id = "upstream-2"
    result = validate(previous, updated, protected_links=("parser_requirement_id",))
    assert result["error"] == "requirement_payload_mutation_forbidden"


def test_expected_revision_error_is_shared_by_controllers():
    current = Requirement(revision=4)
    assert expected_revision_error(current, None) is None
    assert expected_revision_error(current, 4) is None
    assert expected_revision_error(current, 3) == {
        "ok": False,
        "error": "requirement_revision_conflict",
        "expected_revision": 3,
        "actual_revision": 4,
    }


def test_checkpoint_merge_supports_nested_capability_state():
    current = {"stage": "running", "capabilities": {"ip": {"status": "waiting"}}}
    merged = merge_checkpoint(
        current,
        {"stage": "research", "capabilities": {"ip": {"field": "origin_ip"}, "port": {"status": "waiting"}}},
        nested_keys=("capabilities",),
    )
    assert merged == {
        "stage": "research",
        "capabilities": {
            "ip": {"status": "waiting", "field": "origin_ip"},
            "port": {"status": "waiting"},
        },
    }
    assert current["stage"] == "running"
