"""Materialize the already completed live WP5a case without any new LLM call."""

import json
import os
from pathlib import Path

os.environ["PARSER_DATABASE_URL"] = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
os.environ["NORMALIZATION_DATABASE_URL"] = os.environ["PARSER_DATABASE_URL"]
os.environ["TAXONOMY_DATABASE_URL"] = f"sqlite:///{Path('tmp/rubackup_agent_taxonomy.db').absolute().as_posix()}"

from parser_agent.services import runtime as parser_runtime
from parser_agent.storage.db import Session as ParserSession, engine as parser_engine
from parser_agent.storage.models import CaseRecord
from normalization_agent.storage.db import Session as NormSession, engine as norm_engine
from normalization_agent.storage.models import NormalizationCaseRecord
from taxonomy_agent.storage.db import Session as TaxSession, engine as tax_engine
from taxonomy_agent.storage.models import TaxonomyCaseRecord
from rule_orchestration import RuleController, render_mp_formula, run_agent_candidate, synthetic_rubackup_603_spec

with ParserSession(parser_engine()) as session:
    parser_case = session.query(CaseRecord).order_by(CaseRecord.updated_at.desc()).first()
with NormSession(norm_engine()) as session:
    normalization_case = session.query(NormalizationCaseRecord).order_by(NormalizationCaseRecord.updated_at.desc()).first()
with TaxSession(tax_engine()) as session:
    taxonomy_case = session.query(TaxonomyCaseRecord).order_by(TaxonomyCaseRecord.updated_at.desc()).first()
parser = parser_runtime.load_active().parsers[0]
spec = synthetic_rubackup_603_spec()
run = run_agent_candidate(
    {
        "rule_id": parser.parser_id,
        "description": parser.description,
        "extraction": parser_case.payload["coordinated_extraction"],
    },
    {
        "rule_id": parser.parser_id,
        "transformations": normalization_case.payload["form"]["coordinated_payload"],
    },
    {
        "rule_id": parser.parser_id,
        "event": taxonomy_case.payload["form"]["coordinated_event"],
    },
    evidence=spec.evidence,
)
assert run.native.replay is not None and run.native.replay.ok
bundle = run.bundle
formula = render_mp_formula(bundle)
golden = Path("../taxonomy_agent/tests/fixtures/rubackup_603_mp.rule").read_text(encoding="utf-8")
assert formula == golden
output = Path("tmp/rubackup_agent_payloads")
output.mkdir(exist_ok=True)
(output / "formula.xp").write_text(formula, encoding="utf-8")
(output / "bundle.json").write_text(RuleController.dumps(bundle), encoding="utf-8")
summary = {
    "spec_hash": bundle.spec.content_hash,
    "evidence_hash": bundle.spec.evidence_hash,
    "native_replay_cases": len(run.native.replay.cases),
    "native_replay_ok": run.native.replay.ok,
    "formula_matches_golden": True,
    "llm_calls_for_materialization": 0,
}
(output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2))
