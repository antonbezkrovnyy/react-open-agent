"""SMOKE: case-form протокол с РЕАЛЬНОЙ моделью (DESIGN_case-form, фаза 1).

parser_test + lexical (эмбеддинги не часть проверки) + real DeepSeek.
Критерий: модель сама проходит inspect->set_case->submit, decision=reuse
выведен системой, case=submitted c research_id, без болтовни до лимита.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests.examples

os.environ["PARSER_DATABASE_URL"] = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
os.environ["PARSER_SEMANTIC_MODE"] = "lexical"

from parser_agent.services.runtime import runtime  # noqa: E402

target = runtime.engine()
runtime.Base.metadata.drop_all(target)
with target.begin() as connection:
    connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
runtime.Base.metadata.create_all(target)

from tests.examples.cisco_registry import publish_cisco  # noqa: E402

publish_cisco()
snapshot = runtime.load_active()
raw = snapshot.parsers[0].evidence[0].raw
print(f"SEEDED release v{snapshot.version}; raw: {raw[:80]}...", flush=True)

from parser_agent.agent.cli import make_agent  # noqa: E402
from parser_agent.agent.metrics import make_model_metrics  # noqa: E402
from parser_agent.agent.observation import run_observation  # noqa: E402

trace = Path("tmp/smoke_case_form.trace.jsonl")
# recorder append-only: без усечения файл копится между прогонами и читается
# чужой case из прошлого прогона (как в smoke_clean_db.py)
trace.unlink(missing_ok=True)
metrics = make_model_metrics()
started = time.time()
response, research_id = run_observation(
    make_agent("native"), raw,
    show_response=True, show_tools=False, compact_tools=True,
    model_metrics=metrics, trace_path=trace,
    trace_context={"kind": "smoke-case-form"}, target_mode="native",
)
elapsed = time.time() - started

case = None
for line in trace.read_text(encoding="utf-8").splitlines():
    event = json.loads(line)
    if event.get("event") == "trace_start":
        case = event.get("case_id")
assert case, "smoke: трасса без case_id"

stored = runtime.get_case(case)
report = {
    "case_id": case,
    "case_status": stored["status"],
    "case_research_id": stored["research_id"],
    "submitted_decision": stored["form"].get("submitted_response", {}).get("decision"),
    "response_decision": response.decision,
    "response_parser_id": response.parser_id,
    "research_id": research_id,
    "metrics": metrics,
    "seconds": round(elapsed, 1),
}
print("SMOKE RESULT:", json.dumps(report, ensure_ascii=False), flush=True)

assert response.decision == "reuse", f"ожидали reuse, получили {response.decision}"
assert stored["status"] == "submitted", "форма не собрана submit-ом"
assert stored["research_id"] == research_id, "research не пришён к case"
assert metrics["model_calls"] <= 15, f"подозратно много model-calls: {metrics['model_calls']}"
print("SMOKE OK", flush=True)
