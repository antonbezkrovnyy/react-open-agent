"""Checkpoint workspace строится из persisted active/attached draft, без session work."""
from normalization_agent.domain.models.case import CaseForm
from normalization_agent.domain.models.registry import FieldDefinition, NormalizationSnapshot
from normalization_agent.services import cases


def observation(form: CaseForm) -> dict:
    return {
        "case_id": "case-workspace",
        "parser_id": "test.auth",
        "parser_release": 7,
        "base_release": 2,
        "status": "open",
        "raw": "observed",
        "context": {},
        "form": form.model_dump(mode="json"),
    }


def test_case_status_workspace_uses_attached_pending_draft(monkeypatch):
    active = NormalizationSnapshot(version=2).identified()
    draft_snapshot = NormalizationSnapshot(
        normalization_fields=[FieldDefinition(name="event_host", description="Event host", type="string")],
    ).identified()
    case = observation(CaseForm(draft_id="draft-current"))
    draft = {
        "draft_id": "draft-current",
        "base_release": 2,
        "parser_release": 7,
        "status": "draft",
        "snapshot": draft_snapshot,
    }
    monkeypatch.setattr(cases, "get_case", lambda _: case)
    monkeypatch.setattr(cases, "get_draft", lambda identifier: draft if identifier == draft["draft_id"] else None)
    monkeypatch.setattr(cases, "load_active", lambda: active)
    monkeypatch.setattr(cases, "derive_verdict", lambda *_args, **_kwargs: {
        "verdict": "extend", "parser_id": "test.auth", "normalize_errors": [],
    })

    workspace = cases.case_status(case["case_id"])["workspace"]
    assert set(workspace) == {
        "parser_id", "parser_release", "base_release", "state_hash", "verdict", "outstanding",
        "working_draft", "published_draft",
    }
    assert workspace["parser_id"] == "test.auth"
    assert workspace["parser_release"] == 7
    assert workspace["base_release"] == 2
    assert workspace["state_hash"] == draft_snapshot.content_hash()
    assert workspace["state_hash"] != active.content_hash()
    assert workspace["verdict"] == "extend"
    assert workspace["outstanding"] == ["reason"]
    assert workspace["working_draft"]["draft_id"] == "draft-current"
    assert workspace["published_draft"] is None


def test_case_status_workspace_distinguishes_published_draft_from_active(monkeypatch):
    active = NormalizationSnapshot(version=3).identified()
    published_snapshot = NormalizationSnapshot(
        normalization_fields=[FieldDefinition(name="event_host", description="Event host", type="string")],
    ).identified()
    case = observation(CaseForm(draft_id="draft-published", reason="Published result"))
    draft = {
        "draft_id": "draft-published",
        "base_release": 2,
        "parser_release": 7,
        "status": "published",
        "snapshot": published_snapshot,
    }
    monkeypatch.setattr(cases, "get_case", lambda _: case)
    monkeypatch.setattr(cases, "get_draft", lambda _: draft)
    monkeypatch.setattr(cases, "load_active", lambda: active)
    monkeypatch.setattr(cases, "derive_verdict", lambda *_args, **_kwargs: {
        "verdict": "reuse", "parser_id": "test.auth", "normalize_errors": [],
    })

    workspace = cases.case_status(case["case_id"])["workspace"]
    assert workspace["state_hash"] == active.content_hash()
    assert workspace["working_draft"] is None
    assert workspace["published_draft"]["draft_id"] == "draft-published"
    assert workspace["published_draft"]["state_hash"] == published_snapshot.content_hash()
