import pytest

from tests.examples.cisco_registry import build_cisco_snapshot, publish_cisco
from parser_agent.engine import build_snapshot, dispatch, ensure_near_miss_evidence, execute_parser, validate_snapshot
from parser_agent.domain import Composite


@pytest.mark.acceptance
def test_cisco_has_three_groups_five_variants_and_full_coverage():
    snapshot = build_cisco_snapshot()
    assert len(snapshot.atoms) == 13
    assert len(snapshot.literals) == 30  # ASA_APP + лексикон tree-статики
    assert len(snapshot.composites) == 7
    assert len(snapshot.parsers) == 11
    assert {parser.family for parser in snapshot.parsers} == {"cisco.106023", "cisco.106100", "ipssi"}
    remainder = next(item for item in snapshot.atoms if item.name == "REMAINDER")
    assert remainder.positive_examples == ["%ASA-4-106023: Deny"]
    assert {parser.parser_id: len(parser.evidence) for parser in snapshot.parsers} == {
        "cisco.106023.icmp.asa_host": 8,
        "cisco.106023.icmp.asa_hostless": 40,
        "cisco.106023.icmp.pix_host": 22,
        "cisco.106023.numbered.asa_hostless": 2,
        "cisco.106023.ports.asa_host": 10,
        "cisco.106023.ports.asa_hostless": 903,
        "cisco.106023.ports.pix_host": 744,
        "cisco.106100.first_hit.asa_host": 24,
        "cisco.106100.interval.asa_host": 2,
        "cisco.106100.interval.asa_hostless": 4,
        "ipssi.kv": 4,
    }
    report = validate_snapshot(snapshot)
    assert report["ok"] is True
    assert report["issues"] == []
    assert report["evidence"] == 1763
    assert all(scope["ok"] for scope in report["scopes"].values())


@pytest.mark.acceptance
def test_release_is_loaded_in_a_new_process_without_revisions(postgres_registry):
    first = publish_cisco()
    assert first["ok"] is True
    assert first["version"] == 1
    snapshot = postgres_registry.load_active()
    assert snapshot.version == 1
    assert postgres_registry.counts() == {
        "release": 1, "literals": 30, "atoms": 13, "composites": 7, "parsers": 11,
        "families": 3, "semantic_embeddings": 0, "open_feedback": 0, "blocking_feedback": 0,
    }
    assert all(not hasattr(item, "revision") for item in [*snapshot.atoms, *snapshot.composites, *snapshot.parsers])
    assert publish_cisco()["version"] == 1
    assert postgres_registry.load_active().version == 1


@pytest.mark.acceptance
def test_safe_atom_extension_changes_one_registry_release(postgres_registry):
    assert publish_cisco()["version"] == 1
    active = postgres_registry.load_active()
    previous = next(item for item in active.atoms if item.name == "IP_TOKEN")
    extension = previous.model_copy(update={
        "pattern": rf"(?:{previous.pattern})|(?:[0-9A-Fa-f]*:){{2,}}[0-9A-Fa-f:.]+(?:%[A-Za-z0-9_.-]+)?",
        "positive_examples": [*previous.positive_examples, "fe80::1%eth0"],
    })
    draft = build_snapshot(active, atoms=[extension])
    assert len(draft.parsers) == 11
    saved = postgres_registry.save_draft(draft)
    published = postgres_registry.publish_draft(saved["draft_id"])
    assert published["ok"] is True
    assert published["version"] == 2
    assert published["evidence"] == 1763
    current = postgres_registry.load_active()
    assert next(item for item in current.atoms if item.name == "IP_TOKEN").id != previous.id


@pytest.mark.acceptance
def test_incompatible_atom_change_cannot_replace_active_release(postgres_registry):
    assert publish_cisco()["version"] == 1
    active = postgres_registry.load_active()
    day = next(item for item in active.atoms if item.name == "SYSLOG_DAY")
    invalid = day.model_copy(update={"pattern": r"\d{3}"})
    saved = postgres_registry.save_draft(build_snapshot(active, atoms=[invalid]))
    result = postgres_registry.publish_draft(saved["draft_id"])
    assert result["ok"] is False
    assert result["issues"]
    assert postgres_registry.load_active().version == 1


