"""Контракты упрощённого authoring-цикла без живой LLM."""
import pytest

from parser_agent.domain import CaptureCondition, Literal
from parser_agent.agent import cli
from tests.characterization_support import LITERAL_RAW, characterization_snapshot


def test_early_authoring_errors_explain_capture_contract(monkeypatch):
    from parser_agent.agent import tools

    snapshot = characterization_snapshot()
    monkeypatch.setattr(tools.runtime, "load_active", lambda: snapshot)
    monkeypatch.setattr(tools.runtime, "save_draft", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("persisted")))

    parser = next(item for item in snapshot.parsers if item.parser_id == "test.literal")
    wrong_applicability = parser.model_copy(update={
        "applicability": [CaptureCondition(field="missing", equals="x")],
    })
    result = tools.save_draft.invoke({"parsers": [wrong_applicability.model_dump(mode="json")]})
    assert result["ok"] is False
    assert result["error"] == "applicability_requires_capture"
    assert "missing" in result["message"] and "capture" in result["recovery"]

    static = parser.record_schema[0].model_copy(update={"category": "static", "source": "$raw", "value": "permitted"})
    wrong_static = parser.model_copy(update={"record_schema": [static]})
    result = tools.save_draft.invoke({"parsers": [wrong_static.model_dump(mode="json")]})
    assert result["ok"] is False
    assert result["error"] == "static_field_requires_capture"
    assert result["details"]["source"] == "$raw"
    assert "$raw.action" in result["recovery"]


def test_schema_errors_return_compact_typed_tool_message():
    import json
    from langchain_core.messages import ToolMessage
    from parser_agent.agent import tools

    parser = next(item for item in characterization_snapshot().parsers if item.parser_id == "test.literal")
    invalid = parser.model_copy(update={"parser_id": "wrong.family"}).model_dump(mode="json")
    message = tools.save_draft.invoke({"parsers": [invalid]})
    assert isinstance(message, ToolMessage) and message.status == "error"
    payload = json.loads(message.content)
    assert payload["error"] == "invalid_tool_arguments"
    assert payload["invalid_parameters"][0]["parameter"] == "parsers.0"
    assert "parser_id_family_mismatch" in payload["invalid_parameters"][0]["problem"]
    assert "with kwargs" not in message.content


def test_json_encoded_containers_are_decoded_before_typed_validation(monkeypatch):
    import json
    from parser_agent.agent import tools

    snapshot = characterization_snapshot()
    captured = {}
    monkeypatch.setattr(tools.runtime, "load_active", lambda: snapshot)

    def save(candidate, base_release=None):
        captured["snapshot"] = candidate
        return {"ok": True, "draft_id": "json-containers", "status": "draft", "base_release": base_release}

    monkeypatch.setattr(tools.runtime, "save_draft", save)
    literal = Literal(
        name="JSON_CONTAINER_LITERAL",
        values=["json-container"],
        negative_examples=["other"],
        description="Provider compatibility test",
    )
    result = tools.save_draft.invoke({"literals": json.dumps([literal.model_dump(mode="json")])})

    assert result["ok"] is True
    assert any(item.name == literal.name for item in captured["snapshot"].literals)
    normalized = tools._decode_json_containers(tools.save_draft, {
        "family_descriptions": '{"custom.family": "Description"}',
        "composites": "not-json",
    })
    assert normalized["family_descriptions"] == {"custom.family": "Description"}
    assert normalized["composites"] == "not-json"


def test_validation_summary_is_small_and_full_is_explicit(monkeypatch):
    from parser_agent.agent import tools

    draft = {"draft_id": "d1", "snapshot": characterization_snapshot(), "base_release": 0, "status": "draft"}
    issues = [{
        "kind": "PATTERN_POSITIVE",
        "name": f"C{index}",
        "error": "composite_mismatch",
        "failing_path": [f"N{n}" for n in range(30)],
        "trace": [{"path": ["ROOT"], "offset": 2, "name": "EXPECTED", "failed_input": "x" * 1000}],
    } for index in range(11)]
    monkeypatch.setattr(tools.runtime, "get_draft", lambda identifier: draft)
    monkeypatch.setattr(tools, "validate_snapshot", lambda snapshot: {
        "ok": False, "issues": issues, "evidence": 1, "scopes": {}, "not_checked": [],
    })

    summary = tools.validate_draft.invoke({"draft_id": "d1", "scope": "release"})
    assert summary["issues_total"] == 11 and summary["issues_truncated"] == 1
    assert len(summary["issues"]) == 10 and "trace" not in summary["issues"][0]
    assert summary["issues"][0]["failure"]["name"] == "EXPECTED"
    assert len(summary["issues"][0]["failure"]["failed_input"]) == 501
    assert summary["issues"][0]["failing_path_truncated"] == 18

    full = tools.validate_draft.invoke({"draft_id": "d1", "scope": "release", "detail": "full"})
    assert len(full["issues"]) == 11 and full["issues"][0]["trace"]


