# AGENTS.md — rule_orchestration

Deterministic coordinated-rule contracts. This package is not an LLM agent and has no
`agent/`, prompts, model calls, storage, migrations, Dream, outbox, or target runtime.

## Boundary

- Dependency direction is `rule_orchestration -> taxonomy/parser public contracts`; existing
  agents must never import this package. `coordinated_workflow` is the outer composition root
  and imports this library; this package must never import the workflow or agent services/loops.
  WP2-WP4 use public parser/normalization/taxonomy domain and engine seams plus `agent_core`
  check mechanisms.
- `domain/` owns closed Pydantic models, structural invariants and content identity. It may
  use stdlib, pydantic, public parser domain primitives and the public taxonomy MP AST, but
  no services.
- `services/` owns deterministic bundle assembly, provenance/status transitions, reference-file
  I/O and JSON serialization. It must not interpret RAW or execute a second runtime.
  `services/assembler.py` accepts only JSON-compatible local payload shapes from existing
  agents and validates them into canonical models; agent services/loops remain forbidden.
- Shared semantics stay target-neutral. Native lowering lives in `engine/native.py` +
  `services/native.py`; MP TEXT/assignments/expressions live only in `engine/mp_siem.py` +
  `services/mp_siem.py`. KUMA artifacts are forbidden without a separate confirmed consumer.
- MP validation is static taxonomy validation plus AST/text/AST round-trip only for deterministic lowering.
  It may set `validation=passed`, never `replay=passed`; replay stays `pending` and external MP acceptance
  stays `unavailable` until a real SDK/KB/MP SIEM environment proves them. Generated rule and
  formula are optional only for pending/failed/unsupported/stale unfinished candidates.
- Independently validated `MpGraphArtifact + formula + MpValidationReport` may be supplied without
  custom AST: `MpSiemBackend.supply` checks identities and evidence coverage and may set both
  validation/replay `passed`. `MpAcceptanceEnvironment(formulas_graph_bytes=...)` materializes the
  same graph for differential execution instead of compiling it again.
- Every operation is a discriminated closed model with an actual RuBackup consumer. No generic
  expression language, unused fields, placeholder modules, or future-target stubs.
- Statuses are derived by controller code, never by a model. Validation, replay and external
  acceptance are independent and carry spec/evidence hashes; completed results become `stale`
  when either hash changes.
- The bundled RuBackup corpus is synthetic and non-vendor-confirmed. It is a lowering contract,
  not evidence of real vendor coverage or MP import/replay success.

## Checks

```powershell
uv sync
just test          # ruff + import-linter + domain docs + errors + pyright + pytest
just test-fast     # pytest only
```

New public error codes require `ERROR_CATALOG`, recovery when LLM-facing, and a bare literal in
tests. Domain models require docstrings and meaningful `Field(description=...)` values.
