from concurrent.futures import ThreadPoolExecutor
import threading
import time

from sqlalchemy import func, select

from normalization_agent.storage.db import Session, engine


WORKERS = 4


def _parallel(call):
    barrier = threading.Barrier(WORKERS)

    def invoke(index):
        barrier.wait()
        try:
            return {"ok": True, "result": call(index)}
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(invoke, range(WORKERS)))


def _count(model, *criteria) -> int:
    with Session(engine()) as session:
        statement = select(func.count()).select_from(model)
        if criteria:
            statement = statement.where(*criteria)
        return int(session.scalar(statement) or 0)


def test_concurrent_draft_insert_has_one_winner(postgres_registry):
    from normalization_agent.storage.drafts import save_draft
    from normalization_agent.storage.models import NormalizationDraftRecord
    from tests.test_normalization import runtime_snapshot

    _, snapshot = runtime_snapshot()
    outcomes = _parallel(lambda _: save_draft(snapshot, base_release=0, parser_release=0))
    assert all(item["ok"] for item in outcomes), outcomes
    assert len({item["result"]["draft_id"] for item in outcomes}) == 1
    assert _count(NormalizationDraftRecord) == 1


def test_concurrent_evidence_insert_deduplicates_without_integrity_error(postgres_registry):
    from normalization_agent.storage.models import NormalizationEvidenceRecord
    from normalization_agent.storage.research import insert_evidence

    outcomes = _parallel(lambda _: insert_evidence(
        "e" * 64,
        "test.auth",
        0,
        "schema-v1",
        "denied 22",
        {"action": "denied", "count": "22"},
        [],
        {},
        {},
        "test",
    ))
    assert all(item["ok"] for item in outcomes), outcomes
    assert sum(not item["result"]["deduplicated"] for item in outcomes) == 1
    assert _count(NormalizationEvidenceRecord) == 1


def test_concurrent_feedback_report_merges_occurrences(postgres_registry):
    from normalization_agent.storage.feedback import list_feedback, report_feedback
    from normalization_agent.storage.models import NormalizationFeedbackRecord

    outcomes = _parallel(lambda index: report_feedback(
        "missing_context",
        "same operational problem",
        evidence=[f"evidence-{index}"],
        details={"worker": index},
    ))
    assert all(item["ok"] for item in outcomes), outcomes
    assert len({item["result"]["id"] for item in outcomes}) == 1
    assert _count(NormalizationFeedbackRecord) == 1
    stored = list_feedback()
    assert len(stored) == 1
    assert stored[0]["occurrences"] == WORKERS
    assert set(stored[0]["evidence"]) == {f"evidence-{index}" for index in range(WORKERS)}


def test_concurrent_requirement_insert_deduplicates(postgres_registry):
    from normalization_agent.storage.models import ExtractionRequirementRecord
    from normalization_agent.storage.requirements import save_requirement
    from tests.test_extraction_requirements import requirement

    outcomes = _parallel(lambda _: save_requirement(requirement().identified(), 0))
    assert all(item["ok"] for item in outcomes), outcomes
    assert sum(not item["result"].get("deduplicated", False) for item in outcomes) == 1
    assert _count(ExtractionRequirementRecord) == 1


def test_concurrent_conflicting_requirements_return_typed_conflict(postgres_registry):
    from normalization_agent.domain.models.requirements import ExtractionRequirement
    from normalization_agent.storage.models import ExtractionRequirementRecord
    from normalization_agent.storage.requirements import save_requirement
    from tests.test_extraction_requirements import requirement

    def propose(index):
        candidate = ExtractionRequirement.model_validate({
            **requirement().model_dump(mode="json"),
            "golden_tests": [{"raw": "denied 22", "expected": {"count": str(22 + index)}}],
        }).identified()
        return save_requirement(candidate, 0)

    outcomes = _parallel(propose)
    assert all(item["ok"] for item in outcomes), outcomes
    results = [item["result"] for item in outcomes]
    assert sum(result["ok"] for result in results) == 1
    assert {result["error"] for result in results if not result["ok"]} == {"requirement_conflict"}
    assert _count(ExtractionRequirementRecord) == 1


def test_concurrent_embedding_upsert_keeps_model_aware_identity(postgres_registry):
    from normalization_agent.storage.db import session_scope
    from normalization_agent.storage.models import NormalizationSemanticEmbeddingRecord
    from normalization_agent.storage.semantic_index import set_index_state, upsert_embedding

    def upsert(index):
        document = {"kind": "field", "id": "event", "content_hash": f"hash-{index}"}
        with session_scope() as session:
            upsert_embedding(session, document, "model-a", [float(index), 1.0])
            set_index_state(session, "model-a", f"state-{index}")
        return True

    outcomes = _parallel(upsert)
    assert all(item["ok"] for item in outcomes), outcomes
    assert _count(NormalizationSemanticEmbeddingRecord) == 1


