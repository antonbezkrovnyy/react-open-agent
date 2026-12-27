import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from normalization_agent.domain.models.registry import (
    FieldDefinition,
    NormalizationContext,
    NormalizationResult,
    NormalizationSnapshot,
    Provenance,
)
from normalization_agent.services.runtime import RuntimeNormalization
from parser_agent.domain.models.registry import RegistrySnapshot
from taxonomy_agent.domain.models.mapping import (
    MappingCondition,
    MappingDefinition,
    MappingEvidenceCase,
    MappingRule,
    TaxonomyObservation,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.observation import build_observation
from taxonomy_agent.reference import load_taxonomy
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy


PARSER_ID = "cisco.106100.first_hit.asa_host"
PARSER_DESCRIPTION = "Parser for semantic variant cisco.106100.first_hit.asa_host"
SEVERITY_IMPORTANCE = {
    "0": "high",
    "1": "high",
    "2": "high",
    "3": "medium",
    "4": "medium",
    "5": "low",
    "6": "low",
    "7": "info",
}


POSTGRES_TEST_FILES = {
    "test_analysis.py",
    "test_api.py",
    "test_durable_traces.py",
    "test_dream_runner.py",
    "test_factory_control_plane.py",
    "test_factory_event.py",
    "test_factory_iceberg.py",
    "test_factory_materialization.py",
    "test_factory_persistence.py",
    "test_factory_research.py",
    "test_factory_research_errors.py",
    "test_ingestion.py",
    "test_mp_artifacts.py",
    "test_runtime.py",
    "test_runtime_28.py",
    "test_semantic_storage.py",
    "test_storage.py",
    "test_traces.py",
}
NATIVE_TEST_FILES = {
    "test_factory.py",
    "test_factory_clickhouse.py",
    "test_factory_control_plane.py",
    "test_factory_event.py",
    "test_factory_iceberg.py",
    "test_factory_materialization.py",
    "test_factory_persistence.py",
    "test_factory_projection.py",
    "test_factory_research.py",
    "test_factory_research_errors.py",
    "test_factory_requirements.py",
}
TEST_DATABASE_NAME = re.compile(r"^parser_test(_gw\d+)?$")


def pytest_collection_modifyitems(items):
    for item in items:
        if (
            item.path.name in POSTGRES_TEST_FILES
            or "taxonomy_service" in item.fixturenames
            or "postgres_database" in item.fixturenames
        ):
            item.add_marker(pytest.mark.db)
        if item.path.name in NATIVE_TEST_FILES:
            item.add_marker(pytest.mark.native)


@pytest.fixture
def isolated_postgres_database():
    """Create and later drop only one unique former-SQLite test database."""
    from taxonomy_agent.storage.db import SCHEMA_READY, engine_for

    base = make_url(os.getenv(
        "PARSER_DATABASE_URL",
        "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test",
    ))
    if base.drivername != "postgresql+psycopg" or TEST_DATABASE_NAME.fullmatch(base.database or "") is None:
        pytest.fail("Taxonomy isolated tests require parser_test(_gwN) PostgreSQL")
    name = f"taxonomy_test_{uuid4().hex}"
    url = base.set(database=name).render_as_string(hide_password=False)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
        yield url
        engine_for(url).dispose()
        SCHEMA_READY.discard(url)
        with admin.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE "{name}"')
    finally:
        admin.dispose()


@pytest.fixture(autouse=True)
def isolate_taxonomy_mode(monkeypatch, request):
    """Keep ambient modes out of tests and route every registry consumer to isolated PostgreSQL."""
    monkeypatch.delenv("TAXONOMY_MODE", raising=False)
    monkeypatch.delenv("TAXONOMY_TARGET_MODE", raising=False)
    monkeypatch.setenv("TAXONOMY_REFERENCE", os.getenv("TAXONOMY_REFERENCE", "mp_siem_8.0"))
    if "postgres_database" in request.fixturenames:
        return
    if request.node.get_closest_marker("db") is not None:
        selected = request.getfixturevalue("isolated_postgres_database")
    else:
        selected = "postgresql+psycopg://unused:unused@127.0.0.1/unused"
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", selected)


@pytest.fixture(scope="session")
def taxonomy() -> TaxonomySnapshot:
    return load_taxonomy()


@pytest.fixture(scope="session")
def replay_data() -> dict:
    path = Path(__file__).parent / "fixtures" / "cisco_first_hit.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def normalization_result(replay_data: dict) -> NormalizationResult:
    return NormalizationResult(
        ok=True,
        parser_id=replay_data["parser_id"],
        raw=replay_data["raw"],
        context=NormalizationContext(),
        captures={},
        normalized=replay_data["normalized"],
        lineage=[Provenance.model_validate(item) for item in replay_data["lineage"]],
        unused_captures=replay_data["unused_captures"],
        errors=[],
        parser_trace=[],
    )


@pytest.fixture
def field_metadata(replay_data: dict) -> list[FieldDefinition]:
    return [FieldDefinition.model_validate(item) for item in replay_data["field_metadata"]]


@pytest.fixture
def observation(
    normalization_result: NormalizationResult,
    field_metadata: list[FieldDefinition],
) -> TaxonomyObservation:
    built = build_observation(
        normalization_result,
        parser_description=PARSER_DESCRIPTION,
        family="cisco.106100",
        parser_release=1,
        normalization_release=1,
        field_metadata=field_metadata,
    )
    assert built.ok, built.errors
    assert built.observation is not None
    return built.observation


def normalized_rule(
    source: str,
    target: str,
    *,
    value_map: dict[str, object] | None = None,
    condition: str | None = None,
    timezone: str | None = None,
) -> MappingRule:
    return MappingRule(
        source=source,
        target=target,
        source_kind="normalized_field",
        value_map=value_map,
        condition=MappingCondition(format=condition) if condition else None,
        timezone=timezone,
    )


def constant_rule(target: str, value: object) -> MappingRule:
    return MappingRule(source=None, target=target, constant=value, source_kind="constant")


def cisco_rules() -> list[MappingRule]:
    return [
        normalized_rule("event_timestamp", "time"),
        constant_rule("id", "mp_cisco_asa_syslog_acl_verdict"),
        constant_rule("event_src.vendor", "cisco"),
        normalized_rule("observer_app_marker", "event_src.title", value_map={"ASA": "asa", "PIX": "pix"}),
        constant_rule("event_src.category", "Firewall"),
        normalized_rule("event_action", "action", value_map={"deny": "deny", "allow": "allow"}),
        constant_rule("object", "connection"),
        constant_rule("status", "success"),
        normalized_rule("event_severity", "importance", value_map=SEVERITY_IMPORTANCE),
        constant_rule("category.generic", "Accounting"),
        constant_rule("category.high", "Network Accounting"),
        constant_rule("category.low", "Firewall Rules Usage"),
        constant_rule("subject", "rule"),
        normalized_rule("acl_name", "subject.name"),
        normalized_rule("source_ip", "src.ip"),
        normalized_rule("source_port", "src.port"),
        normalized_rule("destination_ip", "dst.ip"),
        normalized_rule("destination_port", "dst.port"),
        normalized_rule("observer_hostname", "event_src.ip", condition="ip"),
        normalized_rule("observer_hostname", "event_src.hostname", condition="hostname"),
        normalized_rule("network_protocol", "protocol"),
        normalized_rule("event_message_id", "msgid"),
        normalized_rule("acl_hit_count", "count.packets"),
        normalized_rule("source_interface", "interface"),
        normalized_rule("acl_hit_kind", "datafield1"),
        normalized_rule("acl_hit_first_hex", "datafield2"),
        normalized_rule("acl_hit_last_hex", "datafield3"),
        normalized_rule("destination_interface", "datafield4"),
        normalized_rule("syslog_priority", "numfield1"),
    ]


def expected_cisco_event() -> dict[str, object]:
    return {
        "time": "2023-02-12T10:00:30Z",
        "id": "mp_cisco_asa_syslog_acl_verdict",
        "event_src.vendor": "cisco",
        "event_src.title": "asa",
        "event_src.category": "Firewall",
        "action": "deny",
        "object": "connection",
        "status": "success",
        "importance": "medium",
        "category.generic": "Accounting",
        "category.high": "Network Accounting",
        "category.low": "Firewall Rules Usage",
        "subject": "rule",
        "subject.name": "CSM_FW_ACL_",
        "src.ip": "182.67.171.242",
        "src.port": 14015,
        "dst.ip": "215.75.79.189",
        "dst.port": 22,
        "event_src.ip": "10.11.200.67",
        "protocol": "tcp",
        "msgid": "106100",
        "count.packets": 1,
        "interface": "Outside",
        "datafield1": "first_hit",
        "datafield2": "0x6921d058",
        "datafield3": "0x00000000",
        "datafield4": "PUB_DMZ",
        "numfield1": 132,
    }


@pytest.fixture
def definition(observation: TaxonomyObservation) -> MappingDefinition:
    return MappingDefinition(
        parser_id=PARSER_ID,
        normalization_release=1,
        taxonomy="mp_siem_8.0",
        mappings=cisco_rules(),
        evidence=[MappingEvidenceCase(input=observation, expected_event=expected_cisco_event())],
        unused_normalized_reasons={
            "event_message": "The automatic body field is forbidden; the full message remains upstream as evidence.",
            "event_outcome": "Blocked is represented by action=deny; the firewall verdict itself succeeded.",
            "event_severity_name": "The numeric event_severity already determines importance without a second mapping.",
        },
    )


@pytest.fixture
def candidate(taxonomy: TaxonomySnapshot, definition: MappingDefinition) -> TaxonomySnapshot:
    return taxonomy.model_copy(update={
        "version": 0,
        "mappings": [definition],
        "content_hash": "",
    }).identified()


@pytest.fixture
def normalization_service(field_metadata: list[FieldDefinition]) -> RuntimeNormalization:
    return RuntimeNormalization(
        RegistrySnapshot(version=1),
        NormalizationSnapshot(version=1, normalization_fields=field_metadata),
    )


@pytest.fixture
def taxonomy_service(
    normalization_service: RuntimeNormalization,
) -> RuntimeMpTaxonomy:
    return RuntimeMpTaxonomy(
        normalization_service,
        taxonomy="mp_siem_8.0",
        embedding_model="test-embeddings",
        semantic_mode="lexical",
    )


@pytest.fixture
def replace_normalized() -> Callable[[TaxonomyObservation, str, object], TaxonomyObservation]:
    def replace(observation: TaxonomyObservation, name: str, value: object) -> TaxonomyObservation:
        fields = [item.model_copy(update={"value": value}) if item.name == name else item for item in observation.normalized]
        assert all(item.name != name or item.value == value for item in fields)
        return observation.model_copy(update={"normalized": fields})

    return replace
