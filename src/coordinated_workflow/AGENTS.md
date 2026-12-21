# AGENTS.md — coordinated_workflow

Optional composition root for the existing Parser, Normalization and Taxonomy agents.

- Dependency direction is `coordinated_workflow -> agents + rule_orchestration`; no existing
  agent or rule library may import this package.
- This is the entrypoint for RAW/corpus inputs that need the supported combined authoring
  workflow. Parser-only work remains in standalone Parser Agent (`native|mp`).
- The implemented vertical slice is RuBackup onboarding/reuse with an active parser and
  normalization profile. It is not generic clean-slate generation or production log ingestion.
- Require explicit rule_id, evidence case_id, RAW, context and complete EvidenceCorpus. Never
  select the latest case or discover case IDs by reading trace JSONL.
- Do not reset schemas, delete data or claim a cross-registry transaction. Partial stage IDs
  must survive later failures.
- Agent-local payload classes and error contracts stay in their owning agents. Cross the
  boundary as JSON into `rule_orchestration`; do not move those models into `agent_core`.
- `rule_orchestration` remains the deterministic assembly/replay library and has no LLM loop.

Checks: `uv run ruff check .`, `uv run lint-imports`, `uv run pyright`, `uv run pytest -q`.
A change to agent prompts/loops requires live smoke of every affected agent.
