"""SMOKE: нормализатор с РЕАЛЬНОЙ моделью — цикл inspect->upsert->preview->validate->save.

parser_test + настроенный embedding endpoint + real DeepSeek.
Критерий: модель сама добавляет поле event_hostname (capture $.host) в профиль
solaris.sshd.accepted_publickey, проходит state_hash/validate/preview, сохраняет
draft (publish запрещён) и возвращает decision=extend с корректным state_hash.
"""
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "src"))
sys.path.insert(0, str(HERE))  # tests.examples

os.environ["PARSER_DATABASE_URL"] = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test"
os.environ["NORMALIZATION_DATABASE_URL"] = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test"
os.environ.pop("PARSER_SEMANTIC_MODE", None)  # боевой smoke не отключает настроенные embeddings

from dotenv import load_dotenv  # noqa: E402

# Единый приоритет D-P3: process env важнее env-файла, поэтому боевые значения
# из .env.neuraldeep загружаются в os.environ с override=True — так протухший
# shell-экспорт не побеждает neuraldeep-конфиг, а PARSER_ENV_FILE остаётся пином
# для дочерних процессов и остальных агентов.
load_dotenv(HERE.parents[1] / ".env.neuraldeep", override=True)
os.environ["PARSER_ENV_FILE"] = str(HERE.parents[1] / ".env.neuraldeep")

from parser_agent.services.runtime import runtime as parser_runtime  # noqa: E402
from normalization_agent.storage import db as norm_db  # noqa: E402
from normalization_agent.storage.models import Base as NormBase  # noqa: E402

target = parser_runtime.engine()
parser_runtime.Base.metadata.drop_all(target)
NormBase.metadata.drop_all(target)
with target.begin() as connection:
    connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    connection.exec_driver_sql("DROP TABLE IF EXISTS normalization_alembic_version")
parser_runtime.Base.metadata.create_all(target)
NormBase.metadata.create_all(target)
norm_db.SCHEMA_READY.clear()

from tests.examples.solaris_normalization import (  # noqa: E402
    ACCEPTED,
    build_solaris_normalization_snapshot,
    solaris_release,
)

parser_release = solaris_release()
saved = parser_runtime.save_draft(parser_release.model_copy(update={"version": 0}))
assert parser_runtime.publish_draft(saved["draft_id"])["ok"], "parser seed"
active_parser = parser_runtime.load_active()

from normalization_agent.services.dream import refresh_parser_pins  # noqa: E402
from normalization_agent.services.publication import publish_draft  # noqa: E402
from normalization_agent.storage.drafts import save_draft  # noqa: E402

seed_normalization, _ = refresh_parser_pins(active_parser, build_solaris_normalization_snapshot())
norm_saved = save_draft(seed_normalization, parser_release=active_parser.version)
norm_pub = publish_draft(norm_saved["draft_id"], parser_snapshot=active_parser)
assert norm_pub["ok"], json.dumps(norm_pub, ensure_ascii=False)
print(f"SEEDED parser v{parser_runtime.load_active().version}, normalization v{norm_pub['version']}", flush=True)

from normalization_agent import agent as normalization_agent  # noqa: E402
from normalization_agent.services.workbench import normalization_work  # noqa: E402
from normalization_agent.storage.releases import load_active  # noqa: E402

accepted_parser = next(item for item in parser_release.parsers if item.parser_id == ACCEPTED)
raw = accepted_parser.evidence[0].raw
work = normalization_work(load_active(), ACCEPTED)

message = (
    "The profile for solaris.sshd.accepted_publickey must additionally expose the field "
    "`event_hostname` (type string, description: Hostname of the machine that produced the event) "
    "from the parser capture `$.host`. Inspect the parser output contract and the current profile, "
    "add one FieldDefinition and one capture mapping rule for this parser only, then run preview on the "
    "raw and validate_draft. Finish with a NormalizationResponse carrying the exact state_hash returned "
    "by validate_draft. Do not publish."
)

from normalization_agent.services.cases import case_status, get_case, start_case  # noqa: E402

case = start_case(ACCEPTED, raw)

trace_path = Path("tmp/smoke_agent.trace.jsonl")
trace_path.unlink(missing_ok=True)

started = time.time()
result = normalization_agent.suggest(
    message, raw, ACCEPTED, work,
    parser_snapshot=active_parser,
    normalization_snapshot=load_active(),
    allow_save=True,
    allow_publish=False,
    case_id=case["case_id"],
    trajectory_path=trace_path,
    checkpoint_interval=2,
)
elapsed = round(time.time() - started, 1)