@pytest.mark.baseline
def test_preview_draft_has_no_side_effects(postgres_registry):
    from parser_agent.agent import tools

    snapshot = characterization_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    case_id = postgres_registry.start_case(LITERAL_RAW)["case_id"]
    before = postgres_registry.get_case(case_id)

    preview = tools.preview_draft.invoke({
        "case_id": case_id,
        "literals": [{
            "name": "UNUSED",
            "values": ["unused"],
            "negative_examples": ["other"],
            "description": "Dry-run only",
        }],
    })
    assert preview["ok"] is True and preview["dry_run"] is True
    assert preview["snapshot"]["literals"] == len(snapshot.literals) + 1
    assert postgres_registry.get_case(case_id) == before


@pytest.mark.baseline
def test_case_owns_current_draft_and_publication(postgres_registry):
    from parser_agent.agent import tools

    snapshot = characterization_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    case_id = postgres_registry.start_case(LITERAL_RAW)["case_id"]
    parser = next(item for item in snapshot.parsers if item.parser_id == "test.literal")

    first = tools.save_draft.invoke({
        "case_id": case_id,
        "parsers": [parser.model_copy(update={"description": "First case revision"}).model_dump(mode="json")],
    })
    assert first["ok"] is True and first["case_attached"] is True

    current = next(item for item in postgres_registry.get_draft(first["draft_id"])["snapshot"].parsers
                   if item.parser_id == parser.parser_id)
    second = tools.save_draft.invoke({
        "case_id": case_id,
        "parsers": [current.model_copy(update={"description": "Second case revision"}).model_dump(mode="json")],
    })
    assert second["ok"] is True and second["draft_id"] != first["draft_id"]
    assert second["workspace"]["working_draft"]["draft_id"] == second["draft_id"]
    assert postgres_registry.get_case(case_id)["form"]["draft_id"] == second["draft_id"]

    validated = tools.validate_draft.invoke({"case_id": case_id, "scope": "release"})
    assert validated["ok"] is True and validated["draft_id"] == second["draft_id"]
    published = tools.publish_draft.invoke({"case_id": case_id})
    assert published["ok"] is True and published["case_attached"] is True
    form = postgres_registry.get_case(case_id)["form"]
    assert form["draft_id"] == second["draft_id"]
    assert form["published_draft_id"] == second["draft_id"]
    assert form["published_release"] == published["version"] == 2

    filled = tools.set_case.invoke({
        "case_id": case_id,
        "log_description": "Literal line",
        "reason": "Case-owned draft was published",
    })
    assert filled["ok"] is True and "case" not in filled
    assert filled["workspace"]["published_release"] == 2
    assert "report" in filled["outstanding"]


def test_remove_and_prune_only_draft_local_components(postgres_registry):
    from parser_agent.agent import tools

    snapshot = characterization_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    case_id = postgres_registry.start_case(LITERAL_RAW)["case_id"]

    protected = tools.remove_components.invoke({"case_id": case_id, "literals": ["ACTION"]})
    # Рабочего draft ещё нет: base=active, опубликованный Literal защищён.
    assert protected["ok"] is False
    assert protected["error"].startswith("published_component_removal_forbidden:")

    with_unused = tools.save_draft.invoke({
        "case_id": case_id,
        "literals": [
            Literal(name="UNUSED_ONE", values=["one"], negative_examples=["other"], description="Temporary"),
            Literal(name="UNUSED_TWO", values=["two"], negative_examples=["other"], description="Temporary"),
        ],
    })
    assert with_unused["ok"] is True

    protected_composite = tools.remove_components.invoke({"case_id": case_id, "composites": ["ACTION_VALUE"]})
    assert protected_composite["ok"] is False
    assert protected_composite["error"].startswith("published_component_removal_forbidden:")

    literal_parser = next(item for item in snapshot.parsers if item.parser_id == "test.literal")
    temporary_parser = literal_parser.model_copy(update={
        "parser_id": "test.literal.temporary",
        "layers": [literal_parser.layers[0].model_copy(update={"composite": "TEMP_VALUE"})],
    })
    with_temporary_parser = tools.save_draft.invoke({
        "case_id": case_id,
        "composites": [next(item for item in snapshot.composites if item.name == "ACTION_VALUE").model_copy(
            update={"name": "TEMP_VALUE"},
        )],
        "parsers": [temporary_parser],
    })
    assert with_temporary_parser["ok"] is True
    used = tools.remove_components.invoke({"case_id": case_id, "composites": ["TEMP_VALUE"]})
    assert used["ok"] is False and used["error"].startswith("component_in_use:")

    removed = tools.remove_components.invoke({"case_id": case_id, "literals": ["UNUSED_ONE"]})
    assert removed["ok"] is True and removed["removed"] == [{"component_kind": "literal", "name": "UNUSED_ONE"}]
    remaining = postgres_registry.get_draft(removed["draft_id"])["snapshot"]
    assert "UNUSED_ONE" not in {item.name for item in remaining.literals}
    assert "UNUSED_TWO" in {item.name for item in remaining.literals}

    pruned = tools.remove_components.invoke({"case_id": case_id, "prune_unused": True})
    assert pruned["ok"] is True
    assert pruned["removed"] == [{"component_kind": "literal", "name": "UNUSED_TWO"}]
    assert "UNUSED_TWO" not in {item.name for item in postgres_registry.get_draft(pruned["draft_id"])["snapshot"].literals}


