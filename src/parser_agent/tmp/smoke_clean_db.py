"""SMOKE 2: case-form на ЧИСТОЙ БД (пустой реестр, без seeded release).

Другой бой, чем smoke 1: dispatch unknown гарантирован пустым реестром.
Ожидаем один из честных исходов: (а) unknown + open blocking feedback + submit,
(б) модель реально заводит кирпичики и публикует parser (decision reuse/extend
уже с активным release). Плохой исход — только падение/лимит/саботаж без submit.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

os.environ["PARSER_DATABASE_URL"] = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
os.environ["PARSER_SEMANTIC_MODE"] = "lexical"

from parser_agent.services.runtime import runtime  # noqa: E402

target = runtime.engine()
runtime.Base.metadata.drop_all(target)
with target.begin() as connection:
    connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
runtime.Base.metadata.create_all(target)
active = runtime.load_active()
print(f"CLEAN DB: release v{active.version}, parsers={len(active.parsers)}", flush=True)

# RAW из cisco-корпуса — для пустого реестра гарантированно unknown.
raw = "<188>Feb 12 2023 13:22:47 tismtlinternetfw1 : %ASA-4-106023: Deny icmp src OUTSIDE:10.1.1.1 dst INSIDE:8.8.8.8 via ICMP redirect (type 5, code 1) by access-group \"OUTSIDE_IN\" [0x0, 0x0]"

from parser_agent.agent.cli import make_agent  # noqa: E402
from parser_agent.agent.metrics import make_model_metrics  # noqa: E402
from parser_agent.agent.observation import run_observation  # noqa: E402

trace = Path("tmp/smoke_clean_db4.trace.jsonl")
# recorder append-only: без усечения файл копится между прогонами, и поиск
# своего case по первому trace_start берёт чужой (уже сброшенный) кейс
trace.unlink(missing_ok=True)
metrics = make_model_metrics()
started = time.time()
try:
    response, research_id = run_observation(
        make_agent("native"), raw,
        show_response=True, show_tools=False, compact_tools=True,
        model_metrics=metrics, trace_path=trace,
        trace_context={"kind": "smoke-clean-db"}, target_mode="native",
    )
except Exception as error:
    print(f"RUN FAILED: {type(error).__name__}: {error}", flush=True)
    print("METRICS:", json.dumps(metrics), flush=True)
    sys.exit(1)
elapsed = time.time() - started

events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
case = next((e.get("case_id") for e in reversed(events) if e.get("event") == "trace_start"), None)
tool_names = [e.get("name") for e in events if e.get("event") == "tool_call"]
stored = runtime.get_case(case)
feedback_open = runtime.list_feedback("open", agent="parser")

report = {
    "case_id": case,
    "case_status": stored["status"] if stored else None,
    "submitted_decision": stored["form"].get("submitted_response", {}).get("decision") if stored else None,
    "response": {"decision": response.decision, "parser_id": response.parser_id, "report": response.research_report is not None},
    "active_release_after": runtime.load_active().version,
    "parsers_after": len(runtime.load_active().parsers),
    "open_feedback": [(item["category"], item["blocking"]) for item in feedback_open],
    "tool_calls_sequence": tool_names,
    "metrics": metrics,
    "seconds": round(elapsed, 1),
}
peak = [(u.get("input_tokens"), u.get("output_tokens")) for e in events if (u := e.get("usage_metadata")) and "input_tokens" in u]
if peak:
    report["peak_input"] = max(i for i, o in peak)
    report["peak_output"] = max(o or 0 for i, o in peak)
    last_out, big = 0, None
    for e in events:
        out = (e.get("usage_metadata") or {}).get("output_tokens")
        if out is not None:
            last_out = out
        elif e.get("event") == "tool_call" and (big is None or last_out > big[1]):
            big = (e.get("name"), last_out)
    report["biggest_tool_call"] = list(big) if big else None
print("SMOKE2 RESULT:", json.dumps(report, ensure_ascii=False), flush=True)

assert stored and stored["status"] == "submitted", "форма не собрана submit-ом на чистой БД"
print("SMOKE2 OK", flush=True)