@pytest.mark.acceptance
def test_parser_evidence_survives_replacement_and_release_history(postgres_registry):
    from parser_agent.domain import EvidenceCase
    assert publish_cisco()["version"] == 1
    active = postgres_registry.load_active()
    parser = next(item for item in active.parsers if item.parser_id == "cisco.106023.ports.asa_hostless")
    replacement = parser.model_copy(update={
        "evidence": [EvidenceCase(
            raw=parser.evidence[0].raw.replace("13.253.52.235", "203.0.113.10"),
            expected={**parser.evidence[0].expected, "src_ip": "203.0.113.10"},
        )],
    })
    merged = build_snapshot(active, parsers=[replacement])
    current = next(item for item in merged.parsers if item.parser_id == parser.parser_id)
    assert len(current.evidence) == len(parser.evidence) + 1
    saved = postgres_registry.save_draft(merged)
    published = postgres_registry.publish_draft(saved["draft_id"])
    assert published["ok"] is True
    historical = postgres_registry.with_evidence_history(postgres_registry.load_active())
    restored = next(item for item in historical.parsers if item.parser_id == parser.parser_id)
    assert len(restored.evidence) == len(parser.evidence) + 1


def test_corrected_negative_is_not_resurrected_by_release_history(postgres_registry):
    from parser_agent.domain import EvidenceCase, Literal, ParserDefinition, make_layer

    literal = Literal(
        name="VALUE",
        values=["allowed"],
        description="Accepted value",
        negative_examples=["denied", "other"],
    )
    composite = Composite(
        name="ROOT",
        pattern="%{VALUE:value}",
        description="Root value",
        positive_examples=["allowed"],
        negative_examples=["denied", "other"],
    )
    parser = ParserDefinition(
        parser_id="test.value",
        family="test",
        layers=[make_layer(id="root", kind="pattern", composite="ROOT")],
        required_fields=["value"],
        evidence=[EvidenceCase(raw="allowed", expected={"value": "allowed"})],
        negative_evidence=["denied"],
        description="Value parser",
    )
    initial = build_snapshot(literals=[literal], composites=[composite], parsers=[parser])
    saved = postgres_registry.save_draft(initial)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1

    active = postgres_registry.load_active()
    revised_literal = active.literals[0].model_copy(update={
        "values": ["allowed", "denied"],
        "negative_examples": ["other"],
    })
    revised_composite = active.composites[0].model_copy(update={
        "positive_examples": ["allowed", "denied"],
        "negative_examples": ["other"],
    })
    revised_parser = active.parsers[0].model_copy(update={
        "evidence": [EvidenceCase(raw="denied", expected={"value": "denied"})],
        "negative_evidence": ["other"],
    })
    candidate = build_snapshot(
        active,
        literals=[revised_literal],
        composites=[revised_composite],
        parsers=[revised_parser],
    )
    saved = postgres_registry.save_draft(candidate)
    published = postgres_registry.publish_draft(saved["draft_id"])
    assert published["ok"] is True, published

    current = postgres_registry.load_active().parsers[0]
    assert current.negative_evidence == ["other"]
    assert {case.raw for case in current.evidence} == {"allowed", "denied"}
    assert execute_parser(postgres_registry.load_active(), current, "denied")["ok"] is True


@pytest.mark.acceptance
def test_empty_expected_is_derived_and_filled_never_rewritten():
    from parser_agent.domain import EvidenceCase
    snapshot = build_cisco_snapshot()
    parser = next(item for item in snapshot.parsers if item.parser_id == "cisco.106023.ports.asa_hostless")
    pinned = parser.evidence[0]
    new_raw = pinned.raw.replace("13.253.52.235", "203.0.113.11")
    assert execute_parser(snapshot, parser, new_raw)["ok"] is True
    revised = parser.model_copy(update={"evidence": [pinned, EvidenceCase(raw=new_raw, expected={})]})

    merged = build_snapshot(snapshot, parsers=[revised])
    current = next(item for item in merged.parsers if item.parser_id == parser.parser_id)

    derived = next(case for case in current.evidence if case.raw == new_raw)
    result = execute_parser(snapshot, parser, new_raw)
    assert derived.expected == {name: result["captures"][name] for name in parser.required_fields}
    # Непустой expected не переписывается: evidence пинит поведение, а не пересказывает прогон.
    assert next(case for case in current.evidence if case.raw == pinned.raw).expected == pinned.expected