def test_covered_cli_raw_does_not_call_agent(monkeypatch, capsys):
    snapshot = characterization_snapshot()
    monkeypatch.setattr(cli.runtime, "load_active", lambda: snapshot)

    class NoAgent:
        def stream(self, *args, **kwargs):
            raise AssertionError("LLM must not be called for covered RAW")

    result = cli.run_raw(NoAgent(), LITERAL_RAW)
    assert result["status"] == "parsed" and result["parser_id"] == "test.literal"
    assert result["captures"]["action"] == "permitted"
    assert "permitted" in capsys.readouterr().out


def test_parallel_fill_form_preserves_independent_slots(postgres_registry):
    from concurrent.futures import ThreadPoolExecutor

    case_id = postgres_registry.start_case("parallel-form")["case_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [
            pool.submit(postgres_registry.fill_case, case_id, log_description="description"),
            pool.submit(postgres_registry.fill_case, case_id, reason="reason"),
        ]
        assert all(job.result()["ok"] for job in jobs)
    form = postgres_registry.get_case(case_id)["form"]
    assert form["log_description"] == "description" and form["reason"] == "reason"


def test_identical_concurrent_draft_insert_is_idempotent(postgres_registry):
    from concurrent.futures import ThreadPoolExecutor

    snapshot = characterization_snapshot()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: postgres_registry.save_draft(snapshot), range(8)))
    assert all(item["ok"] for item in results)
    assert len({item["draft_id"] for item in results}) == 1


def test_case_draft_race_returns_recoverable_conflict(postgres_registry, monkeypatch):
    from parser_agent.agent import tools

    snapshot = characterization_snapshot()
    first_snapshot = snapshot.model_copy(update={"family_descriptions": {"race": "first"}})
    second_snapshot = snapshot.model_copy(update={"family_descriptions": {"race": "second"}})
    postgres_registry.save_draft(first_snapshot)
    second = postgres_registry.save_draft(second_snapshot)
    case_id = postgres_registry.start_case(LITERAL_RAW)["case_id"]
    original_attach = postgres_registry.attach_case_draft
    swapped = False

    def competing_attach(case_id, draft_id, **kwargs):
        nonlocal swapped
        if not swapped:
            swapped = True
            attached = original_attach(case_id, second["draft_id"])
            assert attached["ok"] is True
        return original_attach(case_id, draft_id, **kwargs)

    monkeypatch.setattr(tools.runtime, "attach_case_draft", competing_attach)
    result = tools.save_draft.invoke({"case_id": case_id})
    assert result["ok"] is False and result["error"] == "case_draft_changed"
    assert result["actual_draft_id"] == second["draft_id"]
    assert postgres_registry.get_case(case_id)["form"]["draft_id"] == second["draft_id"]


def test_parallel_submit_has_single_winner(postgres_registry):
    from concurrent.futures import ThreadPoolExecutor
    from parser_agent.agent import tools

    snapshot = characterization_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    case_id = postgres_registry.start_case(LITERAL_RAW)["case_id"]
    filled = tools.set_case.invoke({
        "case_id": case_id,
        "log_description": "Literal line",
        "reason": "covered by active parser",
    })
    assert filled["outstanding"] == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: tools.submit.invoke({"case_id": case_id}), range(2)))
    assert sum(result.get("submitted") is True for result in results) == 1
    assert sum(result.get("error") == "case_already_submitted" for result in results) == 1


