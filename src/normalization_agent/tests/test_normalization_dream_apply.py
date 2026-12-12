import json

from langchain_core.messages import AIMessage

from normalization_agent.storage.db import Session, engine, session_scope
from normalization_agent.storage.models import NormalizationDraftRecord, NormalizationDreamRunRecord, NormalizationMetadataRecord, NormalizationReleaseRecord
from normalization_agent.agent.dream import run_dream
from normalization_agent.engine.normalize import normalize
from normalization_agent.storage.releases import load_active
from normalization_agent.storage.drafts import save_draft
from normalization_agent.services.publication import publish_draft
from tests.test_normalization import RAW, runtime_snapshot


class FakeLocalizationModel:
    def __init__(self):
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        if "Discovery stage" in messages[0].content:
            return AIMessage(content=json.dumps({"summary": "No additional issues", "findings": []}))
        targets = json.loads(messages[1].content)
        language = "ru" if "into Russian" in messages[0].content else "en"
        translations = {
            identifier: ("Русское описание" if language == "ru" else "English description")
            for identifier in targets
        }
        return AIMessage(content=json.dumps({"translations": translations}, ensure_ascii=False))


def publish_initial(parser_snapshot, snapshot):
    saved = save_draft(snapshot, parser_release=parser_snapshot.version)
    assert publish_draft(saved["draft_id"], parser_snapshot)["ok"] is True


def test_dream_compacts_localizes_replays_and_second_run_is_noop(postgres_registry):
    parser_snapshot, snapshot = runtime_snapshot()
    lookup = snapshot.lookups[0]
    transform = snapshot.transforms[0]
    transform_copy = transform.model_copy(update={
        "name": "transform_copy",
        "positive_examples": [transform.positive_examples[0].model_copy(update={"input": "0", "expected": 0})],
    })
    snapshot = snapshot.model_copy(update={
        "lookups": [*snapshot.lookups, lookup.model_copy(update={"name": "lookup_copy"})],
        "transforms": [*snapshot.transforms, transform_copy],
    }).identified()
    publish_initial(parser_snapshot, snapshot)
    snapshot = load_active()
    before = normalize(parser_snapshot, snapshot, "test.auth", RAW)
    model = FakeLocalizationModel()

    applied = run_dream(parser_snapshot, snapshot, apply=True, localization_model=model)
    assert applied["application"]["publication"]["ok"] is True, applied["application"]["publication"]
    assert applied["application"]["ok"] is True, applied["application"]
    assert applied["application"]["compaction"]["count"] == 2
    assert applied["application"]["publication"]["version"] == 2
    assert applied["application"]["equivalence"]["checks"] >= 1
    assert applied["application"]["localization"]["research"] == 0
    assert applied["application"]["draft_cleanup"]["deleted"] >= 1
    active = load_active()
    assert [item.name for item in active.lookups] == ["auth_result_words"]
    assert [item.name for item in active.transforms] == ["to_integer"]
    assert {case.input for case in active.transforms[0].positive_examples} == {"22", "0"}
    assert active.normalization_fields[0].description == "Русское описание"
    assert active.normalization_fields[0].description_en == snapshot.normalization_fields[0].description
    after = normalize(parser_snapshot, active, "test.auth", RAW)
    assert after.normalized == before.normalized
    assert after.captures == before.captures

    calls = model.calls
    repeated = run_dream(parser_snapshot, active, apply=True, localization_model=model)
    assert repeated["application"]["ok"] is True
    assert repeated["application"]["publication"]["status"] == "unchanged"
    assert repeated["application"]["compaction"]["status"] == "unchanged"
    assert repeated["application"]["localization"]["status"] == "unchanged"
    assert repeated["application"]["draft_cleanup"]["deleted"] == 0
    assert model.calls == calls
    assert load_active().version == 2
    with Session(engine()) as session:
        from sqlalchemy import select
        runs = session.scalars(select(NormalizationDreamRunRecord)).all()
        assert len(runs) == 2
        assert all(item.status == "passed" for item in runs)


