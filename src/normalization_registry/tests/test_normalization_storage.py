from normalization_registry.runtime import normalize
from normalization_registry.tests.test_normalization import RAW, runtime_snapshot


def test_normalization_release_lifecycle_is_separate_from_parser(postgres_registry):
    from normalization_registry import storage as normalization_storage

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    saved = normalization_storage.save_draft(normalization_snapshot, parser_release=parser_snapshot.version)
    assert saved["base_release"] == 0
    published = normalization_storage.publish_draft(saved["draft_id"], parser_snapshot=parser_snapshot)
    assert published["ok"] is True
    assert published["version"] == 1

    active = normalization_storage.load_active()
    assert active.version == 1
    assert active.content_hash() == normalization_snapshot.content_hash()
    assert normalize(parser_snapshot, active, "test.auth", RAW).ok is True
    assert postgres_registry.load_active().version == 0
    assert postgres_registry.counts()["release"] == 0

    changed_parser = parser_snapshot.model_copy(update={"version": 1})
    second = normalization_storage.save_draft(normalization_snapshot, parser_release=0)
    stale = normalization_storage.publish_draft(second["draft_id"], parser_snapshot=changed_parser)
    assert stale["ok"] is False
    assert stale["error"] == "stale_parser_release"
    assert normalization_storage.load_active().version == 1


def test_component_binding_survives_draft_publish_and_reload(postgres_registry):
    from normalization_registry import storage as normalization_storage
    from normalization_registry.schemas import ComponentBinding, NormalizationComponent

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    component = NormalizationComponent(
        name="generic_event_context",
        description="Текст события и порт источника",
        inputs=[
            {"name": "event", "description": "Текст события", "type": "string"},
            {"name": "port", "description": "Порт источника", "type": "integer"},
        ],
        rules=[
            {"name": "event_value", "field": "event", "kind": "capture", "source": "$.event"},
            {"name": "source_port_value", "field": "source_port", "kind": "capture", "source": "$.port"},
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
    saved = normalization_storage.save_draft(candidate, parser_release=parser_snapshot.version)
    published = normalization_storage.publish_draft(saved["draft_id"], parser_snapshot=parser_snapshot)
    assert published["ok"] is True
    active = normalization_storage.load_active()
    assert active.content_hash() == candidate.content_hash()
    assert active.normalization_components[0].component_hash == component.component_hash
    assert active.normalization_profiles[0].components[0].inputs["port"] == "$.port"
    assert normalize(parser_snapshot, active, "test.auth", RAW).normalized["source_port"] == 22


def test_normalization_storage_uses_distinct_tables(postgres_registry):
    from normalization_registry import storage as normalization_storage

    parser_tables = set(postgres_registry.Base.metadata.tables)
    normalization_tables = set(normalization_storage.Base.metadata.tables)
    assert parser_tables.isdisjoint(normalization_tables)
    assert normalization_tables == {
        "normalization_metadata",
        "normalization_releases",
        "normalization_drafts",
        "normalization_evidence",
        "normalization_research",
        "normalization_feedback",
        "normalization_dream_runs",
        "normalization_semantic_embeddings",
        "extraction_requirements",
    }
