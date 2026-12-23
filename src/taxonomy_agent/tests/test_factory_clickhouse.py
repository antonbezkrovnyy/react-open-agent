"""Real isolated ClickHouse schema and typed Core integration; requires an explicit test port."""

from datetime import datetime, timezone
import os
from uuid import UUID, uuid4

import clickhouse_connect
import pytest

from taxonomy_agent.domain.models.factory import FACTORY_CORE_SCHEMA_VERSION, FactoryCore
from taxonomy_agent.services.factory_core import CORE_COLUMNS, ClickHouseFactoryCore


pytestmark = [pytest.mark.db, pytest.mark.infra]
EXPECTED_TYPES = {
    "record_id": "UUID",
    "tenant_id": "String",
    "schema_version": "UInt8",
    "received_timestamp": "DateTime64(6, 'UTC')",
    "raw_reference": "String",
    "event_timestamp": "Nullable(DateTime64(6, 'UTC'))",
    "event_type": "Array(String)",
    "event_modules": "Array(String)",
    "event_severity": "Nullable(Enum8('debug' = 1, 'info' = 2, 'warning' = 3, 'error' = 4, 'critical' = 5))",
    "message": "Nullable(String)",
}


def test_clickhouse_core_schema_types_and_tenant_reads():
    port = os.getenv("FACTORY_TEST_CLICKHOUSE_PORT", "")
    if not port:
        pytest.skip("FACTORY_TEST_CLICKHOUSE_PORT must point to an isolated ClickHouse HTTP endpoint")
    database = f"factory_test_{uuid4().hex}"
    settings = {
        "host": os.getenv("FACTORY_TEST_CLICKHOUSE_HOST", "127.0.0.1"),
        "port": int(port),
        "username": os.getenv("FACTORY_TEST_CLICKHOUSE_USER", "default"),
        "password": os.getenv("FACTORY_TEST_CLICKHOUSE_PASSWORD", "factory-local-only"),
    }
    client = ClickHouseFactoryCore(database=database, **settings)
    admin = clickhouse_connect.get_client(
        host=settings["host"],
        port=settings["port"],
        username=settings["username"],
        password=settings["password"],
        database="default",
    )
    tenant_uuid = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    first = FactoryCore(
        record_id=uuid4(),
        tenant_id=tenant_uuid,
        schema_version=FACTORY_CORE_SCHEMA_VERSION,
        received_timestamp=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        raw_reference="opaque://null-time",
        event_timestamp=None,
        event_type=[],
        event_modules=[],
        event_severity=None,
        message=None,
    )
    second = FactoryCore(
        record_id=uuid4(),
        tenant_id="string-tenant",
        schema_version=FACTORY_CORE_SCHEMA_VERSION,
        received_timestamp=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        raw_reference="opaque://multi-type",
        event_timestamp=datetime(2026, 1, 1, 23, 0, tzinfo=timezone.utc),
        event_type=["backup", "configuration_change"],
        event_modules=["origin_v1", "subject_v1"],
        event_severity="warning",
        message="Backup completed",
    )
    try:
        client.insert(first)
        client.insert(second)
        assert [item.model_dump(mode="json") for item in client.read(tenant_uuid, first.record_id)] == [
            first.model_dump(mode="json"),
        ]
        assert [item.model_dump(mode="json") for item in client.read("string-tenant", second.record_id)] == [
            second.model_dump(mode="json"),
        ]
        assert client.read("other-tenant", first.record_id) == []
        assert client.read(str(tenant_uuid), second.record_id) == []

        described = admin.query(f"DESCRIBE TABLE {database}.core")
        assert tuple(row[0] for row in described.result_rows) == CORE_COLUMNS
        assert {row[0]: row[1] for row in described.result_rows} == EXPECTED_TYPES
        create = admin.query(f"SHOW CREATE TABLE {database}.core").result_rows[0][0]
        assert "ORDER BY (tenant_id, record_id)" in create
        assert "PARTITION BY" not in create
        assert "TTL" not in create
        assert "PROJECTION" not in create
        assert "INDEX" not in create
    finally:
        admin.command(f"DROP DATABASE IF EXISTS {database}")
        client.close()
        admin.close()