# трасса — источник решений: ритуал приёмки пишется JSONL-трассой на живой модели
trace_rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
assert trace_rows[0]["event"] == "trace_start" and trace_rows[0]["prompt_version"]
assert any(row["event"] == "step_start" for row in trace_rows)
assert any(row["event"] == "trace_end" and row["ok"] for row in trace_rows)
assert trace_rows[-1]["event"] == "trace_summary"
trace_summary = trace_rows[-1]
assert trace_summary["events"] == len(trace_rows) - 1, "трасса неполна"
assert {row["trace_id"] for row in trace_rows} == {trace_rows[0]["trace_id"]}
ai_tool_calls = sum(
    len(row.get("tool_calls") or [])
    for row in trace_rows
    if row["event"] == "message" and row.get("message_type") == "ai"
)
assert sum(row["event"] == "tool_call" for row in trace_rows) == ai_tool_calls
compactions = [row for row in trace_rows if row["event"] == "compaction"]
assert compactions and all(row["folded"] > 0 for row in compactions), "compaction не видна в трассе"
checkpoints = [row for row in trace_rows if row["event"] == "trajectory_checkpoint"]
assert checkpoints, "checkpoint не попал в invoke-трассу"
checkpoint_workspace = checkpoints[-1].get("workspace") or {}
assert {
    "parser_id", "parser_release", "base_release", "state_hash", "verdict", "outstanding",
    "working_draft", "published_draft",
} <= checkpoint_workspace.keys()
assert checkpoint_workspace["parser_id"] == ACCEPTED
assert checkpoint_workspace["verdict"] in {"reuse", "extend", "new_profile", "blocked"}
assert len(checkpoint_workspace["state_hash"]) == 64
print(f"TRACE: {trace_summary['events']} events, tools={len(trace_summary['tools'])}, "
      f"duplicates={trace_summary['duplicate_tool_calls']}")

Path("tmp/smoke_agent.result.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8",
)

from normalization_agent.storage.db import Session as NSession  # noqa: E402
from normalization_agent.storage.db import engine as norm_engine  # noqa: E402
from normalization_agent.storage.drafts import get_draft  # noqa: E402
from normalization_agent.storage.models import NormalizationDraftRecord  # noqa: E402

with NSession(norm_engine()) as session:
    records = session.query(NormalizationDraftRecord).order_by(NormalizationDraftRecord.created_at.desc()).all()
drafts = [get_draft(record.draft_id) for record in records]
draft = next((item for item in drafts if item["status"] == "draft"), None)
draft_profile = None
if draft is not None:
    profile = next((item for item in draft["snapshot"].normalization_profiles if item.parser_id == ACCEPTED), None)
    draft_profile = {
        "has_field": any(item.name == "event_hostname" for item in draft["snapshot"].normalization_fields),
        "rules": [
            {"name": rule.name, "field": rule.field, "source": rule.source}
            for rule in profile.rules if rule.field == "event_hostname"
        ],
    }

submitted = get_case(case["case_id"])
final_workspace = case_status(case["case_id"])["workspace"]

# Таблица метрик приёма — как у парсера: пик input/output на вызов, всего токенов,
# попытки submit, форма ретрая, derived-вердикт. Источник — трасса (вечная память).
usages = [row["usage_metadata"] for row in trace_rows
          if row["event"] == "message" and row.get("usage_metadata")]
submits = [row for row in trace_rows if row["event"] == "tool_call" and row.get("name") == "submit"]
trace_end = next(row for row in trace_rows if row["event"] == "trace_end")
metrics = {
    "model_calls_from_trace": len(usages),
    "peak_input_tokens": max((u.get("input_tokens") or 0) for u in usages) if usages else 0,
    "peak_output_tokens": max((u.get("output_tokens") or 0) for u in usages) if usages else 0,
    "total_tokens": sum((u.get("total_tokens") or 0) for u in usages),
    "token_usage_status": (result.get("model_metrics") or {}).get("token_usage_status"),
    "submit_attempts": len(submits),
    "retry_form": {
        "completion_attempts": trace_end.get("completion_attempts"),
        "budget_exceeded": (result.get("budget") or {}).get("exceeded"),
    },
}
assert (result.get("model_metrics") or {}).get("total_tokens") == metrics["total_tokens"], "метрики цикла и трассы разошлись"

report = {
    "ok": result.get("ok"),
    "error": result.get("error"),
    "decision": (result.get("response") or {}).get("decision"),
    "draft_id": None if draft is None else draft["draft_id"],
    "draft_profile": draft_profile,
    "case_status": submitted["status"],
    "case_verdict": (submitted["form"].get("submitted_result") or {}).get("verdict"),
    "checkpoint_workspace": checkpoint_workspace,
    "final_workspace": final_workspace,
    "compaction_folds": sum(row["folded"] for row in compactions),
    "seconds": elapsed,
    "metrics": metrics,
}
print("SMOKE RESULT:", json.dumps(report, ensure_ascii=False), flush=True)

assert result.get("ok") is True, f"цикл не сошёлся: {result.get('error')}"
assert (result.get("response") or {}).get("decision") == "extend", report
assert draft is not None, "draft не сохранён"
assert draft_profile["has_field"] and draft_profile["rules"], f"работа не в черновике: {draft_profile}"
assert submitted["status"] == "submitted", "форма наблюдения не собрана submit-ом"
assert report["case_verdict"] == "extend", f"выведенный вердикт: {report['case_verdict']}"
assert checkpoint_workspace["verdict"] == final_workspace["verdict"] == "extend"
assert final_workspace["working_draft"]["draft_id"] == draft["draft_id"]
assert final_workspace["state_hash"] == draft["snapshot"].content_hash()

# Ритуал после живого прогона: ящики фидбека должны быть пусты, иначе жалобы
# теряются вместе с пересозданной тестовой БД.
from normalization_agent.storage.feedback import list_feedback as list_norm_feedback  # noqa: E402
open_norm = list_norm_feedback()
open_parser = parser_runtime.list_feedback() if hasattr(parser_runtime, "list_feedback") else []
assert not open_norm, f"открытые feedback'и нормализатора: {open_norm}"
assert not open_parser, f"открытые feedback'и парсера: {open_parser}"
report["open_feedback"] = {"normalization": open_norm, "parser": open_parser}
Path("tmp/smoke_agent.report.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
)
print("SMOKE OK", flush=True)