def test_parallel_feedback_and_exchange_upserts(postgres_registry):
    from concurrent.futures import ThreadPoolExecutor
    from parser_agent.services import exchange

    with ThreadPoolExecutor(max_workers=8) as pool:
        feedback = list(pool.map(lambda _: postgres_registry.report_feedback(
            "parallel_category", "same summary", ["raw-parallel"],
        ), range(8)))
    assert len({item["id"] for item in feedback}) == 1
    stored = postgres_registry.list_feedback("open", category="parallel_category")
    assert len(stored) == 1 and stored[0]["occurrences"] == 8

    with ThreadPoolExecutor(max_workers=8) as pool:
        requests = list(pool.map(lambda _: exchange.send_request(
            sender="normalization", recipient="parser", subject="same parallel request",
        ), range(8)))
    assert len({item["id"] for item in requests}) == 1
    messages = postgres_registry.list_exchange_messages(status="open", recipient="parser")
    assert len(messages) == 1


def test_feedback_whitespace_is_rejected_before_storage():
    from parser_agent.agent import tools

    result = tools.feedback.func(action="report", category=" ", summary=" ")
    assert result["error"] == "category_and_summary_required"


@pytest.mark.baseline
def test_rebase_publishes_stale_draft_after_concurrent_publication(postgres_registry):
    from parser_agent.agent import tools

    snapshot = characterization_snapshot()
    first = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(first["draft_id"])["ok"] is True  # active = 1

    # Part 1: a draft pinned to the empty registry (base 0) predates every release.
    # There is no base to diff against, so the candidate is the author's full
    # intent: its components win, components published only by others survive.
    early = postgres_registry.save_draft(snapshot.model_copy(update={
        "parsers": [
            item.model_copy(update={"description": "Early revision"})
            if item.parser_id == "test.json_dag" else item
            for item in snapshot.parsers
        ],
    }), base_release=0)
    competing = postgres_registry.save_draft(snapshot.model_copy(update={
        "parsers": [
            item.model_copy(update={"description": "Competing revision"})
            if item.parser_id == "test.literal" else item
            for item in snapshot.parsers
        ],
    }), base_release=1)
    assert postgres_registry.publish_draft(competing["draft_id"])["ok"] is True  # release 2

    published = postgres_registry.publish_draft(early["draft_id"])
    assert published["ok"] is True, published
    active = postgres_registry.load_active()
    assert next(item for item in active.parsers if item.parser_id == "test.json_dag").description == "Early revision"
    # The base-0 candidate carries its own copy of test.literal, which supersedes
    # the concurrent description change to the same component.
    original_literal = next(item for item in snapshot.parsers if item.parser_id == "test.literal")
    assert next(item for item in active.parsers if item.parser_id == "test.literal").description == original_literal.description

    # Part 2: a base>0 stale draft with an independent change merges strictly and
    # keeps the concurrently published change to a different component. Both
    # drafts are built on top of the current state, not on the original snapshot.
    version = active.version
    stale = postgres_registry.save_draft(active.model_copy(update={"version": 0, "parsers": [
        item.model_copy(update={"description": "Stale revision"})
        if item.parser_id == "test.literal" else item
        for item in active.parsers
    ]}), base_release=version)
    competing2 = postgres_registry.save_draft(active.model_copy(update={"version": 0, "parsers": [
        item.model_copy(update={"description": "Competing 2"})
        if item.parser_id == "test.json_dag" else item
        for item in active.parsers
    ]}), base_release=version)
    assert postgres_registry.publish_draft(competing2["draft_id"])["ok"] is True  # release 4

    published2 = postgres_registry.publish_draft(stale["draft_id"])
    assert published2["ok"] is True, published2
    active = postgres_registry.load_active()
    assert next(item for item in active.parsers if item.parser_id == "test.literal").description == "Stale revision"
    assert next(item for item in active.parsers if item.parser_id == "test.json_dag").description == "Competing 2"

    # Explicit rebase on a draft pinned to the current active version is a no-op.
    current_draft = postgres_registry.save_draft(snapshot, base_release=active.version)
    assert postgres_registry.rebase_draft(current_draft["draft_id"])["status"] == "current"
    tools_result = tools.rebase_draft.invoke({"draft_id": current_draft["draft_id"]})
    assert tools_result["status"] == "current"
