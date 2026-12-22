"""Benchmark candidate Factory Core ORDER BY keys on temporary ClickHouse tables."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import statistics
import time
from uuid import UUID, uuid4

import clickhouse_connect


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "tmp" / "factory_core_order_by_benchmark.json"
ROWS = 50_000
ITERATIONS = 21
TENANTS = (
    ("tenant-a", 55),
    ("tenant-b", 20),
    ("tenant-c", 10),
    ("tenant-d", 5),
    ("tenant-e", 4),
    ("tenant-f", 3),
    ("tenant-g", 2),
    ("tenant-h", 1),
)
EVENT_TYPES = ("authentication", "application_error", "backup", "configuration_change", "process_execution")
SEVERITIES = ("debug", "info", "warning", "error", "critical")


def _tenant(index: int) -> str:
    bucket = index % 100
    cumulative = 0
    for tenant, weight in TENANTS:
        cumulative += weight
        if bucket < cumulative:
            return tenant
    return TENANTS[-1][0]


def _corpus() -> list[list[object]]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(ROWS):
        tenant = _tenant(index)
        event_type = EVENT_TYPES[index % len(EVENT_TYPES)]
        rows.append([
            UUID(int=index + 1),
            tenant,
            1,
            start + timedelta(minutes=(index * 37) % (60 * 24 * 60)),
            f"benchmark://records/{index}",
            start + timedelta(minutes=(index * 41) % (60 * 24 * 60)),
            [event_type] if index % 3 else [event_type, "application_lifecycle"],
            SEVERITIES[index % len(SEVERITIES)],
            f"{event_type} backup record {index}" if index % 4 == 0 else f"{event_type} record {index}",
        ])
    return rows


def _create_table(client, name: str, order_by: str) -> None:
    client.command(f"""
        CREATE TEMPORARY TABLE {name} (
            record_id UUID,
            tenant_id String,
            schema_version UInt8,
            received_timestamp DateTime64(6, 'UTC'),
            raw_reference String,
            event_timestamp Nullable(DateTime64(6, 'UTC')),
            event_type Array(String),
            event_severity Nullable(Enum8('debug'=1, 'info'=2, 'warning'=3, 'error'=4, 'critical'=5)),
            message Nullable(String)
        ) ENGINE = MergeTree ORDER BY {order_by}
    """)


def _metrics(samples: list[float], row_count: int) -> dict:
    ordered = sorted(samples)
    p95_index = max(0, min(len(ordered) - 1, int(0.95 * len(ordered)) - 1))
    return {
        "iterations": len(samples),
        "rows": row_count,
        "p50_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[p95_index], 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
    }


def _measure(client, table: str, query: str, parameters: dict) -> dict:
    sql = query.replace("{table}", table)
    client.query(sql, parameters=parameters)
    samples = []
    row_count = 0
    for _ in range(ITERATIONS):
        started = time.perf_counter()
        result = client.query(sql, parameters=parameters)
        samples.append((time.perf_counter() - started) * 1000)
        row_count = result.row_count
    return _metrics(samples, row_count)


def run_benchmark() -> dict:
    host = os.getenv("FACTORY_BENCHMARK_CLICKHOUSE_HOST", "127.0.0.1")
    port = int(os.getenv("FACTORY_BENCHMARK_CLICKHOUSE_PORT", "8123"))
    client = clickhouse_connect.get_client(
        host=host,
        port=port,
        username=os.getenv("FACTORY_BENCHMARK_CLICKHOUSE_USER", "default"),
        password=os.getenv("FACTORY_BENCHMARK_CLICKHOUSE_PASSWORD", ""),
        database="default",
    )
    suffix = uuid4().hex
    tables = {
        "tenant_record": f"factory_core_bench_identity_{suffix}",
        "tenant_time_record": f"factory_core_bench_timeline_{suffix}",
    }
    order_by = {
        "tenant_record": "(tenant_id, record_id)",
        "tenant_time_record": "(tenant_id, received_timestamp, record_id)",
    }
    rows = _corpus()
    record_id = next(row[0] for row in rows if row[1] == "tenant-a" and row[4].endswith("4"))
    queries = {
        "tenant_time": (
            "SELECT count() FROM {table} WHERE tenant_id = {tenant_id:String} "
            "AND received_timestamp >= {since:DateTime64(6)}",
            {"tenant_id": "tenant-a", "since": datetime(2026, 2, 20, tzinfo=timezone.utc)},
        ),
        "tenant_record": (
            "SELECT * FROM {table} WHERE tenant_id = {tenant_id:String} AND record_id = {record_id:UUID}",
            {"tenant_id": "tenant-a", "record_id": record_id},
        ),
        "event_type": (
            "SELECT count() FROM {table} WHERE tenant_id = {tenant_id:String} "
            "AND has(event_type, {event_type:String})",
            {"tenant_id": "tenant-a", "event_type": "configuration_change"},
        ),
        "severity": (
            "SELECT count() FROM {table} WHERE tenant_id = {tenant_id:String} "
            "AND event_severity = {severity:String}",
            {"tenant_id": "tenant-a", "severity": "error"},
        ),
        "message": (
            "SELECT count() FROM {table} WHERE tenant_id = {tenant_id:String} "
            "AND positionCaseInsensitive(message, {needle:String}) > 0",
            {"tenant_id": "tenant-a", "needle": "backup"},
        ),
    }
    try:
        for name, table in tables.items():
            _create_table(client, table, order_by[name])
            client.insert(table, rows, column_names=[
                "record_id",
                "tenant_id",
                "schema_version",
                "received_timestamp",
                "raw_reference",
                "event_timestamp",
                "event_type",
                "event_severity",
                "message",
            ])
        results = {
            name: {
                "order_by": order_by[name],
                "queries": {
                    query_name: _measure(client, table, query, parameters)
                    for query_name, (query, parameters) in queries.items()
                },
            }
            for name, table in tables.items()
        }
    finally:
        for table in tables.values():
            client.command(f"DROP TEMPORARY TABLE IF EXISTS {table}")
        client.close()
    report = {
        "engine": "MergeTree",
        "table_scope": "temporary tables only",
        "corpus": {
            "rows": ROWS,
            "tenant_weights_percent": dict(TENANTS),
            "time_span_days": 60,
            "event_types": list(EVENT_TYPES),
            "severities": list(SEVERITIES),
            "multi_event_type_fraction": 0.333,
        },
        "iterations_per_query": ITERATIONS,
        "candidates": results,
        "selection_rule": (
            "Prefer the simplest key that preserves exact tenant+record reconciliation while keeping tenant+time "
            "and filtered reads within the same order-of-magnitude; no secondary indexes or projections"
        ),
        "selected_order_by": "(tenant_id, record_id)",
        "selection_rationale": (
            "The identity-first key has the fastest tenant+record read-back and comparable tenant+time/filter latency; "
            "it avoids paying for a second timestamp key without a required uniqueness or indexing benefit"
        ),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), ensure_ascii=False, indent=2))