def test_advisory_lock_has_one_worker(postgres_registry):
    from normalization_agent.storage.db import advisory_unlock, ensure_schema, try_advisory_lock

    ensure_schema()
    first = Session(engine())
    second = Session(engine())
    name = "normalization_test_worker"
    try:
        assert try_advisory_lock(first, name) is True
        assert try_advisory_lock(second, name) is False
        advisory_unlock(first, name)
        assert try_advisory_lock(second, name) is True
    finally:
        advisory_unlock(first, name)
        advisory_unlock(second, name)
        first.close()
        second.close()


def test_ensure_schema_serializes_concurrent_alembic_calls(postgres_registry, monkeypatch):
    from normalization_agent.storage import db as normalization_db
    from normalization_agent.storage import migrations

    original = migrations.migrate
    active = 0
    peak = 0
    guard = threading.Lock()

    def measured(target):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        original(target)
        with guard:
            active -= 1

    monkeypatch.setattr(migrations, "migrate", measured)
    normalization_db.SCHEMA_READY.clear()
    outcomes = _parallel(lambda _: normalization_db.ensure_schema())
    assert all(item["ok"] for item in outcomes), outcomes
    assert peak == 1


def test_parallel_case_slots_are_not_lost(postgres_registry):
    from normalization_agent.services.cases import fill_form, get_case, start_case
    from tests.test_normalization import RAW

    case = start_case("test.auth", RAW)
    outcomes = _parallel(lambda index: fill_form(
        case["case_id"],
        reason=f"reason-{index}" if index % 2 == 0 else None,
        limitations=f"limit-{index}" if index % 2 else None,
        unused_capture_reasons={"token": f"explanation-{index}"} if index == WORKERS - 1 else None,
    ))
    assert all(item["ok"] and item["result"]["ok"] for item in outcomes), outcomes
    stored = get_case(case["case_id"])
    assert stored["form"]["reason"]
    assert stored["form"]["limitations"]
    assert stored["form"]["unused_capture_reasons"] == {"token": f"explanation-{WORKERS - 1}"}


def test_concurrent_draft_swap_has_one_optimistic_winner(postgres_registry):
    from normalization_agent.domain.models.registry import FieldDefinition
    from normalization_agent.services.cases import attach_draft, get_case, start_case
    from normalization_agent.storage.drafts import save_draft
    from tests.test_normalization import RAW, runtime_snapshot

    _, snapshot = runtime_snapshot()
    extended = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="parallel_extra", description="Parallel extra", type="string"),
        ],
    }).identified()
    drafts = [
        save_draft(snapshot, base_release=0, parser_release=0)["draft_id"],
        save_draft(extended, base_release=0, parser_release=0)["draft_id"],
    ]
    case = start_case("test.auth", RAW)
    outcomes = _parallel(lambda index: attach_draft(
        case["case_id"],
        drafts[index % 2],
        expected_draft_id=None,
        check_draft_unchanged=True,
    ))
    assert all(item["ok"] for item in outcomes), outcomes
    results = [item["result"] for item in outcomes]
    assert sum(result["ok"] for result in results) == 1
    assert {result["error"] for result in results if not result["ok"]} == {"case_draft_changed"}
    assert get_case(case["case_id"])["form"]["draft_id"] in drafts


def test_parallel_submit_has_one_winner(postgres_registry):
    from normalization_agent.services.cases import (
        build_result,
        fill_form,
        get_case,
        mark_submitted,
        start_case,
    )
    from tests.test_normalization import RAW

    case = start_case("test.auth", RAW)
    filled = fill_form(case["case_id"], reason="parallel submit")["case"]
    result = build_result(filled)
    outcomes = _parallel(lambda _: mark_submitted(case["case_id"], result))
    assert all(item["ok"] for item in outcomes), outcomes
    results = [item["result"] for item in outcomes]
    assert sum(result["ok"] for result in results) == 1
    assert {result["error"] for result in results if not result["ok"]} == {"case_already_submitted"}
    assert get_case(case["case_id"])["status"] == "submitted"


def test_submit_rechecks_expected_draft_under_lock(postgres_registry):
    from normalization_agent.domain.models.registry import FieldDefinition
    from normalization_agent.services.cases import (
        attach_draft,
        build_result,
        fill_form,
        get_case,
        mark_submitted,
        start_case,
    )
    from normalization_agent.storage.drafts import save_draft
    from tests.test_normalization import RAW, runtime_snapshot

    _, snapshot = runtime_snapshot()
    extended = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="submit_extra", description="Submit extra", type="string"),
        ],
    }).identified()
    first = save_draft(snapshot, base_release=0, parser_release=0)["draft_id"]
    second = save_draft(extended, base_release=0, parser_release=0)["draft_id"]
    case = start_case("test.auth", RAW)
    attach_draft(case["case_id"], first)
    filled = fill_form(case["case_id"], reason="guarded submit")["case"]
    result = build_result(filled)
    attach_draft(case["case_id"], second)
    rejected = mark_submitted(
        case["case_id"], result, expected_draft_id=first, check_draft_unchanged=True,
    )
    assert rejected["ok"] is False
    assert rejected["error"] == "case_draft_changed"
    assert rejected["expected_draft_id"] == first
    assert rejected["actual_draft_id"] == second
    stored = get_case(case["case_id"])
    assert stored["status"] == "open"
    assert stored["form"]["draft_id"] == second