def test_dream_refreshes_stale_parser_pins_only_with_passing_replay(postgres_registry):
    parser_snapshot, snapshot = runtime_snapshot()
    publish_initial(parser_snapshot, snapshot)
    snapshot = load_active()
    changed_parser = parser_snapshot.model_copy(update={"version": 1})
    model = FakeLocalizationModel()
    applied = run_dream(changed_parser, snapshot, apply=True, localization_model=model)
    assert applied["application"]["equivalence"]["ok"] is True, applied["application"]["equivalence"]
    assert applied["application"]["ok"] is True, applied["application"]
    assert applied["application"]["compaction"]["refreshed_profiles"] == ["test.auth"]
    active = load_active()
    profile = active.normalization_profiles[0]
    assert profile.parser_release == 1
    assert normalize(changed_parser, active, "test.auth", RAW).normalized["outcome"] == "success"


def test_dream_does_not_publish_when_replay_or_validation_fails(postgres_registry):
    parser_snapshot, snapshot = runtime_snapshot()
    profile = snapshot.normalization_profiles[0]
    broken = profile.model_copy(update={
        "evidence": [profile.evidence[0].model_copy(update={"expected": {"event": "wrong"}})],
    })
    candidate = snapshot.model_copy(update={"normalization_profiles": [broken]})
    saved = save_draft(candidate, parser_release=parser_snapshot.version)
    with session_scope() as session:
        draft = session.get(NormalizationDraftRecord, saved["draft_id"])
        draft.status = "published"
        draft.report = {"version": 1, "ok": True}
    with session_scope() as session:
        session.add(NormalizationReleaseRecord(
            version=1,
            content_hash=candidate.content_hash(),
            payload=candidate.model_copy(update={"version": 1}).model_dump(mode="json"),
            parser_release=0,
            created_at="2026-01-01T00:00:00+00:00",
        ))
        session.get(NormalizationMetadataRecord, "active_release").value = "1"

    from normalization_agent.storage.feedback import list_feedback, report_feedback
    feedback = report_feedback("unsupported_transform", "timestamp transform is missing")
    applied = run_dream(parser_snapshot, candidate, apply=True, localization_model=FakeLocalizationModel())
    assert applied["application"]["ok"] is False
    assert load_active().content_hash() == candidate.content_hash()
    assert any(item["id"] == feedback["id"] for item in list_feedback("open"))


def test_dream_localizes_research_response_and_preserves_original(postgres_registry):
    from normalization_agent.storage.research import finish_research, get_research, start_research
    from normalization_agent.services.runtime import NormalizationService

    parser_snapshot, snapshot = runtime_snapshot()
    service = NormalizationService(parser_snapshot, snapshot)
    evidence = service.ingest("test.auth", RAW)["evidence"]
    started = start_research(evidence, "Build profile", snapshot.version)
    finish_research(started["research_id"], {
        "ok": True,
        "text": "Reused the outcome field; all golden cases passed.",
        "model_metrics": {},
    })
    model = FakeLocalizationModel()
    applied = run_dream(parser_snapshot, snapshot, apply=True, localization_model=model)
    assert applied["application"]["ok"] is True
    assert applied["application"]["localization"]["research"] == 1
    stored = get_research(started["research_id"])
    assert stored["response"]["text"] == "Reused the outcome field; all golden cases passed."
    assert stored["response_ru"]["text"] == "Русское описание"
    assert stored["response_ru"]["source_text"] == stored["response"]["text"]

    calls = model.calls
    snapshot = load_active()
    repeated = run_dream(parser_snapshot, snapshot, apply=True, localization_model=model)
    assert repeated["application"]["localization"]["research"] == 0
    assert model.calls == calls


def test_dream_skips_discovery_for_deterministic_semantic_candidate(postgres_registry):
    from tests.test_normalization_maintenance import drift_snapshots
    parser_snapshot, snapshot = drift_snapshots()
    model = FakeLocalizationModel()
    applied = run_dream(parser_snapshot, snapshot, apply=True, localization_model=model)
    assert applied["summary"]["semantic_drift"] == 1
    assert applied["application"]["discovery"]["status"] == "skipped_no_discovery_requested"
    assert applied["application"]["discovery"]["model_calls"] == 0
    assert applied["application"]["discovery"]["total_tokens"] == 0
