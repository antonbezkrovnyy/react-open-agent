import pytest

from normalization_agent.engine.normalize import normalize
from tests.test_normalization import RAW, runtime_snapshot


@pytest.mark.baseline
def test_normalization_release_lifecycle_is_separate_from_parser(postgres_registry):
    from normalization_agent.storage.releases import load_active
    from normalization_agent.storage.drafts import save_draft
    from normalization_agent.services.publication import publish_draft

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    saved = save_draft(normalization_snapshot, parser_release=parser_snapshot.version)
    assert saved["base_release"] == 0
    published = publish_draft(saved["draft_id"], parser_snapshot=parser_snapshot)
    assert published["ok"] is True
    assert published["version"] == 1

    active = load_active()
    assert active.version == 1
    assert active.content_hash() == normalization_snapshot.content_hash()
    assert normalize(parser_snapshot, active, "test.auth", RAW).ok is True
    assert postgres_registry.load_active().version == 0
    assert postgres_registry.counts()["release"] == 0

    changed_parser = parser_snapshot.model_copy(update={"version": 1})
    second = save_draft(normalization_snapshot, parser_release=0)
    stale = publish_draft(second["draft_id"], parser_snapshot=changed_parser)
    assert stale["ok"] is False
    assert stale["error"] == "stale_parser_release"
    assert load_active().version == 1


def test_component_binding_survives_draft_publish_and_reload(postgres_registry):
    from normalization_agent.storage.releases import load_active
    from normalization_agent.storage.drafts import save_draft
    from normalization_agent.services.publication import publish_draft
    from normalization_agent.domain.models.registry import ComponentBinding, NormalizationComponent

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    component = NormalizationComponent(
        name="generic_event_context",
        description="Текст события и порт источника",
        inputs=["event", "port"],
        rules=[
            {"name": "event_value", "field": "event", "source": "capture:$.event"},
            {"name": "source_port_value", "field": "source_port", "source": "capture:$.port"},
        ],
    ).identified()
    profile = normalization_snapshot.normalization_profiles[0]
    profile = profile.model_copy(update={
        "rules": [rule for rule in profile.rules if rule.field not in {"event", "source_port"}],
        "components": [ComponentBinding(
            name="generic_event_context",
            component=component.name,
            component_hash=component.component_hash,
            inputs={"event": "$.event", "port": "$.port"},
        )],
    })
    candidate = normalization_snapshot.model_copy(update={
        "normalization_components": [component],
        "normalization_profiles": [profile],
    })
    saved = save_draft(candidate, parser_release=parser_snapshot.version)
    published = publish_draft(saved["draft_id"], parser_snapshot=parser_snapshot)
    assert published["ok"] is True
    active = load_active()
    assert active.content_hash() == candidate.content_hash()
    assert active.normalization_components[0].component_hash == component.component_hash
    assert active.normalization_profiles[0].components[0].inputs["port"] == "$.port"
    assert normalize(parser_snapshot, active, "test.auth", RAW).normalized["source_port"] == 22


def test_missing_rows_raise_catalog_codes_not_attribute_error(postgres_registry):
    """Crash-пути, найденные pyright: отсутствующая запись — честный код каталога,
    не AttributeError на None (инварианты storage читаются без порчи типа)."""
    from sqlalchemy import delete

    from normalization_agent.storage.db import session_scope
    from normalization_agent.storage.drafts import reject_draft, save_draft
    from normalization_agent.storage.localization import set_response_ru
    from normalization_agent.storage.models import NormalizationMetadataRecord

    _, normalization_snapshot = runtime_snapshot()
    with pytest.raises(RuntimeError, match="normalization_draft_not_found"):
        reject_draft("0" * 64, "rejected", {"error": "manual"})
    with pytest.raises(RuntimeError, match="normalization_research_not_found"):
        with session_scope() as session:
            set_response_ru(session, 999999, "перевод", "source", None)
    # metadata active_release сеется миграцией; отсутствие строки — сломанный инвариант, эмулируем порчу
    with session_scope() as session:
        session.execute(delete(NormalizationMetadataRecord))
    with pytest.raises(RuntimeError, match="normalization_active_release_metadata_missing"):
        save_draft(normalization_snapshot, parser_release=1)


def test_normalization_storage_uses_distinct_tables(postgres_registry):
    from normalization_agent.storage.models import Base

    parser_tables = set(postgres_registry.Base.metadata.tables)
    normalization_tables = set(Base.metadata.tables)
    assert parser_tables.isdisjoint(normalization_tables)
    assert normalization_tables == {
        "normalization_metadata",
        "normalization_releases",
        "normalization_drafts",
        "normalization_evidence",
        "normalization_research",
        "normalization_feedback",
        "normalization_dream_runs",
        "normalization_dream_artifacts",
        "normalization_ingestion_outbox",
        "normalization_semantic_embeddings",
        "normalization_traces",
        "normalization_analysis_runs",
        "normalization_analysis_findings",
        "normalization_cases",
        "extraction_requirements",
        "normalization_transformation_requirements",
    }