@pytest.mark.acceptance
def test_near_miss_enrichment_is_idempotent():
    snapshot = build_cisco_snapshot()
    once = ensure_near_miss_evidence(snapshot)
    twice = ensure_near_miss_evidence(once)
    assert twice.content_hash() == once.content_hash()


def test_unknown_dependencies_and_cycles_are_rejected():
    with pytest.raises(ValueError, match="unknown_dependency"):
        build_snapshot(composites=[Composite(
            name="A", pattern="%{MISSING}", positive_examples=["x"], negative_examples=["y"],
        )])
    with pytest.raises(ValueError, match="dependency_cycle"):
        build_snapshot(composites=[
            Composite(name="A", pattern="%{B}", positive_examples=["x"], negative_examples=["y"]),
            Composite(name="B", pattern="%{A}", positive_examples=["x"], negative_examples=["y"]),
        ])


@pytest.mark.acceptance
def test_ambiguity_and_negative_evidence_block_publication(postgres_registry):
    assert publish_cisco()["version"] == 1
    active = postgres_registry.load_active()
    ports = next(item for item in active.parsers if item.parser_id == "cisco.106023.ports.asa_hostless")
    duplicate = ports.model_copy(update={
        "parser_id": "cisco.106023.duplicate",
        "evidence": [ports.evidence[0]],
    })
    result = validate_snapshot(build_snapshot(active, parsers=[duplicate]))
    assert result["ok"] is False
    assert any(issue["kind"] == "global_dispatch" for issue in result["issues"])
    invalid = ports.model_copy(update={"negative_evidence": [ports.evidence[0].raw]})
    saved = postgres_registry.save_draft(build_snapshot(active, parsers=[invalid]))
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is False
    assert postgres_registry.load_active().version == 1


@pytest.mark.acceptance
def test_kv_codec_and_required_fields_execute():
    snapshot = build_cisco_snapshot()
    parser = next(item for item in snapshot.parsers if item.parser_id == "ipssi.kv")
    result = execute_parser(snapshot, parser, parser.evidence[0].raw)
    assert result["ok"] is True
    assert result["captures"]["Protocol"] == "TCP"
    invalid = parser.model_copy(update={"required_fields": ["missing_field"]})
    assert execute_parser(snapshot, invalid, parser.evidence[0].raw)["error"] == "missing_required_fields:missing_field"


@pytest.mark.acceptance
def test_unknown_raw_is_not_silently_accepted():
    snapshot = build_cisco_snapshot()
    assert dispatch(snapshot, "totally unrelated")["status"] == "unknown"


@pytest.mark.acceptance
def test_parser_without_captures_is_rejected():
    from pydantic import ValidationError
    from parser_agent.domain import ParserDefinition
    snapshot = build_cisco_snapshot()
    parser = next(item for item in snapshot.parsers if item.parser_id.startswith("cisco.106023.ports"))
    payload = parser.model_dump(mode="json")
    payload["required_fields"] = []
    with pytest.raises(ValidationError):
        ParserDefinition.model_validate(payload)
    empty = Composite(
        name="EMPTY_CAPTURE", pattern="%{IP_TOKEN}",
        positive_examples=["10.0.0.1"], negative_examples=["not-ip"],
    )
    invalid = parser.model_copy(update={
        "parser_id": "test.empty_captures",
        "family": "test",
        "layers": [parser.layers[0].model_copy(update={"composite": "EMPTY_CAPTURE"})],
        "evidence": [parser.evidence[0].model_copy(update={"raw": "10.0.0.1"})],
    })
    candidate = build_snapshot(snapshot, composites=[empty], parsers=[invalid])
    result = execute_parser(candidate, invalid, "10.0.0.1")
    assert result["ok"] is False
    assert result["error"] == "empty_captures"
    assert validate_snapshot(candidate)["ok"] is False
